"""Evaluate NBA forecasts against settled scores and closing markets.

Accepts the versioned prediction ledger and legacy CSV input. Pending rows and
forecasts recorded at/after scheduled tip are excluded. Calibration remains
closed until chronological out-of-sample review is completed.
"""
import argparse
import csv
import json
import math
from datetime import datetime
from pathlib import Path


def mean(values):
    return sum(values) / len(values) if values else None


def calibration(rows, key, outcome):
    bins = []
    for low in range(0, 100, 10):
        group = [r for r in rows if r.get(key) is not None and low <= r[key] < low + 10]
        if group:
            bins.append({
                "range": f"{low}-{low+10}%", "count": len(group),
                "mean_probability": mean([r[key] for r in group]),
                "observed_rate": mean([r[outcome] for r in group]) * 100,
            })
    return bins


def _float(row, key):
    value = row.get(key, "")
    if not str(value).strip():
        return None
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{key} must be finite")
    return parsed




def _american_implied_probability(odds):
    odds = float(odds)
    if not math.isfinite(odds) or odds == 0:
        raise ValueError("American odds must be finite and non-zero")
    return (-odds / (-odds + 100)) if odds < 0 else (100 / (odds + 100))


def _verified_no_vig_market_probability(source, forecasted_at, side_a, side_b, quote_field):
    """Return side-A no-vig probability only for a valid pre-forecast quote <=6h old."""
    quote_at = str(source.get(quote_field) or "").strip()
    if not quote_at or not forecasted_at:
        return None
    try:
        odds_a, odds_b = _float(source, side_a), _float(source, side_b)
        if odds_a is None or odds_b is None:
            return None
        quote_time = datetime.fromisoformat(quote_at.replace("Z", "+00:00"))
        forecast_time = datetime.fromisoformat(forecasted_at.replace("Z", "+00:00"))
        if quote_time.tzinfo is None or forecast_time.tzinfo is None:
            return None
        age_hours = (forecast_time - quote_time).total_seconds() / 3600
        if age_hours < 0 or age_hours > 6:
            return None
        implied_a = _american_implied_probability(odds_a)
        implied_b = _american_implied_probability(odds_b)
    except (TypeError, ValueError, OverflowError):
        return None
    total = implied_a + implied_b
    return implied_a / total if total > 0 else None


def _truthy(value):
    return str(value).strip().casefold() in {"true", "1", "yes"}


def _market_score_metrics(sample, model_key, market_key, outcome):
    eligible = [row for row in sample if row.get("bet_eligible") is True
                and row.get(model_key) is not None
                and row.get(market_key) is not None and row.get(outcome) is not None]
    if not eligible:
        return {"quotes": 0, "model_brier": None, "market_brier": None,
                "model_log_loss": None, "market_log_loss": None,
                "model_minus_market_brier": None, "model_minus_market_log_loss": None}
    actual = [row[outcome] for row in eligible]
    model = [min(.999999, max(.000001, row[model_key] / 100)) for row in eligible]
    market = [min(.999999, max(.000001, row[market_key])) for row in eligible]
    brier = lambda probs: mean([(p-y)**2 for p, y in zip(probs, actual)])
    logloss = lambda probs: mean([-(y*math.log(p)+(1-y)*math.log(1-p))
                                  for p, y in zip(probs, actual)])
    model_brier, market_brier = brier(model), brier(market)
    model_log_loss, market_log_loss = logloss(model), logloss(market)
    return {
        "quotes": len(eligible),
        "model_brier": model_brier, "market_brier": market_brier,
        "model_log_loss": model_log_loss, "market_log_loss": market_log_loss,
        "model_minus_market_brier": model_brier - market_brier,
        "model_minus_market_log_loss": model_log_loss - market_log_loss,
    }


