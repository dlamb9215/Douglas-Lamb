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
    groups = defaultdict(list)
    forecast_ids = set()
    postgame_excluded = 0
    pending_excluded = 0
    ineligible_excluded = 0
    with open(path, newline="", encoding="utf-8") as handle:
        rows = csv.DictReader(handle)
        has_eligibility_field = "bet_eligible" in (rows.fieldnames or [])
        required = {"player", "stat", "projection", "actual", "line", "over_probability"}
        if not required.issubset(set(rows.fieldnames or [])):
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
                # Canonical UTC timestamps keep equivalent instants grouped and
                # correctly ordered even when source rows use different offsets.
                game_start_time = start_time.astimezone(timezone.utc).isoformat()
            if not str(row.get("actual", "")).strip():
                pending_excluded += 1
                continue
            # The current ledger records research-only/provisional forecasts too.
            # Never mix those into betting calibration. Legacy CSVs without this
            # field retain their prior behavior; a present blank/false flag fails closed.
            if has_eligibility_field and str(row.get("bet_eligible", "")).strip().casefold() not in {"true", "1", "yes"}:
                ineligible_excluded += 1
                continue
            try:
                stat = row["stat"].strip().lower()
                projection = float(row["projection"])
                actual = float(row["actual"])
                line = float(row["line"])
                over_probability = float(row["over_probability"])
                under_raw = str(row.get("under_probability", "")).strip()
                under_probability = float(under_raw) if under_raw else 100.0 - over_probability
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid values on CSV row {row_number}: {exc}") from exc
            if stat not in {"points", "rebounds", "assists", "threes", "steals", "blocks", "turnovers", "blocks_steals", "pra", "points_rebounds", "points_assists", "rebounds_assists"}:
                raise ValueError(f"Unsupported stat on CSV row {row_number}: {stat}")
            if not 0 <= over_probability <= 100 or not 0 <= under_probability <= 100:
                raise ValueError(f"Over/under probability outside 0-100 on CSV row {row_number}")
            if over_probability + under_probability > 100.000001:
                raise ValueError(
                    f"Over and under probabilities exceed 100% before push mass on CSV row {row_number}"
                )
            if actual == line:
                continue  # pushes are excluded from binary over/under calibration
            nonpush_probability = over_probability + under_probability
            if nonpush_probability <= 0:
                raise ValueError(f"Over and under probabilities cannot both be zero on CSV row {row_number}")
            # Condition on a non-push outcome: raw simulation probabilities may
            # leave residual mass for an exact-line push on integer markets.
            over_probability /= nonpush_probability
            under_probability /= nonpush_probability
            item = {"player": row["player"], "projection": projection, "actual": actual,
                    "line": line, "probability": over_probability,
                    "under_probability": under_probability,
                    "over": 1 if actual > line else 0,
                    "game_start_time": game_start_time if forecasted_at and game_start_time else "",
                    "event_id": (row.get("event_id") or "").strip()}
            groups[stat].append(item)
    report = {"total_rows": sum(map(len, groups.values())), "postgame_rows_excluded": postgame_excluded,
              "pending_rows_excluded": pending_excluded, "ineligible_rows_excluded": ineligible_excluded,
              "by_stat": {}, "calibration_ready": False,
              "status": "ready_for_review" if groups else "no_settled_nonpush_rows",
              "calibration_note": "Sample counts alone do not authorize betting; require chronological holdout, market comparison, independent review and documented approval."}
    if not groups:
        return report
    for stat, items in sorted(groups.items()):
        probs = [min(.999999, max(.000001, x["probability"])) for x in items]
        outcomes = [x["over"] for x in items]
        # Event-level chronological holdout: all players from one game stay
        # together. Without event timestamps, no out-of-sample claim is made.
        timed = all(x["game_start_time"] for x in items)
        event_keys = sorted({
            (x["game_start_time"], x["event_id"] or x["game_start_time"])
            for x in items
        }) if timed else []
        development, holdout = [], []
        if len(event_keys) >= 2:
            split_at = min(len(event_keys) - 1, max(1, int(len(event_keys) * 0.70)))
            development_keys = set(event_keys[:split_at])
            for item in items:
                key = (item["game_start_time"], item["event_id"] or item["game_start_time"])
                (development if key in development_keys else holdout).append(item)
        holdout_probs = [min(.999999, max(.000001, x["probability"])) for x in holdout]
        holdout_outcomes = [x["over"] for x in holdout]
        holdout_under_probs = [min(.999999, max(.000001, x["under_probability"])) for x in holdout]
        holdout_under_outcomes = [1 - x for x in holdout_outcomes]
        chronological_holdout = {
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
            "under_brier": mean([(p-y)**2 for p, y in zip(holdout_under_probs, holdout_under_outcomes)]) if holdout else None,
            "under_log_loss": mean([-(y*math.log(p)+(1-y)*math.log(1-p))
                                    for p, y in zip(holdout_under_probs, holdout_under_outcomes)]) if holdout else None,
            "under_hit_rate_pct": mean(holdout_under_outcomes) * 100 if holdout else None,
            "mean_predicted_under_pct": mean(holdout_under_probs) * 100 if holdout else None,
        }
        under_probs = [min(.999999, max(.000001, x["under_probability"])) for x in items]
        under_outcomes = [1 - x for x in outcomes]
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
            "under_brier": mean([(p-y)**2 for p, y in zip(under_probs, under_outcomes)]),
            "under_log_loss": mean([-(y*math.log(p)+(1-y)*math.log(1-p))
                                    for p, y in zip(under_probs, under_outcomes)]),
            "under_hit_rate_pct": mean(under_outcomes) * 100,
            "mean_predicted_under_pct": mean(under_probs) * 100,
            "chronological_holdout": chronological_holdout,
            "calibration": [
                {"bucket": f"{low}-{low+10}%", "count": sum(low/100 <= p < (low+10)/100 for p in probs),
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
