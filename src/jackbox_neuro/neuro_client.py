"""Neuro Game SDK WebSocket client.

Implements the protocol described at
https://github.com/VedalAI/neuro-game-sdk/blob/main/API/SPECIFICATION.md

Key behaviors baked in based on SDK semantics:

- Game is the WS client; Neuro/Tony is the server. We connect outbound.
- Only one `actions/force` may be in flight at a time. We serialize via a lock.
- When Neuro sends a malformed `action` (bad JSON in `data`, schema mismatch),
  we reply with `success: true` plus an error message. Replying `success: false`
  inside an `actions/force` causes Neuro to retry the entire force, which can
  loop forever.
- `force_action` returns the validated payload Neuro chose, or raises on timeout
  / disconnect. Caller (the game state machine) decides the fallback.
"""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, field
from typing import Any

import websockets
from websockets.client import WebSocketClientProtocol

logger = logging.getLogger(__name__)


@dataclass
class Action:
    name: str
    description: str
    schema: dict[str, Any] | None = None  # JSON Schema (draft-7 subset)

    def to_payload(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "description": self.description}
        if self.schema is not None:
            out["schema"] = self.schema
        return out


@dataclass
class _PendingForce:
    action_names: list[str]
    future: asyncio.Future[tuple[str, dict[str, Any]]] = field(
        default_factory=lambda: asyncio.get_event_loop().create_future()
    )


class NeuroClient:
    """High-level client. Use `await client.connect()` then drive via methods."""

    def __init__(self, *, ws_url: str, game_name: str) -> None:
        self.ws_url = ws_url
        self.game_name = game_name

        self._ws: WebSocketClientProtocol | None = None
        self._reader_task: asyncio.Task | None = None
        self._send_lock = asyncio.Lock()
        self._force_lock = asyncio.Lock()  # serialize actions/force
        self._pending_force: _PendingForce | None = None
        self._registered: dict[str, Action] = {}
        self._closed = asyncio.Event()
        self._connected = asyncio.Event()

    # -- Lifecycle ----------------------------------------------------------

    async def connect(self) -> None:
        """Connect and send `startup`. Spawns a background reader."""
        logger.info("Connecting to Neuro at %s", self.ws_url)
        self._ws = await websockets.connect(self.ws_url, ping_interval=20)
        self._connected.set()
        self._closed.clear()
        await self._send({"command": "startup", "game": self.game_name})
        self._reader_task = asyncio.create_task(self._reader_loop(), name="neuro-reader")

    async def close(self) -> None:
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
        if self._reader_task is not None:
            self._reader_task.cancel()
        self._closed.set()
        self._connected.clear()

    @property
    def connected(self) -> bool:
        return self._connected.is_set() and not self._closed.is_set()

    # -- Outgoing -----------------------------------------------------------

    async def context(self, message: str, *, silent: bool = True) -> None:
        await self._send(
            {
                "command": "context",
                "game": self.game_name,
                "data": {"message": message, "silent": silent},
            }
        )

    async def register_actions(self, actions: list[Action]) -> None:
        for a in actions:
            self._registered[a.name] = a
        await self._send(
            {
                "command": "actions/register",
                "game": self.game_name,
                "data": {"actions": [a.to_payload() for a in actions]},
            }
        )

    async def unregister_actions(self, names: list[str]) -> None:
        for n in names:
            self._registered.pop(n, None)
        await self._send(
            {
                "command": "actions/unregister",
                "game": self.game_name,
                "data": {"action_names": names},
            }
        )

    async def force_action(
        self,
        *,
        action_names: list[str],
        query: str,
        state: str | None = None,
        ephemeral_context: bool = True,
        priority: str = "high",
        timeout: float = 20.0,
    ) -> tuple[str, dict[str, Any]]:
        """Force Neuro to take one of `action_names`. Blocks until she fires
        a matching action or timeout elapses. Returns (action_name, parsed_data).

        Raises asyncio.TimeoutError on timeout.
        """
        async with self._force_lock:
            pending = _PendingForce(action_names=list(action_names))
            self._pending_force = pending

            payload: dict[str, Any] = {
                "command": "actions/force",
                "game": self.game_name,
                "data": {
                    "query": query,
                    "ephemeral_context": ephemeral_context,
                    "priority": priority,
                    "action_names": list(action_names),
                },
            }
            if state is not None:
                payload["data"]["state"] = state

            try:
                await self._send(payload)
                return await asyncio.wait_for(pending.future, timeout=timeout)
            finally:
                self._pending_force = None

    # -- Internals ----------------------------------------------------------

    async def _send(self, obj: dict[str, Any]) -> None:
        if self._ws is None:
            raise RuntimeError("Not connected to Neuro")
        async with self._send_lock:
            await self._ws.send(json.dumps(obj))

    async def _reader_loop(self) -> None:
        assert self._ws is not None
        try:
            async for raw in self._ws:
                try:
                    msg = json.loads(raw)
                except json.JSONDecodeError:
                    logger.warning("Neuro sent non-JSON frame: %r", raw)
                    continue
                await self._handle_incoming(msg)
        except websockets.ConnectionClosed:
            logger.info("Neuro WS closed")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Neuro reader crashed")
        finally:
            self._connected.clear()
            self._closed.set()
            # Fail any pending force so the caller can fall back.
            pf = self._pending_force
            if pf is not None and not pf.future.done():
                pf.future.set_exception(ConnectionError("Neuro disconnected"))

    async def _handle_incoming(self, msg: dict[str, Any]) -> None:
        cmd = msg.get("command")
        if cmd != "action":
            logger.debug("Unhandled message from Neuro: %s", cmd)
            return

        data = msg.get("data") or {}
        action_id: str = str(data.get("id", ""))
        action_name: str = str(data.get("name", ""))
        raw_payload = data.get("data")

        # Always reply with success=true to avoid Neuro retry-looping on
        # forced actions. Surface validation issues via `message`.
        parsed: dict[str, Any] | None = None
        err: str | None = None

        if not action_id:
            err = "missing action id"
        elif action_name not in self._registered:
            err = f"unknown action: {action_name}"
        else:
            if raw_payload is None or raw_payload == "":
                parsed = {}
            elif isinstance(raw_payload, str):
                try:
                    parsed = json.loads(raw_payload)
                except json.JSONDecodeError as e:
                    err = f"invalid JSON in action data: {e}"
            elif isinstance(raw_payload, dict):
                parsed = raw_payload
            else:
                err = "action data must be a JSON object string"

        # Send action/result first, then resolve the future. Per SDK guidance,
        # acknowledge immediately so Neuro isn't blocked.
        await self._send(
            {
                "command": "action/result",
                "game": self.game_name,
                "data": {
                    "id": action_id,
                    "success": True,
                    "message": err if err else None,
                },
            }
        )

        pf = self._pending_force
        if pf is not None and not pf.future.done() and action_name in pf.action_names:
            if err is not None or parsed is None:
                pf.future.set_exception(ValueError(err or "no payload"))
            else:
                pf.future.set_result((action_name, parsed))
        else:
            # Spontaneous action (not part of an active force). Log and ignore;
            # the game loop only listens via force_action() in this design.
            logger.info("Spontaneous action %s ignored: %s", action_name, parsed)
