"""Conservative NFL vacated-volume scenarios for confirmed active starters.

This redistributes only observed recent targets/carries from officially OUT
players. It is a provisional player-prop scenario, not a team scoring or EPA
replacement-value model, and never makes a player betting-eligible.
"""
from __future__ import annotations

import math


def _volume(player, key):
    value = player.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return 0.0
    value = float(value)
    return value if math.isfinite(value) and value > 0 else 0.0


def _share_weights(players, fallback_key):
    """Use recent snap share as role evidence, falling back to observed volume."""
    raw = []
    for player in players:
        snap = player.get("offense_snap_pct_avg")
        if isinstance(snap, (int, float)) and not isinstance(snap, bool) and math.isfinite(float(snap)) and float(snap) > 0:
            raw.append(float(snap))
        else:
            raw.append(_volume(player, fallback_key))
    total = sum(raw)
    if total <= 0:
        return [0.0 for _ in players]
    return [value / total for value in raw]


def build_vacated_workload_multipliers(
    player_pool: list[dict],
    confirmed_eligible: list[dict],
    *,
    redistribution_fraction: float = 0.5,
    maximum_multiplier: float = 1.2,
) -> dict[str, dict[str, float]]:
    """Allocate a shrunk share of OUT volume using each active player's role share."""
    if not isinstance(redistribution_fraction, (int, float)) or isinstance(redistribution_fraction, bool) or not 0 <= redistribution_fraction <= 1:
        raise ValueError("redistribution_fraction must be between 0 and 1")
    if not isinstance(maximum_multiplier, (int, float)) or isinstance(maximum_multiplier, bool) or not 1 <= maximum_multiplier <= 1.5:
        raise ValueError("maximum_multiplier must be between 1 and 1.5")
    confirmed = {
        (str(p.get("team", "")).upper(), str(p.get("name", "")).strip().casefold())
        for p in confirmed_eligible if p.get("officially_confirmed_starter") is True
    }
    result = {}
    for team in {str(p.get("team", "")).upper() for p in player_pool}:
        team_rows = [p for p in player_pool if str(p.get("team", "")).upper() == team]
        out_targets = sum(_volume(p, "targets_per_game") for p in team_rows
                          if str(p.get("injury_status", p.get("status", ""))).casefold() in {"out", "inactive", "ir", "injured reserve"}
                          and p.get("position") in {"RB", "WR", "TE"})
        out_carries = sum(_volume(p, "carries_per_game") for p in team_rows
                          if str(p.get("injury_status", p.get("status", ""))).casefold() in {"out", "inactive", "ir", "injured reserve"}
                          and p.get("position") == "RB")
        active_receivers = [p for p in team_rows
                            if p.get("position") in {"RB", "WR", "TE"}
                            and (team, str(p.get("name", "")).strip().casefold()) in confirmed]
        active_rbs = [p for p in active_receivers if p.get("position") == "RB"]
        target_weights = _share_weights(active_receivers, "targets_per_game")
        carry_weights = _share_weights(active_rbs, "carries_per_game")
        for index, player in enumerate(active_receivers):
            key = f"{team}:{str(player.get('name', '')).strip().casefold()}"
            baseline_targets = _volume(player, "targets_per_game")
            added_targets = out_targets * float(redistribution_fraction) * target_weights[index]
            target_multiplier = (
                min(float(maximum_multiplier), 1.0 + added_targets / baseline_targets)
                if baseline_targets > 0 else 1.0
            )
            carry_multiplier = 1.0
            if player.get("position") == "RB":
                rb_index = active_rbs.index(player)
                baseline_carries = _volume(player, "carries_per_game")
                added_carries = out_carries * float(redistribution_fraction) * carry_weights[rb_index]
                if baseline_carries > 0:
                    carry_multiplier = min(
                        float(maximum_multiplier), 1.0 + added_carries / baseline_carries
                    )
            if target_multiplier > 1 or carry_multiplier > 1:
                result[key] = {
                    "target_multiplier": round(target_multiplier, 4),
                    "carry_multiplier": round(carry_multiplier, 4),
                    "target_volume_share": round(target_weights[index], 4),
                    "role_weight_source": (
                        "recent offensive snap share"
                        if isinstance(player.get("offense_snap_pct_avg"), (int, float))
                        and float(player["offense_snap_pct_avg"]) > 0
                        else "recent target/carry volume fallback"
                    ),
                }
    return result


def apply_workload_multipliers(projection: dict, multipliers: dict[str, float]) -> dict:
    """Scale only stats directly linked to the redistributed opportunity."""
    result = dict(projection)
    stats = dict(projection.get("projected_stats", {}))
    target_factor = float(multipliers.get("target_multiplier", 1.0))
    carry_factor = float(multipliers.get("carry_multiplier", 1.0))
    target_stats = ("targets", "receptions", "receiving_yards", "receiving_tds")
    carry_stats = ("carries", "rushing_yards", "rushing_tds")
    for stat in target_stats:
        if isinstance(stats.get(stat), (int, float)) and not isinstance(stats.get(stat), bool):
            stats[stat] = round(float(stats[stat]) * target_factor, 4)
        sd_key = stat + "_stddev"
        if isinstance(stats.get(sd_key), (int, float)) and not isinstance(stats.get(sd_key), bool):
            stats[sd_key] = round(float(stats[sd_key]) * target_factor, 4)
    for stat in carry_stats:
        if isinstance(stats.get(stat), (int, float)) and not isinstance(stats.get(stat), bool):
            stats[stat] = round(float(stats[stat]) * carry_factor, 4)
        sd_key = stat + "_stddev"
        if isinstance(stats.get(sd_key), (int, float)) and not isinstance(stats.get(sd_key), bool):
            stats[sd_key] = round(float(stats[sd_key]) * carry_factor, 4)
    result["projected_stats"] = stats
    result["teammate_absence_workload_scenario"] = {
        "applied": target_factor > 1 or carry_factor > 1,
        "target_multiplier": target_factor,
        "carry_multiplier": carry_factor,
        "status": "EXPERIMENTAL_RESEARCH_SCENARIO_NOT_CALIBRATED",
        "source": "recent nflverse per-game usage plus official OUT designation and confirmed active starter list",
    }
    return result
