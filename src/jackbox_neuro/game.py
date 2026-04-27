"""Game state machine.

Phases:
  IDLE -> PROMPT -> COLLECT -> SHORTLIST -> NEURO_PICK -> READ -> VOTE -> RESULTS -> (loop)

The state machine is async and pushes a `StateView` snapshot to subscribers
(currently the FastAPI overlay broadcaster) on every transition and on
periodic ticks (timer countdown, submission count, vote tallies).
"""

from __future__ import annotations

import asyncio
import json
import logging
import random
import re
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable

from .chat.base import ChatAdapter, ChatMessage
from .config import Config
from .db import Database
from .elo import round_deltas
from .filters import ContentFilter, FilterResult
from .neuro_client import Action, NeuroClient
from .prompts import random_prompt

logger = logging.getLogger(__name__)

Q_RE = re.compile(r"^!q\s+(.+)$", re.IGNORECASE)
V_RE = re.compile(r"^!v\s+(\d+)\s*$", re.IGNORECASE)


class Phase(str, Enum):
    IDLE = "idle"
    PROMPT = "prompt"
    COLLECT = "collect"
    SHORTLIST = "shortlist"
    NEURO_PICK = "neuro_pick"
    READ = "read"
    VOTE = "vote"
    RESULTS = "results"


@dataclass
class Pick:
    submission_id: int
    user_id: str
    display_name: str
    text: str
    votes: int = 0


@dataclass
class StateView:
    phase: Phase
    round_id: int | None
    prompt: str
    time_remaining: float
    submission_count: int
    picks: list[dict] = field(default_factory=list)
    leaderboard: list[dict] = field(default_factory=list)
    winner: dict | None = None
    deltas: dict[str, int] = field(default_factory=dict)
    notice: str | None = None  # transient banner ("Neuro is choosing...", etc.)

    def to_dict(self) -> dict[str, Any]:
        return {
            "phase": self.phase.value,
            "round_id": self.round_id,
            "prompt": self.prompt,
            "time_remaining": round(self.time_remaining, 2),
            "submission_count": self.submission_count,
            "picks": self.picks,
            "leaderboard": self.leaderboard,
            "winner": self.winner,
            "deltas": self.deltas,
            "notice": self.notice,
        }


StateListener = Callable[[StateView], Awaitable[None]]


