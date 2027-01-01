"""Audit observed feature coverage in the historical NBA edge context.

This report is deliberately separate from provider team-stat readiness: derived
historical values are not copied into provider fields or treated as verified
betting edges. Missing or thin samples remain visible.
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

FEATURES = {
    "recent_pace": ("last_20", "pace_est", 10),
    "recent_off_rating": ("last_20", "off_rating", 10),
    "recent_def_rating": ("last_20", "def_rating", 10),
    "home_off_rating": ("home", "off_rating", 5),
    "home_def_rating": ("home", "def_rating", 5),
    "road_off_rating": ("away", "off_rating", 5),
    "road_def_rating": ("away", "def_rating", 5),
    "three_pa_rate": ("all", "three_pa_rate", 10),
    "fg3_pct": ("all", "fg3_pct", 10),
    "opp_three_pa_rate": ("all", "opp_three_pa_rate", 10),
    "opp_fg3_pct": ("all", "opp_fg3_pct", 10),
    "score_sd": ("all", "score_sd", 5),
}


def audit_payload(payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("historical edge root must be a JSON object")
    teams = payload.get("teams")
    if not isinstance(teams, dict):
        raise ValueError("historical edge teams must be an object")

    coverage = {}
    for feature, (scope, metric, minimum_games) in FEATURES.items():
        covered = 0
        thin = 0
        for team in teams.values():
            section = team.get(scope) if isinstance(team, dict) else None
            if not isinstance(section, dict):
                continue
            raw_value = section.get(metric)
            raw_games = section.get("games", 0)
            # JSON booleans are Python ints; they are flags, never observed stats
            # or sample counts. Exclude them rather than counting True as 1.
            if isinstance(raw_value, bool) or isinstance(raw_games, bool):
                continue
            try:
                value = float(raw_value)
                games_value = float(raw_games)
            except (TypeError, ValueError, OverflowError):
                continue
            # Sample counts must be finite, non-negative whole numbers. Using
            # int() directly would silently truncate malformed values such as
            # 10.9 and could incorrectly satisfy a minimum-sample gate.
            if (
                not math.isfinite(value)
                or not math.isfinite(games_value)
                or games_value < 0
                or not games_value.is_integer()
            ):
                continue
            games = int(games_value)
            if games < minimum_games:
                thin += 1
                continue
            covered += 1
        total = len(teams)
        coverage[feature] = {
            "covered_teams": covered,
            "team_count": total,
            "coverage_pct": round(100 * covered / total, 1) if total else 0.0,
            "minimum_games": minimum_games,
            "thin_sample_teams": thin,
            "status": "complete" if total and covered == total else (
                "partial" if covered else "unavailable"
            ),
        }

    available = sum(item["covered_teams"] > 0 for item in coverage.values())
    complete = sum(item["status"] == "complete" for item in coverage.values())
    return {
        "status": payload.get("status", "unknown"),
        "as_of": payload.get("as_of"),
        "source": payload.get("source"),
        "team_count": len(teams),
        "feature_count": len(FEATURES),
        "features_with_observations": available,
        "fully_covered_features": complete,
        "coverage": coverage,
        "limitations": [
            "Coverage counts only finite observed values meeting the minimum game sample.",
            "This descriptive audit does not alter simulator inputs or probabilities.",
            "Historical game logs do not establish sportsbook-line performance or profitability.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", default="nba/historical_edges.json")
    args = parser.parse_args()
    payload = json.loads(Path(args.data).read_text(encoding="utf-8"))
    print(json.dumps(audit_payload(payload), indent=2))


if __name__ == "__main__":
    main()
