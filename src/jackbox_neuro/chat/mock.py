from __future__ import annotations

from .base import ChatAdapter, ChatMessage


class MockChatAdapter(ChatAdapter):
    """Chat adapter fed by HTTP `POST /mock/chat` from the FastAPI server.

    The server holds a reference to this adapter and calls `inject` on every
    posted message. Lets us drive the game without Twitch.
    """

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def inject(self, *, user_id: str, display_name: str, text: str) -> None:
        await self._emit(
            ChatMessage(user_id=user_id, display_name=display_name, text=text)
        )
