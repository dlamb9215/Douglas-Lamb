"""Append-only player-prop forecast ledger for chronological evaluation.

Forecasts must be recorded before kickoff with a verified event ID and
timezone-aware kickoff. Settlement is a separate, one-way operation. The ledger
tracks predictions; it does not declare a model calibrated or betting-ready.
"""
from __future__ import annotations

import csv
import hashlib
import math
from datetime import datetime, timezone
from pathlib import Path

FIELDS = [
    "forecast_id", "sport", "event_id", "kickoff_utc", "issued_at_utc",
    "home_team", "away_team", "player", "team", "position", "stat", "line",
    "over_probability", "under_probability", "push_probability",
    "over_odds", "under_odds", "sportsbook", "quoted_at_utc",
    "availability_status", "bet_eligible", "actual", "outcome_over",
    "settled_at_utc",
]


def _stamp(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is required")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be ISO-8601") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _number(value, field, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be numeric")
    value = float(value)
    if not math.isfinite(value) or (low is not None and value < low) or (high is not None and value > high):
        raise ValueError(f"{field} is outside its valid range")
    return value


def _id(record):
    parts = "|".join(str(record.get(key, "")) for key in (
        "sport", "event_id", "player", "team", "stat", "line", "issued_at_utc"
    ))
    return hashlib.sha256(parts.encode("utf-8")).hexdigest()


def append_forecasts(records, path="player_prop_forecast_ledger.csv"):
    target = Path(path)
    existing = {}
    if target.exists():
        with target.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                existing[row["forecast_id"]] = row
    added = 0
    for source in records:
        row = dict(source)
        if str(row.get("sport", "")).upper() not in {"NBA", "NFL"}:
            raise ValueError("sport must be NBA or NFL")
        row["sport"] = str(row["sport"]).upper()
        for field in ("event_id", "player", "team", "stat", "home_team", "away_team"):
            if not str(row.get(field, "")).strip():
                raise ValueError(f"{field} is required")
        issued = _stamp(row.get("issued_at_utc"), "issued_at_utc")
        kickoff = _stamp(row.get("kickoff_utc"), "kickoff_utc")
        if issued >= kickoff:
            raise ValueError("player-prop forecasts must be issued before kickoff")
        line = _number(row.get("line"), "line")
        over = _number(row.get("over_probability"), "over_probability", 0, 100)
        under = _number(row.get("under_probability"), "under_probability", 0, 100)
        push = _number(row.get("push_probability", 0), "push_probability", 0, 100)
        if abs(over + under + push - 100) > 0.15:
            raise ValueError("over, under and push probabilities must sum to 100")
        for field in ("over_odds", "under_odds"):
            value = row.get(field)
            if value not in (None, ""):
                _number(value, field)
                if float(value) == 0:
                    raise ValueError(f"{field} cannot be zero")
        quoted = row.get("quoted_at_utc")
        if quoted:
            quote_stamp = _stamp(quoted, "quoted_at_utc")
            if quote_stamp > issued or quote_stamp >= kickoff:
                raise ValueError("sportsbook quote must be timestamped no later than forecast issuance and before kickoff")
        row["line"] = str(line)
        row["over_probability"] = str(over)
        row["under_probability"] = str(under)
        row["push_probability"] = str(push)
        row["forecast_id"] = _id(row)
        row.setdefault("actual", "")
        row.setdefault("outcome_over", "")
        row.setdefault("settled_at_utc", "")
        if row["forecast_id"] in existing:
            prior = existing[row["forecast_id"]]
            immutable_fields = (
                "over_probability", "under_probability", "push_probability",
                "over_odds", "under_odds", "sportsbook", "quoted_at_utc",
                "availability_status", "bet_eligible",
            )
            if any(str(prior.get(field, "")) != str(row.get(field, "")) for field in immutable_fields):
                raise ValueError(
                    "conflicting rewrite for an existing forecast ID; issue a new forecast timestamp instead"
                )
            continue
        existing[row["forecast_id"]] = row
        added += 1
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        for row in existing.values():
            writer.writerow({field: row.get(field, "") for field in FIELDS})
    return {"added": added, "total": len(existing), "path": str(target)}


def settle_forecast(forecast_id, actual, settled_at_utc, path="player_prop_forecast_ledger.csv"):
    actual = _number(actual, "actual", 0)
    settled = _stamp(settled_at_utc, "settled_at_utc")
    target = Path(path)
    if not target.exists():
        raise FileNotFoundError(str(target))
    with target.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    matches = [row for row in rows if row["forecast_id"] == forecast_id]
    if len(matches) != 1:
        raise ValueError("forecast_id must identify exactly one forecast")
    row = matches[0]
    if row.get("settled_at_utc"):
        raise ValueError("settled forecasts are immutable")
    if settled <= _stamp(row["kickoff_utc"], "kickoff_utc"):
        raise ValueError("settlement must occur after kickoff")
    line = float(row["line"])
    row["actual"] = str(actual)
    row["outcome_over"] = "" if actual == line else ("1" if actual > line else "0")
    row["settled_at_utc"] = settled.isoformat()
    with target.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return dict(row)


def evaluate_ledger(path="player_prop_forecast_ledger.csv"):
    from betting_engine.calibration import assess_binary_calibration, evaluate_binary_forecasts
    target = Path(path)
    if not target.exists():
        return {"status": "NO_LEDGER", "settled_props": 0, "calibrated": False}
    with target.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    settled = [row for row in rows if row.get("settled_at_utc") and row.get("outcome_over") in {"0", "1"}]
    if not settled:
        return {"status": "NO_SETTLED_PROPS", "settled_props": 0, "calibrated": False}
    events = {}
    for row in settled:
        event_id = row["event_id"]
        kickoff = _stamp(row["kickoff_utc"], "kickoff_utc")
        if event_id in events and events[event_id]["kickoff"] != kickoff:
            raise ValueError(f"event {event_id} has inconsistent kickoff timestamps")
        events.setdefault(event_id, {"kickoff": kickoff, "rows": []})["rows"].append(row)
    ordered = sorted(events.items(), key=lambda item: (item[1]["kickoff"], item[0]))
    report = {"status": "REVIEW_REQUIRED", "settled_props": len(settled), "calibrated": False}
    if len(ordered) < 2:
        report["status"] = "INSUFFICIENT_CHRONOLOGICAL_HISTORY"
        report["evaluation_note"] = "At least two distinct settled game events are required for an event-level chronological holdout."
        return report
    holdout_count = max(1, math.ceil(len(ordered) * 0.2))
    development, holdout = ordered[:-holdout_count], ordered[-holdout_count:]
    holdout_rows = [row for _, event in holdout for row in event["rows"]]
    over_forecasts = []
    under_forecasts = []
    for row in holdout_rows:
        over = float(row["over_probability"])
        under = float(row["under_probability"])
        non_push_total = over + under
        if non_push_total <= 0:
            continue
        over_forecasts.append({
            "probability": over / non_push_total,
            "outcome": int(row["outcome_over"]),
        })
        under_forecasts.append({
            "probability": under / non_push_total,
            "outcome": 1 - int(row["outcome_over"]),
        })
    report["chronological_holdout"] = {
        "split_basis": "game kickoff time; all forecasts from one game remain in the same partition",
        "development_events": len(development),
        "holdout_events": len(holdout),
        "development_through_kickoff_utc": development[-1][1]["kickoff"].isoformat(),
        "holdout_from_kickoff_utc": holdout[0][1]["kickoff"].isoformat(),
        "holdout_props": len(holdout_rows),
        "metrics": {
            "over": evaluate_binary_forecasts(over_forecasts),
            "under": evaluate_binary_forecasts(under_forecasts),
            "probability_basis": "conditional on a non-push result; pushes are excluded from binary calibration",
        },
    }
    over_rows = []
    under_rows = []
    for row in holdout_rows:
        over = float(row["over_probability"])
        under = float(row["under_probability"])
        non_push_total = over + under
        if non_push_total <= 0:
            continue
        over_rows.append({
            "event_id": row["event_id"],
            "probability": over / non_push_total,
            "outcome": int(row["outcome_over"]),
        })
        under_rows.append({
            "event_id": row["event_id"],
            "probability": under / non_push_total,
            "outcome": 1 - int(row["outcome_over"]),
        })
    report["calibration_release_gate"] = {
        "over": assess_binary_calibration(over_rows),
        "under": assess_binary_calibration(under_rows),
    }
    report["calibrated"] = (
        report["calibration_release_gate"]["over"]["ready"]
        and report["calibration_release_gate"]["under"]["ready"]
    )
    if report["calibrated"]:
        report["status"] = "CALIBRATION_HOLDOUT_GATE_PASSED"
    elif len(holdout_rows) < 200:
        report["status"] = "INSUFFICIENT_HOLDOUT_SAMPLE"
    else:
        report["status"] = "CALIBRATION_HOLDOUT_GATE_NOT_PASSED"
    report["note"] = "Calibration status is based on a chronological event-level holdout and requires sufficient events, Brier skill over a base-rate forecast, better log loss than baseline, and low calibration error. It is not proof of positive ROI, closing-line value, or overall betting readiness."
    return report

def append_report_forecasts(
    report, sport, *, event_id, kickoff_utc, path="player_prop_forecast_ledger.csv"
):
    """Extract only sportsbook-lined player props from an NBA/NFL report."""
    sport = str(sport).upper()
    if sport not in {"NBA", "NFL"}:
        raise ValueError("sport must be NBA or NFL")
    issued_at = report.get("generated_at_utc") or report.get("retrieved_at")
    matchup = report.get("matchup") or {}
    home = report.get("home") or matchup.get("home")
    away = report.get("away") or matchup.get("away")
    if not home or not away or not issued_at:
        raise ValueError("report must include matchup teams and a generation timestamp")
    records = []

    def add(player, team, position, stat, market, status):
        if not isinstance(market, dict) or market.get("line") is None:
            return
        if market.get("over_probability") is None or market.get("under_probability") is None:
            return
        quote = market.get("market") or {}
        records.append({
            "sport": sport, "event_id": event_id, "kickoff_utc": kickoff_utc,
            "issued_at_utc": issued_at, "home_team": home, "away_team": away,
            "player": player, "team": team, "position": position or "",
            "stat": stat, "line": market["line"],
            "over_probability": market["over_probability"],
            "under_probability": market["under_probability"],
            "push_probability": market.get("push_probability", 0),
            "over_odds": quote.get("over_odds", market.get("over_odds", "")),
            "under_odds": quote.get("under_odds", market.get("under_odds", "")),
            "sportsbook": quote.get("book") or quote.get("source") or "",
            "quoted_at_utc": quote.get("quoted_at") or quote.get("checked_at_utc") or "",
            "availability_status": status or "unknown",
            "bet_eligible": False,
        })

    if sport == "NFL":
        for player in report.get("players", []):
            for prop in player.get("props", []):
                simulation = prop.get("simulation")
                if not isinstance(simulation, dict):
                    continue
                market = dict(simulation)
                market["line"] = simulation.get("line")
                market["market"] = prop.get("market", {})
                add(player.get("player"), player.get("team"), player.get("position"),
                    prop.get("stat"), market, player.get("projection_status"))
    else:
        for team, players in report.get("teams", {}).items():
            for player in players:
                for stat, market in player.get("projections", {}).items():
                    add(player.get("player"), team, player.get("position"), stat,
                        market, player.get("injury_status"))
    result = append_forecasts(records, path)
    result["records_considered"] = len(records)
    return result
