"""Fake chatter — drives the game so the demo at quiplash.reyvon.gay looks alive.

Polls /state. On each new round:
  * during COLLECT: stages 6–14 random submissions across the window
  * during VOTE:    casts 10–20 votes biased toward one pick (so a clear winner
    emerges most rounds, with the occasional close finish)

Usage:
    python scripts/fake_chat_bot.py [--target http://127.0.0.1:8080]

systemd unit: jackbox-neuro-fakechat.service.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import random
from urllib.parse import urlparse

import websockets  # noqa: F401  (only to ensure venv has it)
import json
import urllib.request

logger = logging.getLogger("fakechat")

# ---------- Pools ---------------------------------------------------------

USERNAMES = [
    "snail_pilot", "void_witch", "lemon_lord", "rat_king", "biscuit_thief",
    "arson_enthusiast", "chronologist", "cheeseburger_42", "bone_apple_tea",
    "moth_lawyer", "stair_inspector", "crustacean_supremacy", "lukewarm_take",
    "former_centaur", "nocturnal_clerk", "dial_up_ghost", "feral_accountant",
    "tax_haunting", "sock_pessimist", "elevator_optimist", "tuna_disrespecter",
    "barbed_wire_poet", "linoleum_dreams", "denim_archeologist", "sandwich_loaner",
    "glasses_misplacer", "corn_correspondent", "thursday_only", "vapid_oracle",
    "low_resolution", "asymptote_kid", "mall_revenant", "expired_coupon",
    "sentient_furniture", "bootleg_centaur", "lukewarm_milk", "echoey_basement",
    "regret_collector", "loud_phone_guy", "wispy_betrayal",
]

ANSWERS = [
    "made entirely of regret and side-eye",
    "now with 30% more raccoon",
    "the sandwich your therapist warned you about",
    "loved by lawyers, feared by livers",
    "because the moon owes me money",
    "we put the 'ugh' in nuggets",
    "open until your dignity closes",
    "free toy, free cardiologist",
    "the part of the iceberg with anxiety",
    "endorsed by three confused goats",
    "void-certified, owl-approved",
    "tastes like a haunted weekend",
    "designed by a committee of one wet seagull",
    "for when the void wants snacks",
    "a crime, but make it cozy",
    "shelved between dreams and obligations",
    "the official drink of giving up early",
    "engineered by a man named Greg, twice",
    "imagine a chair, but emotionally",
    "your dad’s playlist achieves sentience",
    "discovered between the couch cushions of history",
    "everyone’s third-favorite condiment",
    "comes with a complimentary existential drift",
    "smaller than a regret, larger than a yawn",
    "approved by an aunt who collects spoons",
    "proudly mid since 1983",
    "soft launch of the apocalypse",
    "furiously medium",
    "dipped in lukewarm forgiveness",
    "tested on absolutely no one",
    "now with the texture of a phone call",
    "perfect for sending to a coworker named Brent",
    "found in the back of a drawer that doesn’t exist",
    "moist enough to alarm a librarian",
    "haunted by a single grandmother",
    "approved by the EU and disowned by the moon",
    "the official scent of car insurance",
    "mostly air, a little betrayal",
    "wears jeans on the weekend",
    "the unofficial sponsor of getting the ick",
    "if despair were chunky",
    "available wherever your hopes used to be",
    "extra peeled, like a Tuesday",
    "the unsung hero of a poorly-lit aisle",
    "guaranteed to confuse a centaur",
    "the soft, wet sound of compliance",
    "formerly cursed, now mildly inconvenient",
    "served with an apology",
    "infused with rage and seafoam",
    "endorsed by a town with one stoplight",
]


# ---------- HTTP helpers (no extra deps; we already have aiohttp via uvicorn,
#            but plain urllib is enough and avoids drift) -------------------

def _http_get_json(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=4) as r:
        return json.loads(r.read())


def _http_post_json(url: str, body: dict) -> None:
    req = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"content-type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=4) as r:
        r.read()


async def _post(target: str, path: str, body: dict) -> None:
    url = f"{target.rstrip('/')}{path}"
    try:
        await asyncio.to_thread(_http_post_json, url, body)
    except Exception as e:
        logger.debug("POST %s failed: %s", path, e)


async def _get(target: str, path: str) -> dict:
    url = f"{target.rstrip('/')}{path}"
    return await asyncio.to_thread(_http_get_json, url)


# ---------- Bot logic -----------------------------------------------------

class FakeChat:
    def __init__(self, target: str) -> None:
        self.target = target
        self.handled_collect: int | None = None  # round_id we already submitted for
        self.handled_vote: int | None = None     # round_id we already voted for
        self.collect_task: asyncio.Task | None = None
        self.vote_task: asyncio.Task | None = None

    async def run(self) -> None:
        while True:
            try:
                state = await _get(self.target, "/state")
            except Exception as e:
                logger.warning("state fetch failed: %s", e)
                await asyncio.sleep(2.0)
                continue

            phase = state.get("phase")
            round_id = state.get("round_id")
            time_remaining = float(state.get("time_remaining") or 0.0)

            if (
                phase == "collect"
                and round_id is not None
                and self.handled_collect != round_id
                and time_remaining > 4.0  # don't bother if window is almost gone
            ):
                self.handled_collect = round_id
                self.collect_task = asyncio.create_task(
                    self._do_collect(round_id, time_remaining)
                )

            elif (
                phase == "vote"
                and round_id is not None
                and self.handled_vote != round_id
                and time_remaining > 2.0
            ):
                self.handled_vote = round_id
                picks = state.get("picks") or []
                self.vote_task = asyncio.create_task(
                    self._do_vote(round_id, picks, time_remaining)
                )

            await asyncio.sleep(0.8)

    async def _do_collect(self, round_id: int, total_seconds: float) -> None:
        n = random.randint(6, 14)
        users = random.sample(USERNAMES, k=min(n, len(USERNAMES)))
        answers = random.sample(ANSWERS, k=min(n, len(ANSWERS)))
        # Stagger across the first ~80% of the collect window so submissions
        # trickle in like real chat.
        window = max(2.0, total_seconds * 0.85)
        offsets = sorted(random.uniform(0.5, window) for _ in range(n))

        logger.info("round %d: queuing %d submissions over %.1fs", round_id, n, window)
        start = asyncio.get_running_loop().time()
        for i, off in enumerate(offsets):
            wait = (start + off) - asyncio.get_running_loop().time()
            if wait > 0:
                await asyncio.sleep(wait)
            user = users[i]
            text = answers[i]
            await _post(
                self.target,
                "/mock/chat",
                {"user_id": user, "user": user, "text": f"!q {text}"},
            )

    async def _do_vote(self, round_id: int, picks: list[dict], total_seconds: float) -> None:
        if not picks:
            return
        n = random.randint(10, 20)
        # Bias toward one pick — most rounds have a clear-ish winner.
        weights = [random.random() ** 2 for _ in picks]
        # Boost the highest-weighted one further.
        if weights:
            mx = max(weights)
            i_mx = weights.index(mx)
            weights[i_mx] *= 1.8

        # Voters separate from submitters so we don't accidentally try to vote
        # for own submission (server rejects, but cleaner).
        voter_pool = [f"viewer_{i}" for i in range(200)]
        voters = random.sample(voter_pool, k=min(n, len(voter_pool)))

        window = max(2.0, total_seconds * 0.8)
        offsets = sorted(random.uniform(0.3, window) for _ in range(n))

        logger.info(
            "round %d: queuing %d votes over %.1fs (picks=%d, weights=%s)",
            round_id, n, window, len(picks),
            [round(w, 2) for w in weights],
        )
        start = asyncio.get_running_loop().time()
        for i, off in enumerate(offsets):
            wait = (start + off) - asyncio.get_running_loop().time()
            if wait > 0:
                await asyncio.sleep(wait)
            chosen_idx = random.choices(range(len(picks)), weights=weights, k=1)[0]
            await _post(
                self.target,
                "/mock/chat",
                {
                    "user_id": voters[i],
                    "user": voters[i],
                    "text": f"!v {chosen_idx + 1}",
                },
            )


async def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--target", default="http://127.0.0.1:8080")
    args = p.parse_args()

    parsed = urlparse(args.target)
    if parsed.scheme not in ("http", "https"):
        raise SystemExit(f"--target must be http(s): got {args.target}")

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(name)s] %(message)s",
        datefmt="%H:%M:%S",
    )
    logger.info("fakechat targeting %s", args.target)
    bot = FakeChat(args.target)
    await bot.run()


if __name__ == "__main__":
    asyncio.run(main())
