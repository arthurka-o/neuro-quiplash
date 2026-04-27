"""Content filtering plumbing.

This is Twitch chat — we'll need real moderation eventually. For now we ship
a passthrough filter and a small length/structure check, but every code path
that ingests user-controlled text routes through a Filter.

To plug in a real filter later, implement ContentFilter and swap in
config / wiring.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class FilterResult:
    allow: bool
    text: str
    reason: str | None = None  # set when allow=False


class ContentFilter(ABC):
    """Filter applied to user-supplied text.

    Used for:
      - chatter submissions (`!q ...`)
      - text Neuro generates (e.g. round prompts) before broadcast
      - any future free-text input
    """

    @abstractmethod
    def check(self, *, source: str, user: str, text: str) -> FilterResult:
        """Return FilterResult. If allow=True, `text` may be a sanitized form."""
        ...


class PassthroughFilter(ContentFilter):
    """Default implementation: trim, length-cap, allow everything else."""

    def __init__(self, max_len: int = 120) -> None:
        self.max_len = max_len

    def check(self, *, source: str, user: str, text: str) -> FilterResult:
        cleaned = text.strip()
        if not cleaned:
            return FilterResult(allow=False, text="", reason="empty")
        if len(cleaned) > self.max_len:
            cleaned = cleaned[: self.max_len]
        return FilterResult(allow=True, text=cleaned)


class CompositeFilter(ContentFilter):
    """Chain multiple filters; first denial wins. Each filter sees the previous one's text."""

    def __init__(self, filters: list[ContentFilter]) -> None:
        self.filters = filters

    def check(self, *, source: str, user: str, text: str) -> FilterResult:
        current = text
        for f in self.filters:
            res = f.check(source=source, user=user, text=current)
            if not res.allow:
                return res
            current = res.text
        return FilterResult(allow=True, text=current)
