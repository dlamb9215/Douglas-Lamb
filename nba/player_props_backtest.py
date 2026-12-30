"""Out-of-sample evaluation for archived NBA player-prop projections.

CSV columns: player, stat, projection, actual, line, over_probability, with optional forecasted_at, game_start_time and event_id for chronological holdout. Probabilities are percentages (0-100).
"""
import argparse
import csv
import json
import math
from datetime import datetime, timezone
from collections import defaultdict
from pathlib import Path


def mean(values):
    return sum(values) / len(values) if values else None


def evaluate(path):
    """Evaluate projection accuracy separately from sportsbook-line calibration.

    Every settled pregame forecast contributes to projection error, including
    research-only/no-line forecasts. Only eligible forecasts with a real line
    and probability contribute to market calibration.
    """
    projection_groups = defaultdict(list)
    market_groups = defaultdict(list)
    forecast_ids = set()
    postgame_excluded = 0
    pending_excluded = 0
    ineligible_excluded = 0
    missing_market_excluded = 0
    push_excluded = 0
    with open(path, newline="", encoding="utf-8") as handle:
        rows = csv.DictReader(handle)
        fieldnames = set(rows.fieldnames or [])
        has_eligibility_field = "bet_eligible" in fieldnames
        required = {"player", "stat", "projection", "actual"}
        if not required.issubset(fieldnames):
            raise ValueError("CSV must include: " + ", ".join(sorted(required)))
        for row_number, row in enumerate(rows, 2):
            forecast_id = (row.get("forecast_id") or "").strip()
            if forecast_id:
                if forecast_id in forecast_ids:
                    raise ValueError(f"Duplicate forecast_id on CSV row {row_number}: {forecast_id}")
                forecast_ids.add(forecast_id)
            forecasted_at = (row.get("forecasted_at") or "").strip()
            game_start_time = (row.get("game_start_time") or "").strip()
            if bool(forecasted_at) != bool(game_start_time):
                raise ValueError(f"CSV row {row_number}: forecasted_at and game_start_time must be supplied together.")
            if forecasted_at and game_start_time:
                try:
                    forecast_time = datetime.fromisoformat(forecasted_at.replace("Z", "+00:00"))
                    start_time = datetime.fromisoformat(game_start_time.replace("Z", "+00:00"))
                except ValueError as exc:
                    raise ValueError(f"Invalid forecast timing on CSV row {row_number}: {exc}") from exc
                if forecast_time.tzinfo is None or start_time.tzinfo is None:
                    raise ValueError(f"CSV row {row_number}: forecast timestamps must include timezones.")
                if forecast_time >= start_time:
                    postgame_excluded += 1
                    continue
                game_start_time = start_time.astimezone(timezone.utc).isoformat()
            if not str(row.get("actual", "")).strip():
                pending_excluded += 1
                continue
            try:
                stat = row["stat"].strip().lower()
                projection = float(row["projection"])
                actual = float(row["actual"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid projection/actual values on CSV row {row_number}: {exc}") from exc
            if stat not in {"points", "rebounds", "assists", "threes", "steals", "blocks",
                            "turnovers", "blocks_steals", "pra", "points_rebounds",
                            "points_assists", "rebounds_assists"}:
                raise ValueError(f"Unsupported stat on CSV row {row_number}: {stat}")
            projection_item = {
                "player": row["player"], "projection": projection, "actual": actual,
                "game_start_time": game_start_time if forecasted_at and game_start_time else "",
                "event_id": (row.get("event_id") or "").strip(),
            }
            projection_groups[stat].append(projection_item)

            # Research-only forecasts are valuable for projection MAE, but
            # must never be mixed into sportsbook probability calibration.
            if has_eligibility_field and str(row.get("bet_eligible", "")).strip().casefold() not in {"true", "1", "yes"}:
                ineligible_excluded += 1
                continue
            line_text = str(row.get("line", "") or "").strip()
            probability_text = str(row.get("over_probability", "") or "").strip()
            if not line_text or not probability_text:
                missing_market_excluded += 1
                continue
            try:
                line = float(line_text)
                probability = float(probability_text)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid market values on CSV row {row_number}: {exc}") from exc
            if not 0 <= probability <= 100:
                raise ValueError(f"Probability outside 0-100 on CSV row {row_number}")
            if actual == line:
                push_excluded += 1
                continue
            market_groups[stat].append({
                **projection_item, "line": line, "probability": probability / 100,
                "over": 1 if actual > line else 0,
            })

    def chronological_holdout(items):
        timed = all(item["game_start_time"] for item in items)
        event_keys = sorted({
            (item["game_start_time"], item["event_id"] or item["game_start_time"])
            for item in items
        }) if timed else []
        development, holdout = [], []
        if len(event_keys) >= 2:
            split_at = min(len(event_keys) - 1, max(1, int(len(event_keys) * 0.70)))
            development_keys = set(event_keys[:split_at])
            for item in items:
                key = (item["game_start_time"], item["event_id"] or item["game_start_time"])
                (development if key in development_keys else holdout).append(item)
        return development, holdout

    report = {
        "total_rows": sum(map(len, market_groups.values())),
        "projection_rows": sum(map(len, projection_groups.values())),
        "postgame_rows_excluded": postgame_excluded,
        "pending_rows_excluded": pending_excluded,
        "ineligible_rows_excluded": ineligible_excluded,
        "missing_market_rows_excluded": missing_market_excluded,
        "push_rows_excluded": push_excluded,
        "projection_by_stat": {},
        "by_stat": {},
        "calibration_ready": False,
        "status": ("ready_for_review" if market_groups else
                   "projection_only_no_market_lines" if projection_groups else
                   "no_settled_nonpush_rows"),
        "calibration_note": "Projection MAE includes all settled pregame forecasts. Betting calibration includes only eligible forecasts with a real sportsbook line and probability. Sample counts alone do not authorize betting; require chronological holdout, market comparison, independent review and documented approval.",
    }

    for stat, items in sorted(projection_groups.items()):
        development, holdout = chronological_holdout(items)
        projection_holdout = {
            "available": bool(holdout),
            "method": "chronological event-level 70/30 split; newest events held out",
            "development_events": len({(x["game_start_time"], x["event_id"] or x["game_start_time"]) for x in development}),
            "holdout_events": len({(x["game_start_time"], x["event_id"] or x["game_start_time"]) for x in holdout}),
            "forecasts": len(holdout),
            "projection_mae": mean([abs(x["projection"] - x["actual"]) for x in holdout]) if holdout else None,
            "projection_rmse": math.sqrt(mean([(x["projection"] - x["actual"]) ** 2 for x in holdout])) if holdout else None,
        }
        errors = [x["projection"] - x["actual"] for x in items]
        report["projection_by_stat"][stat] = {
            "forecasts": len(items),
            "projection_mae": mean([abs(value) for value in errors]),
            "projection_rmse": math.sqrt(mean([value * value for value in errors])),
            "projection_bias": mean(errors),
            "chronological_holdout": projection_holdout,
        }

    for stat, items in sorted(market_groups.items()):
        probs = [min(.999999, max(.000001, x["probability"])) for x in items]
        outcomes = [x["over"] for x in items]
        development, holdout = chronological_holdout(items)
        holdout_probs = [min(.999999, max(.000001, x["probability"])) for x in holdout]
        holdout_outcomes = [x["over"] for x in holdout]
        chronological = {
            "available": bool(holdout),
            "method": "chronological event-level 70/30 split; newest events held out",
            "development_events": len({(x["game_start_time"], x["event_id"] or x["game_start_time"]) for x in development}),
            "holdout_events": len({(x["game_start_time"], x["event_id"] or x["game_start_time"]) for x in holdout}),
            "bets": len(holdout),
            "minimum_sample_for_review": 200,
            "sample_sufficient_for_review": len(holdout) >= 200,
            "projection_mae": mean([abs(x["projection"] - x["actual"]) for x in holdout]) if holdout else None,
            "over_brier": mean([(p-y)**2 for p, y in zip(holdout_probs, holdout_outcomes)]) if holdout else None,
            "over_log_loss": mean([-(y*math.log(p)+(1-y)*math.log(1-p))
                                   for p, y in zip(holdout_probs, holdout_outcomes)]) if holdout else None,
            "over_hit_rate_pct": mean(holdout_outcomes) * 100 if holdout else None,
            "mean_predicted_over_pct": mean(holdout_probs) * 100 if holdout else None,
        }
        report["by_stat"][stat] = {
            "bets": len(items),
            "minimum_sample_for_review": 200,
            "sample_sufficient_for_review": len(items) >= 200,
            "projection_mae": mean([abs(x["projection"] - x["actual"]) for x in items]),
            "over_brier": mean([(p-y)**2 for p, y in zip(probs, outcomes)]),
            "over_log_loss": mean([-(y*math.log(p)+(1-y)*math.log(1-p))
                                   for p, y in zip(probs, outcomes)]),
            "over_hit_rate_pct": mean(outcomes) * 100,
            "mean_predicted_over_pct": mean(probs) * 100,
            "chronological_holdout": chronological,
            "calibration": [
                {"bucket": f"{low}-{low+10}%",
                 "count": sum(low/100 <= p < (low+10)/100 for p in probs),
                 "predicted_pct": mean([p for p in probs if low/100 <= p < (low+10)/100]) * 100,
                 "observed_pct": mean([y for p, y in zip(probs, outcomes)
                                       if low/100 <= p < (low+10)/100]) * 100}
                for low in range(0, 100, 10)
                if any(low/100 <= p < (low+10)/100 for p in probs)
            ],
        }
    return report


def main():
    parser = argparse.ArgumentParser(description="Backtest NBA player props")
    parser.add_argument("--csv", required=True)
    parser.add_argument("--output", default="nba-player-prop-backtest.json")
    args = parser.parse_args()
    result = evaluate(args.csv)
    Path(args.output).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
