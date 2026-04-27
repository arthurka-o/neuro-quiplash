from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Awaitable, Callable


@dataclass(frozen=True)
class ChatMessage:
    user_id: str       # stable ID (Twitch user ID, or username for mock)
    display_name: str
    text: str


MessageHandler = Callable[[ChatMessage], Awaitable[None]]


class ChatAdapter(ABC):
    """A source of chat messages.

    Implementations push every received message into `handler`. The game
    layer is responsible for parsing commands (`!q`, `!v`, etc.).
    """

    def __init__(self) -> None:
        self._handler: MessageHandler | None = None

    def set_handler(self, handler: MessageHandler) -> None:
        self._handler = handler

    @abstractmethod
    async def start(self) -> None:
        ...

    @abstractmethod
    async def stop(self) -> None:
        ...

    async def _emit(self, msg: ChatMessage) -> None:
        if self._handler is not None:
            await self._handler(msg)
