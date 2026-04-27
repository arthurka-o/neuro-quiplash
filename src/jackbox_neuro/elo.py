"""Elo rating updates for multi-player rounds.

Model: each round produces a winner among M picked submissions. The winner
"beats" each non-winner pairwise; non-winners "lose" only to the winner
(they don't play each other). This is a simplified tournament Elo.

Submitters whose submissions were not picked still get a tiny participation
bonus so the floor doesn't stagnate for newcomers.
"""

from __future__ import annotations


def expected_score(rating_a: int, rating_b: int) -> float:
    return 1.0 / (1.0 + 10 ** ((rating_b - rating_a) / 400.0))


def round_deltas(
    *,
    elos: dict[str, int],
    picked_user_ids: list[str],
    winner_user_id: str | None,
    submitted_but_not_picked: list[str],
    k: int,
    participation_bonus: int = 2,
) -> dict[str, int]:
    """Compute integer ELO deltas for everyone involved in a round.

    Args:
        elos: current ELO of every relevant user (must include all picked + the
              non-picked submitters you care about).
        picked_user_ids: users whose submissions were read by the host.
        winner_user_id: the chat-vote winner; may be None (no votes / tie /
              skipped).
        submitted_but_not_picked: users who submitted but weren't shortlisted/picked.
        k: K-factor.
        participation_bonus: flat ELO add for non-picked submitters.

    Returns:
        Mapping of user_id -> integer delta. Users not affected may be omitted.
    """
    deltas: dict[str, float] = {uid: 0.0 for uid in picked_user_ids}

    if winner_user_id is not None and winner_user_id in deltas:
        winner_rating = elos[winner_user_id]
        for uid in picked_user_ids:
            if uid == winner_user_id:
                continue
            opp_rating = elos[uid]
            exp_w = expected_score(winner_rating, opp_rating)
            exp_l = expected_score(opp_rating, winner_rating)
            # Winner gets actual=1, opponent gets actual=0.
            deltas[winner_user_id] += k * (1.0 - exp_w)
            deltas[uid] += k * (0.0 - exp_l)

    out: dict[str, int] = {uid: round(d) for uid, d in deltas.items() if round(d) != 0}

    for uid in submitted_but_not_picked:
        if uid in out:
            out[uid] += participation_bonus
        else:
            out[uid] = participation_bonus

    return out
