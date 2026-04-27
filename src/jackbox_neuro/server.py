"""FastAPI application: serves the OBS overlay over WS, plus the mock chat injector."""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .chat.mock import MockChatAdapter
from .game import Game

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent.parent.parent / "static"


class MockChatInput(BaseModel):
    user_id: str | None = None
    user: str  # display name
    text: str


class _OverlayHub:
    """Broadcasts game state to all connected overlay clients."""

    def __init__(self) -> None:
        self.clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()
        self._last_snapshot: dict | None = None

    async def add(self, ws: WebSocket) -> None:
        async with self._lock:
            self.clients.add(ws)
        if self._last_snapshot is not None:
            try:
                await ws.send_text(json.dumps(self._last_snapshot))
            except Exception:
                pass

    async def remove(self, ws: WebSocket) -> None:
        async with self._lock:
            self.clients.discard(ws)

    async def broadcast(self, snapshot: dict) -> None:
        self._last_snapshot = snapshot
        msg = json.dumps(snapshot)
        dead: list[WebSocket] = []
        async with self._lock:
            targets = list(self.clients)
        for ws in targets:
            try:
                await ws.send_text(msg)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                for ws in dead:
                    self.clients.discard(ws)


def build_app(*, game: Game, mock_chat: MockChatAdapter | None) -> FastAPI:
    app = FastAPI(title="Jackbox-Neuro")
    hub = _OverlayHub()

    async def _on_state(snap) -> None:  # type: ignore[no-untyped-def]
        await hub.broadcast(snap.to_dict())

    game.add_listener(_on_state)

    class _NoCacheStatic(StaticFiles):
        async def get_response(self, path, scope):  # type: ignore[override]
            resp: Response = await super().get_response(path, scope)
            # Browser-cached old overlay.js/.css broke fixes for users mid-stream;
            # we'd rather pay the bandwidth than have stale clients.
            resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
            return resp

    if STATIC_DIR.exists():
        app.mount("/static", _NoCacheStatic(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    async def root() -> HTMLResponse:
        idx = STATIC_DIR / "overlay.html"
        if not idx.exists():
            raise HTTPException(status_code=404, detail="overlay.html not found")
        # Cache-bust JS/CSS using the file's mtime so deploys land instantly.
        css_v = int((STATIC_DIR / "overlay.css").stat().st_mtime) if (STATIC_DIR / "overlay.css").exists() else 0
        js_v = int((STATIC_DIR / "overlay.js").stat().st_mtime) if (STATIC_DIR / "overlay.js").exists() else 0
        html = idx.read_text(encoding="utf-8")
        html = html.replace("/static/overlay.css", f"/static/overlay.css?v={css_v}")
        html = html.replace("/static/overlay.js", f"/static/overlay.js?v={js_v}")
        return HTMLResponse(
            content=html,
            headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
        )

    @app.websocket("/ws/overlay")
    async def overlay_ws(ws: WebSocket) -> None:
        await ws.accept()
        await hub.add(ws)
        try:
            # Push current snapshot immediately so a fresh client renders state.
            await ws.send_text(json.dumps(game.snapshot().to_dict()))
            while True:
                # We only push from the server; ignore inbound (used to keep the conn open).
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        except Exception:
            logger.exception("overlay ws error")
        finally:
            await hub.remove(ws)

    @app.post("/mock/chat")
    async def mock_chat_endpoint(payload: MockChatInput) -> dict:
        if mock_chat is None:
            raise HTTPException(
                status_code=400, detail="mock chat adapter not active"
            )
        uid = payload.user_id or payload.user
        await mock_chat.inject(
            user_id=uid, display_name=payload.user, text=payload.text
        )
        return {"ok": True}

    @app.get("/leaderboard")
    async def leaderboard() -> list[dict]:
        return await game.db.leaderboard(limit=20)

    @app.get("/state")
    async def state() -> dict:
        return game.snapshot().to_dict()

    return app