def evaluate(path):
    with open(path, newline="", encoding="utf-8") as handle:
        raw = list(csv.DictReader(handle))
    if not raw:
        raise ValueError("No archived game rows found")

    for row in raw:
        if not row.get("spread") and row.get("spread_line"):
            row["spread"] = row["spread_line"]
        if not row.get("total") and row.get("total_line"):
            row["total"] = row["total_line"]

    settled = [row for row in raw if str(row.get("actual_home", "")).strip()
               and str(row.get("actual_away", "")).strip()]
    pending = len(raw) - len(settled)
    if not settled:
        return {
            "status": "no_settled_rows",
            "games": 0,
            "pending_rows_excluded": len(raw),
            "postgame_forecasts_excluded": 0,
            "calibration_ready": False,
            "calibration_note": "No settled pregame forecasts are available yet; no accuracy or profitability claim can be made.",
            "chronological_holdout": {"available": False, "holdout_games": 0, "sample_sufficient_for_review": False},
        }

    ids = [row.get("forecast_id") for row in settled if row.get("forecast_id")]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate forecast_id values found; refusing a contaminated backtest")

    rows = []
    postgame_excluded = 0
    for index, source in enumerate(settled, 2):
        try:
            ph, pa = float(source["projected_home"]), float(source["projected_away"])
            ah, aa = float(source["actual_home"]), float(source["actual_away"])
            if not all(math.isfinite(value) for value in (ph, pa, ah, aa)):
                raise ValueError("projected scores and actual scores must be finite")
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid required prediction/score values on CSV row {index}: {exc}") from exc

        forecasted_at = source.get("forecasted_at", "")
        game_start = source.get("game_start_time", "")
        if forecasted_at and game_start:
            try:
                forecast_time = datetime.fromisoformat(forecasted_at.replace("Z", "+00:00"))
                start_time = datetime.fromisoformat(game_start.replace("Z", "+00:00"))
                if forecast_time.tzinfo is None or start_time.tzinfo is None:
                    raise ValueError("forecast and game start timestamps must include timezones")
                if forecast_time >= start_time:
                    postgame_excluded += 1
                    continue
            except ValueError as exc:
                raise ValueError(f"Invalid forecast timing on CSV row {index}: {exc}") from exc

        item = {
            "projected_home": ph, "projected_away": pa, "actual_home": ah, "actual_away": aa,
            "predicted_total": ph + pa, "actual_total": ah + aa,
            "predicted_margin": ph - pa, "actual_margin": ah - aa,
            "forecasted_at": forecasted_at, "game_start_time": game_start,
            "event_id": (source.get("event_id") or "").strip(),
        }
        for key in ("home_win_probability", "spread", "total", "home_cover_probability",
                    "over_probability", "closing_spread", "closing_total"):
            try:
                item[key] = _float(source, key)
            except ValueError as exc:
                raise ValueError(f"Invalid {key} on CSV row {index}") from exc
        # Market-comparison samples are stricter than score-accuracy diagnostics:
        # require both refreshed data and explicitly confirmed availability.
        item["bet_eligible"] = (
            _truthy(source.get("availability_confirmed"))
            and _truthy(source.get("data_ready"))
        )
        item["market_home_win_probability"] = _verified_no_vig_market_probability(
            source, forecasted_at, "home_ml_odds", "away_ml_odds", "moneyline_quote_at")
        item["market_home_cover_probability"] = _verified_no_vig_market_probability(
            source, forecasted_at, "home_spread_odds", "away_spread_odds", "spread_quote_at")
        item["market_over_probability"] = _verified_no_vig_market_probability(
            source, forecasted_at, "over_odds", "under_odds", "total_quote_at")

        for key in ("home_win_probability", "home_cover_probability", "over_probability"):
            probability = item.get(key)
            if probability is not None and not 0 <= probability <= 100:
                raise ValueError(f"{key} outside 0-100 on CSV row {index}")

        item["home_win"] = (1 if ah > aa else 0) if ah != aa else None
        if item["spread"] is not None:
            value = item["actual_margin"] + item["spread"]
            item["home_cover"] = 1 if value > 0 else 0 if value < 0 else None
        if item["total"] is not None:
            value = item["actual_total"] - item["total"]
            item["over"] = 1 if value > 0 else 0 if value < 0 else None
        rows.append(item)

    if not rows:
        raise ValueError("No valid pregame settled forecasts remain after timestamp checks")

    # Split by event date, never by individual team/player row. This keeps
    # all records for one matchup on the same side of the chronological holdout.
    timed = all(row.get("game_start_time") for row in rows)
    event_keys = sorted({
        (row["game_start_time"], row["event_id"] or row["game_start_time"])
        for row in rows
    }) if timed else []
    development, holdout = [], []
    if len(event_keys) >= 2:
        split_at = min(len(event_keys) - 1, max(1, int(len(event_keys) * 0.70)))
        development_keys = set(event_keys[:split_at])
        for row in rows:
            key = (row["game_start_time"], row["event_id"] or row["game_start_time"])
            (development if key in development_keys else holdout).append(row)

    def holdout_market_metrics(sample, key, outcome):
        eligible = [row for row in sample if row.get("bet_eligible") is True
                    and row.get(key) is not None and row.get(outcome) is not None]
        if not eligible:
            return {"bets": 0, "brier": None, "log_loss": None, "hit_rate_pct": None}
        probs = [min(.999999, max(.000001, row[key] / 100)) for row in eligible]
        actual = [row[outcome] for row in eligible]
        return {
            "bets": len(eligible),
            "brier": mean([(p-y)**2 for p, y in zip(probs, actual)]),
            "log_loss": mean([-(y*math.log(p)+(1-y)*math.log(1-p)) for p, y in zip(probs, actual)]),
            "hit_rate_pct": mean(actual) * 100,
        }

    chronological_holdout = {
        "available": bool(holdout),
        "method": "chronological event-level 70/30 split; newest games held out",
        "development_games": len(development),
        "holdout_games": len(holdout),
        "minimum_sample_for_review": 200,
        "sample_sufficient_for_review": len(holdout) >= 200,
        "home_points_mae": mean([abs(x["projected_home"]-x["actual_home"]) for x in holdout]) if holdout else None,
        "away_points_mae": mean([abs(x["projected_away"]-x["actual_away"]) for x in holdout]) if holdout else None,
        "total_points_mae": mean([abs(x["predicted_total"]-x["actual_total"]) for x in holdout]) if holdout else None,
        "margin_mae": mean([abs(x["predicted_margin"]-x["actual_margin"]) for x in holdout]) if holdout else None,
        "markets": {
            "moneyline": {
                **holdout_market_metrics(holdout, "home_win_probability", "home_win"),
                "versus_no_vig_market": _market_score_metrics(
                    holdout, "home_win_probability", "market_home_win_probability", "home_win"),
            },
            "spread": {
                **holdout_market_metrics(holdout, "home_cover_probability", "home_cover"),
                "versus_no_vig_market": _market_score_metrics(
                    holdout, "home_cover_probability", "market_home_cover_probability", "home_cover"),
            },
            "total": {
                **holdout_market_metrics(holdout, "over_probability", "over"),
                "versus_no_vig_market": _market_score_metrics(
                    holdout, "over_probability", "market_over_probability", "over"),
            },
        },
    }

    result = {
        "status": "ready_for_review",
        "games": len(rows), "pending_rows_excluded": pending,
        "chronological_holdout": chronological_holdout,
        "postgame_forecasts_excluded": postgame_excluded,
        "home_points_mae": mean([abs(x["projected_home"] - x["actual_home"]) for x in rows]),
        "away_points_mae": mean([abs(x["projected_away"] - x["actual_away"]) for x in rows]),
        "total_points_mae": mean([abs(x["predicted_total"] - x["actual_total"]) for x in rows]),
        "margin_mae": mean([abs(x["predicted_margin"] - x["actual_margin"]) for x in rows]),
        "total_bias": mean([x["predicted_total"] - x["actual_total"] for x in rows]),
        "moneyline_games": sum(x.get("home_win") is not None for x in rows),
        "spread_games": sum(x.get("home_cover") is not None for x in rows),
        "total_games": sum(x.get("over") is not None for x in rows),
    }

    for key, outcome, name in (
        ("home_win_probability", "home_win", "moneyline"),
        ("home_cover_probability", "home_cover", "spread"),
        ("over_probability", "over", "total"),
    ):
        eligible = [x for x in rows if x.get(key) is not None and x.get(outcome) is not None]
        if eligible:
            probs = [x[key] / 100 for x in eligible]
            actual = [x[outcome] for x in eligible]
            clipped = [min(.999999, max(.000001, p)) for p in probs]
            result[name + "_brier"] = mean([(p-y)**2 for p, y in zip(probs, actual)])
            result[name + "_log_loss"] = mean([
                -(y*math.log(p) + (1-y)*math.log(1-p)) for p, y in zip(clipped, actual)
            ])
            result[name + "_calibration"] = calibration(eligible, key, outcome)
            result[name + "_hit_rate"] = mean(actual) * 100

    market_counts = {
        "moneyline": sum(x.get("bet_eligible") is True and x.get("home_win") is not None and x.get("home_win_probability") is not None for x in rows),
        "spread": sum(x.get("bet_eligible") is True and x.get("home_cover") is not None and x.get("home_cover_probability") is not None for x in rows),
        "total": sum(x.get("bet_eligible") is True and x.get("over") is not None and x.get("over_probability") is not None for x in rows),
    }
    result["market_benchmarks"] = {
        "moneyline": _market_score_metrics(
            rows, "home_win_probability", "market_home_win_probability", "home_win"),
        "spread": _market_score_metrics(
            rows, "home_cover_probability", "market_home_cover_probability", "home_cover"),
        "total": _market_score_metrics(
            rows, "over_probability", "market_over_probability", "over"),
    }
    result["market_benchmark_note"] = (
        "Betting benchmark samples additionally require data_ready and availability_confirmed. "
        "No-vig sportsbook probabilities are included only when both sides have valid odds "
        "and a timezone-aware quote timestamp no more than six hours before the forecast. "
        "Negative model_minus_market scores favor the model; this comparison is diagnostic, "
        "not a betting approval."
    )

    result["calibration_sample_counts"] = market_counts
    result["calibration_sample_gate"] = {
        market: {"required": 200, "observed": count, "sample_sufficient": count >= 200}
        for market, count in market_counts.items()
    }
    result["calibration_ready"] = False
    result["calibration_note"] = (
        "Sample counts alone cannot authorize betting. Require chronological holdout, "
        "positive CLV, acceptable Brier/log-loss versus market baseline, and manual review."
    )

    spread_clv = [x["closing_spread"] - x["spread"] for x in rows
                  if x.get("closing_spread") is not None and x.get("spread") is not None]
    total_clv = [x["closing_total"] - x["total"] for x in rows
                 if x.get("closing_total") is not None and x.get("total") is not None]
    if spread_clv:
        result["mean_closing_spread_minus_opening_spread"] = mean(spread_clv)
    if total_clv:
        result["mean_closing_total_minus_opening_total"] = mean(total_clv)
    return result


def main():
    parser = argparse.ArgumentParser(description="Backtest archived Doug's Elite NBA Simulator predictions")
    parser.add_argument("--csv", default="nba/ledger/predictions.csv")
    parser.add_argument("--output", default="nba-backtest-report.json")
    args = parser.parse_args()
    report = evaluate(args.csv)
    Path(args.output).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
