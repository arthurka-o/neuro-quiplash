"""Entrypoint. Wires DB + chat + Neuro client + game + FastAPI together."""

from __future__ import annotations

import asyncio
import logging
import signal
import sys

import uvicorn

from .chat.base import ChatAdapter
from .chat.mock import MockChatAdapter
from .config import load_config
from .db import Database
from .filters import PassthroughFilter
from .game import Game
from .neuro_client import NeuroClient
from .server import build_app

logger = logging.getLogger(__name__)


async def _run() -> None:
    cfg = load_config()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
    )
    logger.info("Starting Jackbox-Neuro")
    logger.info(
        "Neuro WS: %s | HTTP: %s:%d | chat: %s",
        cfg.neuro_ws_url,
        cfg.http_host,
        cfg.http_port,
        cfg.chat_backend,
    )

    db = Database(cfg.db_path, starting_elo=cfg.starting_elo)
    await db.connect()

    chat: ChatAdapter
    mock_chat: MockChatAdapter | None = None
    if cfg.chat_backend == "twitch":
        from .chat.twitch import TwitchChatAdapter

        chat = TwitchChatAdapter(
            oauth_token=cfg.twitch_oauth_token,
            bot_nick=cfg.twitch_bot_nick,
            channel=cfg.twitch_channel,
        )
    else:
        mock_chat = MockChatAdapter()
        chat = mock_chat

    neuro = NeuroClient(ws_url=cfg.neuro_ws_url, game_name=cfg.game_name)

    # Connect to Neuro with retry — game can't start without it.
    backoff = 1.0
    while True:
        try:
            await neuro.connect()
            break
        except Exception as e:
            logger.warning("Neuro connect failed (%s); retrying in %.1fs", e, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 1.7, 10.0)

    content_filter = PassthroughFilter(max_len=cfg.max_answer_len)
    game = Game(
        config=cfg,
        db=db,
        chat=chat,
        neuro=neuro,
        content_filter=content_filter,
    )

    await chat.start()
    await game.start()

    app = build_app(game=game, mock_chat=mock_chat)
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host=cfg.http_host,
            port=cfg.http_port,
            log_level="info",
            access_log=False,
        )
    )

    stop_event = asyncio.Event()

    def _signal(*_: object) -> None:
        stop_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _signal)
        except NotImplementedError:
            # Windows / restricted environments
            pass

    server_task = asyncio.create_task(server.serve(), name="uvicorn")
    stop_task = asyncio.create_task(stop_event.wait(), name="stop")

    done, _ = await asyncio.wait(
        {server_task, stop_task}, return_when=asyncio.FIRST_COMPLETED
    )

    logger.info("Shutting down…")
    server.should_exit = True
    await game.stop()
    await chat.stop()
    await neuro.close()
    await db.close()
    if not server_task.done():
        await server_task


def main() -> int:
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
