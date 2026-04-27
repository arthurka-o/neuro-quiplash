from __future__ import annotations

import time
from typing import Iterable

import aiosqlite


SCHEMA = """
CREATE TABLE IF NOT EXISTS chatters (
    user_id      TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    elo          INTEGER NOT NULL,
    rounds_played INTEGER NOT NULL DEFAULT 0,
    rounds_won   INTEGER NOT NULL DEFAULT 0,
    created_at   INTEGER NOT NULL,
    updated_at   INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS rounds (
    round_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    prompt       TEXT NOT NULL,
    prompt_source TEXT NOT NULL,  -- 'neuro' or 'bank'
    started_at   INTEGER NOT NULL,
    ended_at     INTEGER
);

CREATE TABLE IF NOT EXISTS submissions (
    submission_id INTEGER PRIMARY KEY AUTOINCREMENT,
    round_id      INTEGER NOT NULL REFERENCES rounds(round_id),
    user_id       TEXT NOT NULL REFERENCES chatters(user_id),
    text          TEXT NOT NULL,
    submitted_at  INTEGER NOT NULL,
    was_shortlisted INTEGER NOT NULL DEFAULT 0,
    was_picked      INTEGER NOT NULL DEFAULT 0,
    votes           INTEGER NOT NULL DEFAULT 0,
    UNIQUE(round_id, user_id)
);

CREATE INDEX IF NOT EXISTS idx_submissions_round ON submissions(round_id);
CREATE INDEX IF NOT EXISTS idx_chatters_elo ON chatters(elo DESC);
"""


class Database:
    def __init__(self, path: str, starting_elo: int) -> None:
        self.path = path
        self.starting_elo = starting_elo
        self._conn: aiosqlite.Connection | None = None

    async def connect(self) -> None:
        self._conn = await aiosqlite.connect(self.path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(SCHEMA)
        await self._conn.commit()

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @property
    def conn(self) -> aiosqlite.Connection:
        assert self._conn is not None, "Database not connected"
        return self._conn

    async def upsert_chatter(self, user_id: str, display_name: str) -> int:
        now = int(time.time())
        async with self.conn.execute(
            "SELECT elo FROM chatters WHERE user_id = ?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            await self.conn.execute(
                "INSERT INTO chatters (user_id, display_name, elo, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (user_id, display_name, self.starting_elo, now, now),
            )
            await self.conn.commit()
            return self.starting_elo
        await self.conn.execute(
            "UPDATE chatters SET display_name = ?, updated_at = ? WHERE user_id = ?",
            (display_name, now, user_id),
        )
        await self.conn.commit()
        return row["elo"]

    async def get_elo(self, user_id: str) -> int:
        async with self.conn.execute(
            "SELECT elo FROM chatters WHERE user_id = ?", (user_id,)
        ) as cur:
            row = await cur.fetchone()
        return row["elo"] if row else self.starting_elo

    async def get_elos(self, user_ids: Iterable[str]) -> dict[str, int]:
        ids = list(user_ids)
        if not ids:
            return {}
        placeholders = ",".join("?" * len(ids))
        async with self.conn.execute(
            f"SELECT user_id, elo FROM chatters WHERE user_id IN ({placeholders})",
            ids,
        ) as cur:
            rows = await cur.fetchall()
        return {row["user_id"]: row["elo"] for row in rows}

    async def update_elos(self, deltas: dict[str, int]) -> None:
        if not deltas:
            return
        now = int(time.time())
        await self.conn.executemany(
            "UPDATE chatters SET elo = elo + ?, updated_at = ? WHERE user_id = ?",
            [(delta, now, uid) for uid, delta in deltas.items()],
        )
        await self.conn.commit()

    async def increment_stats(self, played: list[str], winner: str | None) -> None:
        if played:
            await self.conn.executemany(
                "UPDATE chatters SET rounds_played = rounds_played + 1 WHERE user_id = ?",
                [(uid,) for uid in played],
            )
        if winner:
            await self.conn.execute(
                "UPDATE chatters SET rounds_won = rounds_won + 1 WHERE user_id = ?",
                (winner,),
            )
        await self.conn.commit()

    async def leaderboard(self, limit: int = 10) -> list[dict]:
        async with self.conn.execute(
            "SELECT user_id, display_name, elo, rounds_played, rounds_won "
            "FROM chatters ORDER BY elo DESC LIMIT ?",
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [dict(row) for row in rows]

    async def create_round(self, prompt: str, source: str) -> int:
        now = int(time.time())
        cur = await self.conn.execute(
            "INSERT INTO rounds (prompt, prompt_source, started_at) VALUES (?, ?, ?)",
            (prompt, source, now),
        )
        await self.conn.commit()
        return cur.lastrowid  # type: ignore[return-value]

    async def end_round(self, round_id: int) -> None:
        await self.conn.execute(
            "UPDATE rounds SET ended_at = ? WHERE round_id = ?",
            (int(time.time()), round_id),
        )
        await self.conn.commit()

    async def record_submission(
        self, round_id: int, user_id: str, text: str
    ) -> int:
        now = int(time.time())
        # Replace prior submission from same user in same round.
        await self.conn.execute(
            "DELETE FROM submissions WHERE round_id = ? AND user_id = ?",
            (round_id, user_id),
        )
        cur = await self.conn.execute(
            "INSERT INTO submissions (round_id, user_id, text, submitted_at) "
            "VALUES (?, ?, ?, ?)",
            (round_id, user_id, text, now),
        )
        await self.conn.commit()
        return cur.lastrowid  # type: ignore[return-value]

    async def round_submissions(self, round_id: int) -> list[dict]:
        async with self.conn.execute(
            "SELECT s.submission_id, s.user_id, s.text, s.submitted_at, c.display_name, c.elo "
            "FROM submissions s JOIN chatters c ON c.user_id = s.user_id "
            "WHERE s.round_id = ? ORDER BY s.submitted_at ASC",
            (round_id,),
        ) as cur:
            rows = await cur.fetchall()
        return [dict(row) for row in rows]

    async def mark_shortlisted(self, submission_ids: list[int]) -> None:
        if not submission_ids:
            return
        await self.conn.executemany(
            "UPDATE submissions SET was_shortlisted = 1 WHERE submission_id = ?",
            [(sid,) for sid in submission_ids],
        )
        await self.conn.commit()

    async def mark_picked(self, submission_ids: list[int]) -> None:
        if not submission_ids:
            return
        await self.conn.executemany(
            "UPDATE submissions SET was_picked = 1 WHERE submission_id = ?",
            [(sid,) for sid in submission_ids],
        )
        await self.conn.commit()

    async def set_votes(self, votes_by_submission: dict[int, int]) -> None:
        if not votes_by_submission:
            return
        await self.conn.executemany(
            "UPDATE submissions SET votes = ? WHERE submission_id = ?",
            [(v, sid) for sid, v in votes_by_submission.items()],
        )
        await self.conn.commit()
