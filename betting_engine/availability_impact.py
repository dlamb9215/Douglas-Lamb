"""Evidence-gated cross-sport player availability adjustments.

This module applies player-value estimates that have already been calibrated
against historical replacement-level performance. It deliberately does not
invent point values from injury labels, raw averages, or depth-chart order.

For each player, the upstream player-value model supplies offensive and
defensive points above replacement for the player's projected full-game role.
A missing player removes that value from their team; a missing defender also
increases the opponent's expected scoring. Questionable/doubtful players
require an explicit, source-derived absence probability.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any


_STATUSES = {"AVAILABLE", "PROBABLE", "QUESTIONABLE", "DOUBTFUL", "OUT", "INACTIVE"}
_CERTAIN_AVAILABLE = {"AVAILABLE", "PROBABLE"}
_CERTAIN_ABSENT = {"OUT", "INACTIVE"}


def _finite_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number")
    return float(value)


def _timestamp(value: Any) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("as_of must be an ISO-8601 timestamp")
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("as_of must be an ISO-8601 timestamp") from exc
    if stamp.tzinfo is None:
        raise ValueError("as_of must include a timezone")
    return stamp.astimezone(timezone.utc)


def validate_availability_payload(
    payload: dict[str, Any],
    home_team: str,
    away_team: str,
    *,
    now: datetime | None = None,
    max_age_hours: float = 12.0,
) -> dict[str, Any]:
    """Validate player-value and availability inputs for one exact matchup.

    Required player fields:
      player, status, projected_workload_share,
      offense_points_above_replacement,
      defense_points_above_replacement.

    Impact values represent calibrated expected points above a replacement
    player for the player's full projected game workload. Workload share scales
    that value; absence_probability scales uncertain availability.
    """
    if not isinstance(payload, dict):
        raise ValueError("availability payload must be an object")
    sport = str(payload.get("sport", "")).upper()
    if sport not in {"NBA", "NFL"}:
        raise ValueError("sport must be NBA or NFL")
    source = str(payload.get("source", "")).strip()
    if not source:
        raise ValueError("availability source is required")
    stamp = _timestamp(payload.get("as_of"))
    current = now or datetime.now(timezone.utc)
    if current.tzinfo is None:
        raise ValueError("now must include a timezone")
    age = (current.astimezone(timezone.utc) - stamp).total_seconds() / 3600
    if age < -0.083333 or age > max_age_hours:
        raise ValueError("availability/player-impact data is future-dated or stale")
    teams = payload.get("teams")
    if not isinstance(teams, dict) or home_team not in teams or away_team not in teams:
        raise ValueError("availability payload must contain both exact matchup teams")

    normalized: dict[str, list[dict[str, Any]]] = {}
    for team in (home_team, away_team):
        rows = teams[team]
        if not isinstance(rows, list):
            raise ValueError(f"{team} player availability must be a list")
        seen: set[str] = set()
        normalized[team] = []
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError(f"{team} player entry must be an object")
            name = str(row.get("player", "")).strip()
            if not name:
                raise ValueError(f"{team} player name is required")
            key = name.casefold()
            if key in seen:
                raise ValueError(f"{team} has duplicate player entry: {name}")
            seen.add(key)
            status = str(row.get("status", "")).strip().upper()
            if status not in _STATUSES:
                raise ValueError(f"{team} {name} has unsupported availability status: {status or 'missing'}")
            workload = _finite_number(row.get("projected_workload_share"), f"{team} {name} projected_workload_share")
            offensive_workload = _finite_number(
                row.get("projected_offensive_workload_share", workload),
                f"{team} {name} projected_offensive_workload_share",
            )
            defensive_workload = _finite_number(
                row.get("projected_defensive_workload_share", workload),
                f"{team} {name} projected_defensive_workload_share",
            )
            offense = _finite_number(row.get("offense_points_above_replacement"), f"{team} {name} offense_points_above_replacement")
            defense = _finite_number(row.get("defense_points_above_replacement"), f"{team} {name} defense_points_above_replacement")
            if not 0 <= workload <= 1:
                raise ValueError(f"{team} {name} projected_workload_share must be between 0 and 1")
            if not 0 <= offensive_workload <= 1:
                raise ValueError(f"{team} {name} projected_offensive_workload_share must be between 0 and 1")
            if not 0 <= defensive_workload <= 1:
                raise ValueError(f"{team} {name} projected_defensive_workload_share must be between 0 and 1")
            if not 0 <= offense <= 20 or not 0 <= defense <= 20:
                raise ValueError(f"{team} {name} impact values must be between 0 and 20 points")
            if status in _CERTAIN_ABSENT:
                absence = 1.0
            elif status in _CERTAIN_AVAILABLE:
                absence = 0.0
            else:
                absence = _finite_number(row.get("absence_probability"), f"{team} {name} absence_probability")
                if not 0 <= absence <= 1:
                    raise ValueError(f"{team} {name} absence_probability must be between 0 and 1")
            normalized[team].append({
                "player": name,
                "status": status,
                "absence_probability": absence,
                "projected_workload_share": workload,
                "projected_offensive_workload_share": offensive_workload,
                "projected_defensive_workload_share": defensive_workload,
                "offense_points_above_replacement": offense,
                "defense_points_above_replacement": defense,
                "expected_offense_loss": round(offense * offensive_workload * absence, 4),
                "expected_defense_loss": round(defense * defensive_workload * absence, 4),
            })

    return {
        "sport": sport,
        "source": source,
        "as_of": stamp.isoformat(),
        "age_hours": round(age, 3),
        "home_team": home_team,
        "away_team": away_team,
        "teams": normalized,
        "validated": True,
    }


def calculate_game_adjustments(
    payload: dict[str, Any],
    home_team: str,
    away_team: str,
    *,
    now: datetime | None = None,
    max_age_hours: float = 12.0,
) -> dict[str, Any]:
    """Return injury deltas to home/away points and an auditable breakdown."""
    validated = validate_availability_payload(
        payload, home_team, away_team, now=now, max_age_hours=max_age_hours
    )
    home_rows = validated["teams"][home_team]
    away_rows = validated["teams"][away_team]
    home_offense_loss = sum(row["expected_offense_loss"] for row in home_rows)
    home_defense_loss = sum(row["expected_defense_loss"] for row in home_rows)
    away_offense_loss = sum(row["expected_offense_loss"] for row in away_rows)
    away_defense_loss = sum(row["expected_defense_loss"] for row in away_rows)

    # A team's absent offensive value lowers its own points. Missing defensive
    # value raises the opponent's expected points.
    return {
        **{key: validated[key] for key in ("sport", "source", "as_of", "age_hours", "home_team", "away_team")},
        "home_points_delta": round(-home_offense_loss + away_defense_loss, 4),
        "away_points_delta": round(-away_offense_loss + home_defense_loss, 4),
        "team_breakdown": {
            home_team: {
                "offensive_points_lost": round(home_offense_loss, 4),
                "defensive_points_prevented_lost": round(home_defense_loss, 4),
                "players": home_rows,
            },
            away_team: {
                "offensive_points_lost": round(away_offense_loss, 4),
                "defensive_points_prevented_lost": round(away_defense_loss, 4),
                "players": away_rows,
            },
        },
        "method": "calibrated points-above-replacement x projected workload share x absence probability",
        "validated": True,
    }
