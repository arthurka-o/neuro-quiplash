"""Headless mock Neuro Game SDK server.

Lets you run the whole stack without installing Tony or having Neuro online.
Listens on ws://localhost:8000 by default (Tony convention). Honors the SDK
protocol: tracks registered actions, responds to actions/force by firing
the requested action with reasonable canned payloads.

For interactive testing with a GUI, prefer Tony:
    pip install neuro-api-tony && neuro-api-tony

Usage:
    python scripts/mock_neuro_server.py
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import uuid

import websockets
from websockets.server import WebSocketServerProtocol

logger = logging.getLogger("mock-neuro")

PROMPT_BANK = [
    "Why you should never trust a clown",
    "The worst possible thing to say on a first date",
    "A new feature for smartphones that nobody asked for",
    "The real reason aliens haven't visited Earth",
    "An honest slogan for a fast food chain",
    "What your pet really thinks about you",
    "The most cursed crossover episode",
    "A startup pitch that makes investors run away",
]


class _State:
    def __init__(self) -> None:
        self.registered: dict[str, dict] = {}


async def _send(ws: WebSocketServerProtocol, obj: dict) -> None:
    await ws.send(json.dumps(obj))


def _pick_payload(action_name: str, action_def: dict, force_data: dict) -> dict:
    """Generate a plausible payload for the given registered action."""
    schema = action_def.get("schema") or {}
    props = schema.get("properties", {}) if isinstance(schema, dict) else {}

    if action_name == "submit_prompt" or "prompt" in props:
        return {"prompt": random.choice(PROMPT_BANK)}

    if action_name == "pick_answers" or "indices" in props:
        # Try to pull candidate count from state JSON if game supplied it.
        n = 4
        try:
            state = force_data.get("state")
            if state:
                meta = json.loads(state) if isinstance(state, str) else state
                n = int(meta.get("shortlist_size", n))
        except Exception:
            pass
        m = min(4, max(2, n))
        idxs = random.sample(range(n), k=m) if n >= m else list(range(n))
        return {"indices": sorted(idxs), "commentary": "(mock pick)"}

    # Generic: return empty object.
    return {}


async def _handle(ws: WebSocketServerProtocol) -> None:
    state = _State()
    logger.info("client connected")
    try:
        async for raw in ws:
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                logger.warning("non-JSON frame: %r", raw)
                continue

            cmd = msg.get("command")
            data = msg.get("data") or {}

            if cmd == "startup":
                state.registered.clear()
                logger.info("startup: %s", msg.get("game"))

            elif cmd == "context":
                logger.info(
                    "context (silent=%s): %s",
                    data.get("silent"),
                    data.get("message", "")[:140],
                )

            elif cmd == "actions/register":
                for a in data.get("actions", []):
                    state.registered[a["name"]] = a
                logger.info("registered: %s", list(state.registered.keys()))

            elif cmd == "actions/unregister":
                for n in data.get("action_names", []):
                    state.registered.pop(n, None)
                logger.info("registered now: %s", list(state.registered.keys()))

            elif cmd == "actions/force":
                names = data.get("action_names") or []
                query = data.get("query", "")
                logger.info("force %s: %s", names, query[:120])
                if not names:
                    continue
                # Small think delay so it feels real.
                await asyncio.sleep(random.uniform(0.6, 1.6))
                pick = next(
                    (n for n in names if n in state.registered), names[0]
                )
                action_def = state.registered.get(pick, {})
                payload = _pick_payload(pick, action_def, data)
                await _send(
                    ws,
                    {
                        "command": "action",
                        "data": {
                            "id": uuid.uuid4().hex,
                            "name": pick,
                            "data": json.dumps(payload),
                        },
                    },
                )

            elif cmd == "action/result":
                logger.info(
                    "ack id=%s success=%s msg=%s",
                    data.get("id", "")[:8],
                    data.get("success"),
                    data.get("message"),
                )

            else:
                logger.warning("unknown command: %s", cmd)

    except websockets.ConnectionClosed:
        pass
    finally:
        logger.info("client disconnected")


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--host", default="localhost")
    p.add_argument("--port", type=int, default=8000)
    args = p.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    async with websockets.serve(_handle, args.host, args.port):
        logger.info("mock Neuro WS listening on ws://%s:%d", args.host, args.port)
        await asyncio.Future()  # run forever


if __name__ == "__main__":
    asyncio.run(main())
