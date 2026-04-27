"""Twitch IRC chat adapter — STUB.

Not exercised tonight. Wire-up sketched so flipping CHAT_BACKEND=twitch in
`.env` and supplying credentials wakes it up.

To finish: install with `pip install '.[twitch]'`, fill `.env` with
TWITCH_OAUTH_TOKEN / TWITCH_BOT_NICK / TWITCH_CHANNEL, and test against a
real channel. Twitch user IDs come from `tags["user-id"]` in twitchio
messages — use that for `user_id`, not the display name (which can change).
"""

from __future__ import annotations

import asyncio

from .base import ChatAdapter, ChatMessage


class TwitchChatAdapter(ChatAdapter):
    def __init__(self, *, oauth_token: str, bot_nick: str, channel: str) -> None:
        super().__init__()
        self.oauth_token = oauth_token
        self.bot_nick = bot_nick
        self.channel = channel
        self._task: asyncio.Task | None = None
        self._bot = None  # type: ignore[assignment]

    async def start(self) -> None:
        try:
            from twitchio.ext import commands  # type: ignore[import-not-found]
        except ImportError as e:
            raise RuntimeError(
                "twitchio is not installed. Run: pip install '.[twitch]'"
            ) from e

        adapter = self

        class _Bot(commands.Bot):  # type: ignore[misc]
            def __init__(self) -> None:
                super().__init__(
                    token=adapter.oauth_token,
                    prefix="!",  # not actually used; we forward all messages
                    initial_channels=[adapter.channel],
                    nick=adapter.bot_nick or None,
                )

            async def event_message(self, message) -> None:  # type: ignore[no-untyped-def]
                if message.echo:
                    return
                user_id = (message.tags or {}).get("user-id") or message.author.name
                display = message.author.display_name or message.author.name
                await adapter._emit(
                    ChatMessage(
                        user_id=str(user_id),
                        display_name=str(display),
                        text=message.content or "",
                    )
                )

        self._bot = _Bot()
        self._task = asyncio.create_task(self._bot.start())

    async def stop(self) -> None:
        if self._bot is not None:
            await self._bot.close()
        if self._task is not None:
            self._task.cancel()
