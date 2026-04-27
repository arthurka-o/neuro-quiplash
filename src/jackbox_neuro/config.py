from __future__ import annotations

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return int(raw)


def _str(name: str, default: str) -> str:
    raw = os.getenv(name)
    return raw if raw is not None and raw != "" else default


@dataclass(frozen=True)
class Config:
    neuro_ws_url: str
    http_host: str
    http_port: int

    chat_backend: str
    twitch_oauth_token: str
    twitch_bot_nick: str
    twitch_channel: str

    collect_seconds: int
    vote_seconds: int
    results_seconds: int

    shortlist_size: int
    newcomer_slots: int

    neuro_pick_timeout: int
    neuro_prompt_timeout: int

    elo_k: int
    starting_elo: int
    newcomer_elo_threshold: int

    max_answer_len: int

    db_path: str

    game_name: str = "Quiplash"


def load_config() -> Config:
    return Config(
        neuro_ws_url=_str("NEURO_SDK_WS_URL", "ws://localhost:8000"),
        http_host=_str("HTTP_HOST", "127.0.0.1"),
        http_port=_int("HTTP_PORT", 8000),
        chat_backend=_str("CHAT_BACKEND", "mock"),
        twitch_oauth_token=_str("TWITCH_OAUTH_TOKEN", ""),
        twitch_bot_nick=_str("TWITCH_BOT_NICK", ""),
        twitch_channel=_str("TWITCH_CHANNEL", ""),
        collect_seconds=_int("COLLECT_SECONDS", 30),
        vote_seconds=_int("VOTE_SECONDS", 20),
        results_seconds=_int("RESULTS_SECONDS", 10),
        shortlist_size=_int("SHORTLIST_SIZE", 8),
        newcomer_slots=_int("NEWCOMER_SLOTS", 2),
        neuro_pick_timeout=_int("NEURO_PICK_TIMEOUT", 20),
        neuro_prompt_timeout=_int("NEURO_PROMPT_TIMEOUT", 15),
        elo_k=_int("ELO_K", 32),
        starting_elo=_int("STARTING_ELO", 1000),
        newcomer_elo_threshold=_int("NEWCOMER_ELO_THRESHOLD", 1050),
        max_answer_len=_int("MAX_ANSWER_LEN", 120),
        db_path=_str("DB_PATH", "jackbox_neuro.db"),
    )
