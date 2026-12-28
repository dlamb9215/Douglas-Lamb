"""Research-only NFL offensive EPA-above-replacement estimates.

Uses nflverse player EPA and snap counts, with position-specific replacement
rates and empirical-Bayes shrinkage. These are individual offensive context
estimates, not causal player value, defensive value, or calibrated team-score
adjustments. Never feed them directly into team scoring or BET eligibility.
"""
from __future__ import annotations

import math
from statistics import median


POSITION_FIELDS = {
    "QB": ("passing_epa_per_game", "rushing_epa_per_game"),
    "RB": ("rushing_epa_per_game", "receiving_epa_per_game"),
    "WR": ("receiving_epa_per_game",),
    "TE": ("receiving_epa_per_game",),
}


def _finite(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def _percentile(values, fraction):
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return None
    index = (len(ordered) - 1) * fraction
    lower = math.floor(index)
    upper = math.ceil(index)
    if lower == upper:
        return ordered[lower]
    return ordered[lower] * (upper - index) + ordered[upper] * (index - lower)


def estimate_offensive_epa_above_replacement(
    players: list[dict],
    *,
    projected_snaps_by_player: dict[str, float] | None = None,
    minimum_games: int = 3,
    minimum_position_peers: int = 5,
    prior_snaps: float = 100.0,
) -> dict:
    """Estimate player EPA above a positional 25th-percentile replacement rate.

    Keys in projected_snaps_by_player use TEAM:player name. Missing EPA
    observations or insufficient peer samples return explicit unavailable
    status rather than manufacturing a value.
    """
    if not isinstance(minimum_games, int) or isinstance(minimum_games, bool) or minimum_games < 1:
        raise ValueError("minimum_games must be a positive integer")
    if not isinstance(minimum_position_peers, int) or isinstance(minimum_position_peers, bool) or minimum_position_peers < 2:
        raise ValueError("minimum_position_peers must be an integer >= 2")
    if not _finite(prior_snaps) or float(prior_snaps) < 0:
        raise ValueError("prior_snaps must be finite and nonnegative")
    projected_snaps_by_player = projected_snaps_by_player or {}
    prepared = []
    for player in players:
        position = str(player.get("position", "")).upper()
        fields = POSITION_FIELDS.get(position)
        if not fields:
            continue
        games = player.get("games")
        snaps = player.get("offense_snaps_per_game")
        if not isinstance(games, int) or isinstance(games, bool) or games < minimum_games:
            continue
        if not _finite(snaps) or float(snaps) <= 0:
            continue
        observations = player.get("epa_observations_by_field")
        raw_fields = {
            "QB": ("passing_epa", "rushing_epa"),
            "RB": ("rushing_epa", "receiving_epa"),
            "WR": ("receiving_epa",),
            "TE": ("receiving_epa",),
        }[position]
        if not isinstance(observations, dict) or any(
            not isinstance(observations.get(field), int) or observations[field] < 1
            for field in raw_fields
        ):
            continue
        epa_fields = [player.get(field) for field in fields]
        if not all(_finite(value) for value in epa_fields):
            continue
        epa_per_game = sum(float(value) for value in epa_fields)
        prepared.append({
            "player": player,
            "position": position,
            "team": str(player.get("team", "")).upper(),
            "epa_per_snap": epa_per_game / float(snaps),
            "snaps_per_game": float(snaps),
            "games": games,
        })
    position_rates = {}
    for position in POSITION_FIELDS:
        rates = [row["epa_per_snap"] for row in prepared if row["position"] == position]
        if len(rates) >= minimum_position_peers:
            position_rates[position] = {
                "replacement_rate": _percentile(rates, 0.25),
                "prior_rate": median(rates),
                "peer_count": len(rates),
            }
    estimates = {}
    for row in prepared:
        reference = position_rates.get(row["position"])
        key = f"{row['team']}:{str(row['player'].get('name', '')).strip().casefold()}"
        if reference is None:
            estimates[key] = {
                "status": "UNAVAILABLE_INSUFFICIENT_POSITION_PEERS",
                "position": row["position"],
                "peer_count": sum(1 for item in prepared if item["position"] == row["position"]),
            }
            continue
        projected_snaps = projected_snaps_by_player.get(key, row["snaps_per_game"])
        if not _finite(projected_snaps) or not 0 <= float(projected_snaps) <= 100:
            estimates[key] = {"status": "UNAVAILABLE_INVALID_PROJECTED_SNAPS"}
            continue
        observed_snaps = row["snaps_per_game"] * row["games"]
        posterior_rate = (
            row["epa_per_snap"] * observed_snaps
            + reference["prior_rate"] * float(prior_snaps)
        ) / max(1e-9, observed_snaps + float(prior_snaps))
        above_replacement = (
            posterior_rate - reference["replacement_rate"]
        ) * float(projected_snaps)
        estimates[key] = {
            "status": "RESEARCH_ONLY_NOT_CALIBRATED",
            "position": row["position"],
            "games": row["games"],
            "peer_count": reference["peer_count"],
            "observed_epa_per_snap": round(row["epa_per_snap"], 5),
            "shrunk_epa_per_snap": round(posterior_rate, 5),
            "replacement_epa_per_snap": round(reference["replacement_rate"], 5),
            "replacement_quantile": 0.25,
            "shrinkage_prior_snaps": float(prior_snaps),
            "shrinkage_prior_epa_per_snap": round(reference["prior_rate"], 5),
            "projected_snaps": round(float(projected_snaps), 2),
            "offensive_epa_above_replacement": round(above_replacement, 3),
            "source": "nflverse weekly player EPA and snap-count feeds",
            "limitations": [
                "EPA attribution is context-dependent and is not causal player value.",
                "Defensive player value is not estimated.",
                "This estimate is not calibrated team points above replacement and is not consumed by team scoring.",
            ],
        }
    return {
        "status": "RESEARCH_ONLY_NOT_CALIBRATED",
        "position_replacement_rates": position_rates,
        "players": estimates,
        "bet_eligible": False,
    }