class Game:
    def __init__(
        self,
        *,
        config: Config,
        db: Database,
        chat: ChatAdapter,
        neuro: NeuroClient,
        content_filter: ContentFilter,
    ) -> None:
        self.cfg = config
        self.db = db
        self.chat = chat
        self.neuro = neuro
        self.filter = content_filter

        self._listeners: list[StateListener] = []
        self._loop_task: asyncio.Task | None = None
        self._stop = asyncio.Event()

        # Mutable round state ------------------------------------------------
        self.phase = Phase.IDLE
        self.round_id: int | None = None
        self.prompt: str = ""
        self.prompt_source: str = ""
        self.deadline: float = 0.0  # monotonic-ish wall time
        self.submissions: dict[str, dict] = {}  # user_id -> submission dict
        self.picks: list[Pick] = []
        self.votes: dict[str, int] = {}  # voter user_id -> pick index
        self.winner: Pick | None = None
        self.deltas: dict[str, int] = {}
        self.notice: str | None = None

    # -- Lifecycle ----------------------------------------------------------

    async def start(self) -> None:
        self.chat.set_handler(self._on_chat_message)
        self._loop_task = asyncio.create_task(self._run(), name="game-loop")

    async def stop(self) -> None:
        self._stop.set()
        if self._loop_task is not None:
            self._loop_task.cancel()

    def add_listener(self, listener: StateListener) -> None:
        self._listeners.append(listener)

    # -- Public state -------------------------------------------------------

    def snapshot(self) -> StateView:
        time_remaining = max(0.0, self.deadline - time.monotonic())
        return StateView(
            phase=self.phase,
            round_id=self.round_id,
            prompt=self.prompt,
            time_remaining=time_remaining,
            submission_count=len(self.submissions),
            picks=[
                {
                    "index": i + 1,
                    "submission_id": p.submission_id,
                    "user": p.display_name,
                    "text": p.text,
                    "votes": p.votes,
                }
                for i, p in enumerate(self.picks)
            ],
            leaderboard=[],  # populated separately during RESULTS
            winner=(
                {
                    "submission_id": self.winner.submission_id,
                    "user": self.winner.display_name,
                    "text": self.winner.text,
                    "votes": self.winner.votes,
                }
                if self.winner
                else None
            ),
            deltas=self.deltas,
            notice=self.notice,
        )

    async def _broadcast(self) -> None:
        snap = self.snapshot()
        # Attach leaderboard during RESULTS phase only, to avoid hitting DB on every tick.
        if self.phase == Phase.RESULTS:
            snap.leaderboard = await self.db.leaderboard(limit=10)
        for l in list(self._listeners):
            try:
                await l(snap)
            except Exception:
                logger.exception("state listener failed")

    # -- Main loop ----------------------------------------------------------

    async def _run(self) -> None:
        try:
            while not self._stop.is_set():
                await self._run_one_round()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("game loop crashed")

    async def _run_one_round(self) -> None:
        self._reset_round()

        # 1) PROMPT — ask Neuro to author one, fall back to bank on timeout.
        self.phase = Phase.PROMPT
        self.notice = "Neuro is writing a prompt…"
        await self._broadcast()

        prompt, source = await self._gen_prompt()
        self.prompt = prompt
        self.prompt_source = source
        self.round_id = await self.db.create_round(prompt, source)
        logger.info("round %d prompt (%s): %s", self.round_id, source, prompt)

        # 2) COLLECT
        self.phase = Phase.COLLECT
        self.notice = None
        await self._set_deadline(self.cfg.collect_seconds)
        await self.neuro.context(
            f"Round started. Prompt: {prompt}. Chat has "
            f"{self.cfg.collect_seconds}s to submit answers via !q.",
            silent=True,
        )
        await self._tick_until_deadline()

        # 3) SHORTLIST
        self.phase = Phase.SHORTLIST
        self.notice = "Choosing shortlist…"
        await self._broadcast()
        shortlist = await self._build_shortlist()
        if not shortlist:
            logger.info("no submissions; ending round early")
            await self._end_with_no_winner()
            return

        # 4) NEURO_PICK
        self.phase = Phase.NEURO_PICK
        self.notice = "Neuro is choosing the funniest answers…"
        await self._broadcast()
        chosen = await self._neuro_pick(shortlist)
        await self.db.mark_picked([s["submission_id"] for s in chosen])
        self.picks = [
            Pick(
                submission_id=s["submission_id"],
                user_id=s["user_id"],
                display_name=s["display_name"],
                text=s["text"],
            )
            for s in chosen
        ]

        # 5) READ — brief moment for Neuro to read; overlay shows numbered cards.
        self.phase = Phase.READ
        self.notice = "Neuro is reading the picks aloud…"
        await self._set_deadline(min(8, max(4, len(self.picks) * 2)))
        await self.neuro.context(
            "Reading the picks now:\n"
            + "\n".join(f"{i+1}) {p.text}" for i, p in enumerate(self.picks)),
            silent=False,
        )
        await self._broadcast()
        await self._tick_until_deadline()

        # 6) VOTE
        self.phase = Phase.VOTE
        self.notice = f"Vote with !v 1–{len(self.picks)}"
        await self._set_deadline(self.cfg.vote_seconds)
        await self.neuro.context(
            f"Voting open for {self.cfg.vote_seconds}s. Chat votes with !v <number>.",
            silent=True,
        )
        await self._tick_until_deadline()

        # 7) RESULTS
        await self._tally_and_finish()

    # -- Phase helpers ------------------------------------------------------

    def _reset_round(self) -> None:
        self.round_id = None
        self.prompt = ""
        self.prompt_source = ""
        self.submissions = {}
        self.picks = []
        self.votes = {}
        self.winner = None
        self.deltas = {}
        self.notice = None
        self.deadline = 0.0

    async def _set_deadline(self, seconds: float) -> None:
        self.deadline = time.monotonic() + seconds
        await self._broadcast()

    async def _tick_until_deadline(self) -> None:
        # Send a fresh snapshot every 0.5s while we're in this phase.
        while time.monotonic() < self.deadline and not self._stop.is_set():
            await asyncio.sleep(0.5)
            await self._broadcast()

    async def _gen_prompt(self) -> tuple[str, str]:
        action = Action(
            name="submit_prompt",
            description=(
                "Author the round's question — a short, punchy fill-in-the-blank "
                "or open prompt for chat to write a funny answer to. "
                "Examples: 'Why you should never trust a clown', "
                "'A new feature for smartphones that nobody asked for'."
            ),
            schema={
                "type": "object",
                "properties": {
                    "prompt": {"type": "string", "minLength": 4, "maxLength": 200}
                },
                "required": ["prompt"],
            },
        )
        try:
            await self.neuro.register_actions([action])
            try:
                _, payload = await self.neuro.force_action(
                    action_names=[action.name],
                    query=(
                        "You're hosting Quiplash. Write a funny prompt for chat "
                        "to answer. One sentence; no quotation marks; under 120 chars."
                    ),
                    timeout=self.cfg.neuro_prompt_timeout,
                    priority="high",
                )
                raw_prompt = str(payload.get("prompt", "")).strip()
                checked: FilterResult = self.filter.check(
                    source="neuro_prompt", user="neuro", text=raw_prompt
                )
                if checked.allow and checked.text:
                    return checked.text, "neuro"
                logger.warning("Neuro prompt rejected by filter: %s", checked.reason)
            finally:
                await self.neuro.unregister_actions([action.name])
        except (asyncio.TimeoutError, ConnectionError, ValueError) as e:
            logger.info("Neuro prompt fallback (%s)", type(e).__name__)
        except Exception:
            logger.exception("Neuro prompt errored; using bank")

        return random_prompt(), "bank"

    async def _build_shortlist(self) -> list[dict]:
        rows = await self.db.round_submissions(self.round_id)
        if not rows:
            return []

        size = self.cfg.shortlist_size
        newcomer_slots = min(self.cfg.newcomer_slots, size)
        newcomers = [r for r in rows if r["elo"] < self.cfg.newcomer_elo_threshold]
        veterans = [r for r in rows if r["elo"] >= self.cfg.newcomer_elo_threshold]

        # Veterans: by ELO desc, FCFS tiebreak (rows already in submitted_at asc).
        veterans.sort(key=lambda r: (-r["elo"], r["submitted_at"]))

        chosen: list[dict] = []
        if newcomer_slots and newcomers:
            random.shuffle(newcomers)
            chosen.extend(newcomers[:newcomer_slots])

        remaining = size - len(chosen)
        if remaining > 0:
            taken_ids = {r["submission_id"] for r in chosen}
            chosen.extend(
                [r for r in veterans if r["submission_id"] not in taken_ids][:remaining]
            )
            # If we still have room (few veterans), backfill with extra newcomers.
            if len(chosen) < size:
                taken_ids = {r["submission_id"] for r in chosen}
                chosen.extend(
                    [r for r in newcomers if r["submission_id"] not in taken_ids][
                        : size - len(chosen)
                    ]
                )

        # Stable order for display: keep newcomers first then veterans.
        await self.db.mark_shortlisted([s["submission_id"] for s in chosen])
        return chosen

    async def _neuro_pick(self, shortlist: list[dict]) -> list[dict]:
        # Lower bound on M so VOTE has at least 2 options.
        target_m = min(max(3, min(5, len(shortlist))), len(shortlist))

        action = Action(
            name="pick_answers",
            description=(
                f"From the numbered shortlist (1..{len(shortlist)}), pick the "
                f"{target_m} funniest answers and return their 1-based indices."
            ),
            schema={
                "type": "object",
                "properties": {
                    "indices": {
                        "type": "array",
                        "items": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": len(shortlist),
                        },
                        "minItems": 2,
                        "maxItems": min(len(shortlist), 6),
                    },
                    "commentary": {"type": "string", "maxLength": 240},
                },
                "required": ["indices"],
            },
        )

        # Send the shortlist as context plus structured state.
        listing = "\n".join(
            f"{i+1}) {s['text']}" for i, s in enumerate(shortlist)
        )
        await self.neuro.context(
            f"Prompt: {self.prompt}\n\nShortlist (chat answers):\n{listing}\n\n"
            f"Pick the {target_m} funniest and return their indices.",
            silent=True,
        )
        state_json = json.dumps(
            {
                "round_id": self.round_id,
                "prompt": self.prompt,
                "shortlist_size": len(shortlist),
                "candidates": [
                    {"index": i + 1, "text": s["text"]}
                    for i, s in enumerate(shortlist)
                ],
            }
        )

        try:
            await self.neuro.register_actions([action])
            picked_indices: list[int] = []
            for attempt, prio in enumerate(("high", "critical")):
                try:
                    _, payload = await self.neuro.force_action(
                        action_names=[action.name],
                        query=f"Pick the {target_m} funniest answers from the shortlist.",
                        state=state_json,
                        priority=prio,
                        timeout=self.cfg.neuro_pick_timeout,
                    )
                    raw = payload.get("indices") or []
                    if isinstance(raw, list):
                        for v in raw:
                            try:
                                idx = int(v)
                            except (TypeError, ValueError):
                                continue
                            if 1 <= idx <= len(shortlist) and idx not in picked_indices:
                                picked_indices.append(idx)
                    if picked_indices:
                        break
                    logger.info(
                        "Neuro picked nothing on attempt %d; retrying", attempt + 1
                    )
                except (asyncio.TimeoutError, ConnectionError, ValueError) as e:
                    logger.info(
                        "force_action attempt %d failed: %s",
                        attempt + 1,
                        type(e).__name__,
                    )
            await self.neuro.unregister_actions([action.name])
        except Exception:
            logger.exception("Neuro pick errored; falling back to ELO-top-M")
            picked_indices = []
            try:
                await self.neuro.unregister_actions([action.name])
            except Exception:
                pass

        if not picked_indices:
            # Fallback: pick top-M by submitter ELO (already sorted within shortlist
            # for veterans; recompute for safety).
            by_elo = sorted(
                shortlist, key=lambda r: (-r["elo"], r["submitted_at"])
            )
            picked_indices = [
                shortlist.index(r) + 1 for r in by_elo[:target_m]
            ]

        # Resolve indices to submissions, preserving Neuro's order.
        return [shortlist[i - 1] for i in picked_indices[:6]]

    async def _tally_and_finish(self) -> None:
        votes_by_index: dict[int, int] = {}
        for idx in self.votes.values():
            votes_by_index[idx] = votes_by_index.get(idx, 0) + 1

        for i, p in enumerate(self.picks):
            p.votes = votes_by_index.get(i, 0)

        if self.picks:
            top = max(self.picks, key=lambda p: p.votes)
            self.winner = top if top.votes > 0 else None
        else:
            self.winner = None

        # Persist vote counts.
        await self.db.set_votes({p.submission_id: p.votes for p in self.picks})

        # ELO update.
        picked_user_ids = [p.user_id for p in self.picks]
        not_picked = [
            uid for uid in self.submissions.keys() if uid not in picked_user_ids
        ]
        all_relevant = list(set(picked_user_ids + not_picked))
        elos = await self.db.get_elos(all_relevant)
        # Ensure every user has an ELO.
        for uid in all_relevant:
            elos.setdefault(uid, self.cfg.starting_elo)
        deltas = round_deltas(
            elos=elos,
            picked_user_ids=picked_user_ids,
            winner_user_id=self.winner.user_id if self.winner else None,
            submitted_but_not_picked=not_picked,
            k=self.cfg.elo_k,
        )
        self.deltas = deltas
        await self.db.update_elos(deltas)
        await self.db.increment_stats(
            played=list(self.submissions.keys()),
            winner=self.winner.user_id if self.winner else None,
        )

        # RESULTS phase
        self.phase = Phase.RESULTS
        self.notice = "Round results"
        if self.winner:
            await self.neuro.context(
                f"Winner: {self.winner.display_name} with "
                f"\"{self.winner.text}\" ({self.winner.votes} votes). "
                f"They gain {deltas.get(self.winner.user_id, 0)} ELO.",
                silent=False,
            )
        else:
            await self.neuro.context(
                "No votes this round, no winner.", silent=False
            )
        await self._set_deadline(self.cfg.results_seconds)
        await self._tick_until_deadline()

        if self.round_id is not None:
            await self.db.end_round(self.round_id)

    async def _end_with_no_winner(self) -> None:
        self.phase = Phase.RESULTS
        self.notice = "No submissions."
        await self.neuro.context(
            "Nobody submitted this round. Skipping.", silent=False
        )
        await self._set_deadline(max(3, self.cfg.results_seconds // 2))
        await self._tick_until_deadline()
        if self.round_id is not None:
            await self.db.end_round(self.round_id)

    # -- Chat ingestion -----------------------------------------------------

    async def _on_chat_message(self, msg: ChatMessage) -> None:
        text = msg.text.strip()
        if not text or not text.startswith("!"):
            return

        # Always upsert chatter so we have a row even before they win.
        await self.db.upsert_chatter(msg.user_id, msg.display_name)

        m = Q_RE.match(text)
        if m:
            await self._handle_submission(msg, m.group(1))
            return

        m = V_RE.match(text)
        if m:
            await self._handle_vote(msg, int(m.group(1)))
            return

    async def _handle_submission(self, msg: ChatMessage, raw_answer: str) -> None:
        if self.phase != Phase.COLLECT or self.round_id is None:
            return
        check = self.filter.check(
            source="chat_submission", user=msg.user_id, text=raw_answer
        )
        if not check.allow:
            logger.debug(
                "filtered submission from %s: %s", msg.user_id, check.reason
            )
            return
        text = check.text[: self.cfg.max_answer_len]
        sub_id = await self.db.record_submission(self.round_id, msg.user_id, text)
        self.submissions[msg.user_id] = {
            "submission_id": sub_id,
            "user_id": msg.user_id,
            "display_name": msg.display_name,
            "text": text,
        }
        # No broadcast on every submission — the timer tick handles count refresh.

    async def _handle_vote(self, msg: ChatMessage, n: int) -> None:
        if self.phase != Phase.VOTE:
            return
        if not (1 <= n <= len(self.picks)):
            return
        # Forbid voting for your own answer.
        if self.picks[n - 1].user_id == msg.user_id:
            return
        self.votes[msg.user_id] = n - 1  # store 0-indexed
        # Live tally for overlay.
        for i, p in enumerate(self.picks):
            p.votes = sum(1 for v in self.votes.values() if v == i)
