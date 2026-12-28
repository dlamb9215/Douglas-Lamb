"""Research-only teammate usage redistribution from verified NBA game logs.

This estimates how much recent offensive workload was held by officially OUT
players and applies a conservative, capped scenario multiplier to active
players' scoring/creation rates. It is not a team-points-above-replacement
model and never changes team score projections or betting eligibility.
"""
from __future__ import annotations

import math
import re
from typing import Any

REDISTRIBUTED_STATS = ("points", "threes", "assists", "turnovers")


def _name_key(value: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").casefold()))


def _usage_volume(games: list[dict[str, Any]], minutes: float) -> float | None:
    valid = [
        row for row in games
        if all(isinstance(row.get(key), (int, float)) and not isinstance(row.get(key), bool)
               and math.isfinite(float(row[key])) and float(row[key]) >= 0
               for key in ("minutes", "fga", "fta", "turnovers"))
        and float(row["minutes"]) > 0
    ]
    total_minutes = sum(float(row["minutes"]) for row in valid)
    if not valid or total_minutes <= 0:
        return None
    used = sum(float(row["fga"]) + 0.44 * float(row["fta"]) + float(row["turnovers"])
               for row in valid)
    per36 = used / total_minutes * 36
    return per36 * minutes / 36


def derive_vacated_usage_multipliers(
    players: list[dict[str, Any]],
    game_logs: dict[str, list[dict[str, Any]]],
    *,
    out_player_names: set[str],
    projected_minutes: dict[str, float],
    redistribution_fraction: float = 0.5,
    maximum_multiplier: float = 1.2,
) -> dict[str, dict[str, float]]:
    """Return capped, conservative scoring/creation multipliers for active players.

    Player keys are normalized names. Out-player workload uses their recent
    historical minutes; active workload uses game-specific projected minutes.
    If required usage evidence is missing, no boost is emitted.
    """
    if not isinstance(redistribution_fraction, (int, float)) or isinstance(redistribution_fraction, bool) or not 0 <= redistribution_fraction <= 1:
        raise ValueError("redistribution_fraction must be between 0 and 1")
    if not isinstance(maximum_multiplier, (int, float)) or isinstance(maximum_multiplier, bool) or not 1 <= maximum_multiplier <= 1.5:
        raise ValueError("maximum_multiplier must be between 1 and 1.5")
    out_keys = {_name_key(name) for name in out_player_names}
    out_volume = 0.0
    active_volume = 0.0
    active_keys = []
    for player in players:
        name = str(player.get("name", "")).strip()
        key = _name_key(name)
        if not key:
            continue
        logs = game_logs.get(key, [])
        if key in out_keys:
            recent = logs[-5:]
            observed_minutes = sum(
                float(row["minutes"]) for row in recent
                if isinstance(row.get("minutes"), (int, float)) and not isinstance(row.get("minutes"), bool)
                and math.isfinite(float(row["minutes"])) and float(row["minutes"]) > 0
            ) / max(1, sum(
                1 for row in recent
                if isinstance(row.get("minutes"), (int, float)) and not isinstance(row.get("minutes"), bool)
                and math.isfinite(float(row["minutes"])) and float(row["minutes"]) > 0
            ))
            volume = _usage_volume(recent, observed_minutes) if observed_minutes > 0 else None
            if volume is not None:
                out_volume += volume
        elif key in projected_minutes:
            volume = _usage_volume(logs[-10:], float(projected_minutes[key]))
            if volume is not None:
                active_volume += volume
                active_keys.append(key)
    if out_volume <= 0 or active_volume <= 0 or not active_keys:
        return {}
    multiplier = min(float(maximum_multiplier),
                     1.0 + float(redistribution_fraction) * out_volume / active_volume)
    return {
        key: {stat: round(multiplier, 4) for stat in REDISTRIBUTED_STATS}
        for key in active_keys
    }
