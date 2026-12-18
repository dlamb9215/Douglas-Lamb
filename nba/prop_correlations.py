"""Empirical same-team player-prop correlation context.

Correlations are descriptive historical estimates, not causal claims or
parlay recommendations. Pairs below the minimum shared-game sample are
reported as unavailable rather than guessed.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

STAT_ALIASES = {
    "PTS": "points", "REB": "rebounds", "AST": "assists",
    "3PM": "three_pm", "3PA": "three_pa", "FTA": "fta",
    "FGA": "fga", "TOV": "turnovers",
}
DEFAULT_STATS = ("points", "rebounds", "assists", "three_pm", "three_pa",
                 "fta", "fga", "turnovers")


def _key(value: Any) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", str(value or "").casefold()))


def _pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 2:
        return None
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    dx, dy = [x - mx for x in xs], [y - my for y in ys]
    sx = math.sqrt(sum(x*x for x in dx))
    sy = math.sqrt(sum(y*y for y in dy))
    if sx == 0 or sy == 0:
        return None
    return sum(x*y for x, y in zip(dx, dy)) / (sx * sy)


def load_history(path: str | Path) -> dict[tuple[str, str], dict[str, dict[str, float]]]:
    history: dict[tuple[str, str], dict[str, dict[str, float]]] = defaultdict(dict)
    with Path(path).open(newline="", encoding="utf-8-sig") as handle:
        reader = csv.DictReader(handle)
        required = {"game_date", "player", "team"}
        if not required.issubset(set(reader.fieldnames or [])):
            raise ValueError("historical player CSV requires game_date, player, and team")
        for row in reader:
            team, player, day = str(row.get("team") or "").upper(), _key(row.get("player")), str(row.get("game_date") or "")[:10]
            if not team or not player or not day:
                continue
            values = {}
            for stat in DEFAULT_STATS:
                try:
                    value = float(row[stat])
                except (KeyError, TypeError, ValueError):
                    continue
                if math.isfinite(value):
                    values[stat] = value
            if values:
                identity = (team, player)
                if day in history[identity]:
                    raise ValueError(f"duplicate player-game history row: {team}/{player}/{day}")
                history[identity][day] = values
    return history


def build_correlations(payload: dict[str, Any], history_path: str | Path,
                       min_shared_games: int = 8, limit_per_candidate: int = 5) -> dict[str, Any]:
    if min_shared_games < 3:
        raise ValueError("min_shared_games must be at least 3")
    history = load_history(history_path)
    candidates = []
    for team, players in (payload.get("teams") or {}).items():
        for player in players or []:
            name = str(player.get("player") or "").strip()
            if name:
                candidates.append({"team": str(team).upper(), "player": name, "player_key": _key(name),
                                   "projections": player.get("projections") or {}})
    output = []
    for candidate in candidates:
        partner_rows = []
        own = history.get((candidate["team"], candidate["player_key"]), {})
        if not own:
            output.append({**{k: candidate[k] for k in ("team", "player")},
                           "status": "no_historical_player_match", "partners": []})
            continue
        for partner in candidates:
            if partner["team"] != candidate["team"] or partner["player_key"] == candidate["player_key"]:
                continue
            other = history.get((partner["team"], partner["player_key"]), {})
            shared_dates = sorted(set(own) & set(other))
            for own_stat in candidate["projections"]:
                own_stat = str(own_stat).casefold()
                if own_stat not in DEFAULT_STATS:
                    continue
                for other_stat in partner["projections"]:
                    other_stat = str(other_stat).casefold()
                    if other_stat not in DEFAULT_STATS:
                        continue
                    pairs = [(own[d][own_stat], other[d][other_stat]) for d in shared_dates
                             if own_stat in own[d] and other_stat in other[d]]
                    if len(pairs) < min_shared_games:
                        continue
                    coefficient = _pearson([p[0] for p in pairs], [p[1] for p in pairs])
                    if coefficient is None:
                        continue
                    partner_rows.append({
                        "partner": partner["player"], "partner_team": partner["team"],
                        "stat": own_stat, "partner_stat": other_stat,
                        "pearson_r": round(coefficient, 4), "shared_games": len(pairs),
                        "interpretation": ("positive historical co-movement" if coefficient >= .25
                                           else "negative historical co-movement" if coefficient <= -.25
                                           else "weak historical linear relationship"),
                    })
        partner_rows.sort(key=lambda x: (abs(x["pearson_r"]), x["shared_games"]), reverse=True)
        output.append({**{k: candidate[k] for k in ("team", "player")},
                       "status": "available" if partner_rows else "insufficient_shared_games_or_variation",
                       "partners": partner_rows[:max(0, int(limit_per_candidate))]})
    return {
        "status": "research_only",
        "method": "Pearson correlations from same-team players' shared historical game dates",
        "minimum_shared_games": min_shared_games,
        "candidates_with_history": sum(x["status"] == "available" for x in output),
        "candidates": output,
        "warning": "Descriptive historical correlation only; not a causal relationship, calibrated joint probability, or parlay recommendation. Same-game covariance is not guaranteed to persist.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Attach empirical same-team player-prop correlation context")
    parser.add_argument("--projections", required=True)
    parser.add_argument("--history", default="nba/data/historical_player_games.csv")
    parser.add_argument("--min-shared-games", type=int, default=8)
    parser.add_argument("--limit", type=int, default=5)
    args = parser.parse_args()
    path = Path(args.projections)
    payload = json.loads(path.read_text(encoding="utf-8"))
    result = build_correlations(payload, args.history, args.min_shared_games, args.limit)
    payload["prop_correlations"] = result
    path.write_text(json.dumps(payload, indent=2) + "\\n", encoding="utf-8")
    print(json.dumps({"status": result["status"], "candidates": len(result["candidates"]),
                      "candidates_with_history": result["candidates_with_history"],
                      "warning": result["warning"]}, indent=2))


if __name__ == "__main__":
    main()
