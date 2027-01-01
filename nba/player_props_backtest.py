"""Out-of-sample evaluation for archived NBA player-prop projections.

Probabilities are percentages (0-100). Market benchmarks use only complete,
two-sided, timestamped quotes captured before the forecast and no more than
six hours earlier. Benchmarks are diagnostics, never automatic bet approval.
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


def _aware(value):
    stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("timestamp must include a timezone")
    return stamp.astimezone(timezone.utc)


def _implied_probability(odds):
    value = float(odds)
    if not math.isfinite(value) or value == 0:
        raise ValueError("American odds must be finite and non-zero")
    return -value / (-value + 100) if value < 0 else 100 / (value + 100)


def _market_probability(row, forecasted_at):
    """Return over-side no-vig probability only for a valid point-in-time quote."""
    over_odds, under_odds = row.get("over_odds"), row.get("under_odds")
    quote_at = (row.get("quote_at") or "").strip()
    if over_odds in (None, "") or under_odds in (None, "") or not quote_at:
        return None
    try:
        quoted = _aware(quote_at)
        forecast = _aware(forecasted_at)
        age_hours = (forecast - quoted).total_seconds() / 3600
        if age_hours < 0 or age_hours > 6:
            return None
        over = _implied_probability(over_odds)
        under = _implied_probability(under_odds)
        total = over + under
        if not math.isfinite(total) or total <= 0:
            return None
        return over / total
    except (TypeError, ValueError, OverflowError):
        return None


def _score_metrics(probabilities, outcomes):
    clipped = [min(.999999, max(.000001, p)) for p in probabilities]
    return {
        "bets": len(clipped),
        "brier": mean([(p - y) ** 2 for p, y in zip(clipped, outcomes)]),
        "log_loss": mean([-(y * math.log(p) + (1-y) * math.log(1-p))
                          for p, y in zip(clipped, outcomes)]),
    }


def _market_comparison(items):
    comparable = [x for x in items if x.get("market_probability") is not None]
    if not comparable:
        return {"bets": 0, "model_brier": None, "market_brier": None,
                "model_log_loss": None, "market_log_loss": None,
                "model_minus_market_brier": None,
                "model_minus_market_log_loss": None,
                "note": "No valid point-in-time two-sided player-prop quotes."}
    outcomes = [x["over"] for x in comparable]
    model = _score_metrics([x["probability"] for x in comparable], outcomes)
    market = _score_metrics([x["market_probability"] for x in comparable], outcomes)
    return {
        "bets": len(comparable),
        "model_brier": model["brier"], "market_brier": market["brier"],
        "model_log_loss": model["log_loss"], "market_log_loss": market["log_loss"],
        "model_minus_market_brier": model["brier"] - market["brier"],
        "model_minus_market_log_loss": model["log_loss"] - market["log_loss"],
        "note": "Negative model-minus-market values favor the model; this is diagnostic, not betting approval.",
    }


def evaluate(path):
    groups = defaultdict(list)
    forecast_ids = set()
    postgame_excluded = pending_excluded = ineligible_excluded = 0
    invalid_market_quotes = 0
    raw_rows = 0
    push_rows_excluded = 0
    with open(path, newline="", encoding="utf-8") as handle:
        rows = csv.DictReader(handle)
        has_eligibility_field = "bet_eligible" in (rows.fieldnames or [])
        required = {"player", "stat", "projection", "actual", "line", "over_probability"}
        if not required.issubset(set(rows.fieldnames or [])):
            raise ValueError("CSV must include: " + ", ".join(sorted(required)))
        for row_number, row in enumerate(rows, 2):
            raw_rows += 1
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
                    forecast_time = _aware(forecasted_at)
                    start_time = _aware(game_start_time)
                except ValueError as exc:
                    raise ValueError(f"Invalid forecast timing on CSV row {row_number}: {exc}") from exc
                if forecast_time >= start_time:
                    postgame_excluded += 1
                    continue
                game_start_time = start_time.isoformat()
            if not str(row.get("actual", "")).strip():
                pending_excluded += 1
                continue
            if has_eligibility_field and str(row.get("bet_eligible", "")).strip().casefold() not in {"true", "1", "yes"}:
                ineligible_excluded += 1
                continue
            try:
                stat = row["stat"].strip().lower()
                projection = float(row["projection"])
                actual = float(row["actual"])
                line = float(row["line"])
                probability = float(row["over_probability"])
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Invalid values on CSV row {row_number}: {exc}") from exc
            if stat not in {"points", "rebounds", "assists", "threes", "steals", "blocks", "turnovers", "blocks_steals", "pra", "points_rebounds", "points_assists", "rebounds_assists"}:
                raise ValueError(f"Unsupported stat on CSV row {row_number}: {stat}")
            if not all(math.isfinite(v) for v in (projection, actual, line, probability)) or not 0 <= probability <= 100:
                raise ValueError(f"Invalid projection, actual, line, or probability on CSV row {row_number}")
            if actual == line:
                push_rows_excluded += 1
                continue
            item = {"player": row["player"], "projection": projection, "actual": actual,
                    "line": line, "probability": probability / 100,
                    "over": 1 if actual > line else 0,
                    "game_start_time": game_start_time if forecasted_at and game_start_time else "",
                    "event_id": (row.get("event_id") or "").strip()}
            market_probability = _market_probability(row, forecasted_at) if forecasted_at else None
            item["market_probability"] = market_probability
            if market_probability is None and any(str(row.get(k) or "").strip()
                                                  for k in ("over_odds", "under_odds", "quote_at")):
                invalid_market_quotes += 1
            groups[stat].append(item)
    evaluated_rows = sum(map(len, groups.values()))
    report = {"raw_rows": raw_rows, "total_rows": evaluated_rows, "evaluated_rows": evaluated_rows,
              "push_rows_excluded": push_rows_excluded, "postgame_rows_excluded": postgame_excluded,
              "pending_rows_excluded": pending_excluded, "ineligible_rows_excluded": ineligible_excluded,
              "invalid_or_unusable_market_quotes": invalid_market_quotes,
              "by_stat": {}, "calibration_ready": False,
              "status": "ready_for_review" if groups else "no_settled_nonpush_rows",
              "calibration_note": "Sample counts alone do not authorize betting; require chronological holdout, market comparison, independent review and documented approval."}
    if not groups:
        return report
    for stat, items in sorted(groups.items()):
        probs = [min(.999999, max(.000001, x["probability"])) for x in items]
        outcomes = [x["over"] for x in items]
        timed = all(x["game_start_time"] for x in items)
        event_keys = sorted({(x["game_start_time"], x["event_id"] or x["game_start_time"])
                             for x in items}) if timed else []
        development, holdout = [], []
        if len(event_keys) >= 2:
            split_at = min(len(event_keys) - 1, max(1, int(len(event_keys) * 0.70)))
            development_keys = set(event_keys[:split_at])
            for item in items:
                key = (item["game_start_time"], item["event_id"] or item["game_start_time"])
                (development if key in development_keys else holdout).append(item)
        holdout_probs = [min(.999999, max(.000001, x["probability"])) for x in holdout]
        holdout_outcomes = [x["over"] for x in holdout]
        chronological_holdout = {
            "available": bool(holdout),
            "method": "chronological event-level 70/30 split; newest events held out",
            "development_events": len({(x["game_start_time"], x["event_id"] or x["game_start_time"]) for x in development}),
            "holdout_events": len({(x["game_start_time"], x["event_id"] or x["game_start_time"]) for x in holdout}),
            "bets": len(holdout), "minimum_sample_for_review": 200,
            "sample_sufficient_for_review": len(holdout) >= 200,
            "projection_mae": mean([abs(x["projection"] - x["actual"]) for x in holdout]) if holdout else None,
            "over_brier": mean([(p-y)**2 for p, y in zip(holdout_probs, holdout_outcomes)]) if holdout else None,
            "over_log_loss": mean([-(y*math.log(p)+(1-y)*math.log(1-p))
                                   for p, y in zip(holdout_probs, holdout_outcomes)]) if holdout else None,
            "over_hit_rate_pct": mean(holdout_outcomes) * 100 if holdout else None,
            "mean_predicted_over_pct": mean(holdout_probs) * 100 if holdout else None,
            "versus_no_vig_market": _market_comparison(holdout),
        }
        report["by_stat"][stat] = {
            "bets": len(items), "minimum_sample_for_review": 200,
            "sample_sufficient_for_review": len(items) >= 200,
            "projection_mae": mean([abs(x["projection"] - x["actual"]) for x in items]),
            "over_brier": mean([(p-y)**2 for p, y in zip(probs, outcomes)]),
            "over_log_loss": mean([-(y*math.log(p)+(1-y)*math.log(1-p)) for p, y in zip(probs, outcomes)]),
            "over_hit_rate_pct": mean(outcomes) * 100,
            "mean_predicted_over_pct": mean(probs) * 100,
            "versus_no_vig_market": _market_comparison(items),
            "chronological_holdout": chronological_holdout,
            "calibration": [
                {"bucket": f"{low}-{low+10}%", "count": sum(low/100 <= p < (low+10)/100 for p in probs),
                 "predicted_pct": mean([p for p in probs if low/100 <= p < (low+10)/100]) * 100,
                 "observed_pct": mean([y for p, y in zip(probs, outcomes) if low/100 <= p < (low+10)/100]) * 100}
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
