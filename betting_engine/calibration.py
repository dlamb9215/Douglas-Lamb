"""Chronological, leakage-aware evaluation for betting forecasts.

This module evaluates forecasts; it does not fit or certify a model. Keep
forecast issuance timestamps and outcomes immutable so the holdout is genuinely
out of sample.
"""
from __future__ import annotations

from datetime import datetime, timezone
import math
from typing import Any, Iterable


def _stamp(value: Any, field: str) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be an ISO-8601 timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _probability(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("probability must be numeric")
    value = float(value)
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError("probability must be finite and between 0 and 1")
    return value


def chronological_holdout(
    rows: Iterable[dict[str, Any]], *, holdout_fraction: float = 0.2,
    min_train_events: int = 1,
) -> dict[str, Any]:
    """Split complete events by time, never splitting one event across sets."""
    if isinstance(holdout_fraction, bool) or not isinstance(holdout_fraction, (int, float)) or not 0 < holdout_fraction < 1:
        raise ValueError("holdout_fraction must be between 0 and 1")
    grouped: dict[str, tuple[datetime, list[dict[str, Any]]]] = {}
    for row in rows:
        if not isinstance(row, dict) or not row.get("event_id"):
            raise ValueError("each forecast requires an event_id")
        event_id = str(row["event_id"])
        stamp = _stamp(row.get("issued_at"), "issued_at")
        if event_id in grouped and grouped[event_id][0] != stamp:
            raise ValueError(f"event {event_id} has inconsistent issuance timestamps")
        grouped.setdefault(event_id, (stamp, []))[1].append(dict(row))
    ordered = sorted(grouped.items(), key=lambda item: (item[1][0], item[0]))
    if len(ordered) < min_train_events + 1:
        raise ValueError("not enough distinct events for a chronological holdout")
    holdout_count = max(1, math.ceil(len(ordered) * float(holdout_fraction)))
    train_events = ordered[:-holdout_count]
    test_events = ordered[-holdout_count:]
    if len(train_events) < min_train_events:
        raise ValueError("holdout leaves too few training events")
    train = [row for _, (_, event_rows) in train_events for row in event_rows]
    test = [row for _, (_, event_rows) in test_events for row in event_rows]
    return {
        "train": train,
        "holdout": test,
        "train_event_ids": [event_id for event_id, _ in train_events],
        "holdout_event_ids": [event_id for event_id, _ in test_events],
        "train_through": train_events[-1][1][0].isoformat(),
        "holdout_from": test_events[0][1][0].isoformat(),
        "event_level_split": True,
    }


def evaluate_binary_forecasts(
    rows: Iterable[dict[str, Any]], *, reliability_bins: int = 10,
) -> dict[str, Any]:
    """Calculate Brier, log loss, calibration and discrimination diagnostics."""
    if isinstance(reliability_bins, bool) or not isinstance(reliability_bins, int) or reliability_bins < 2:
        raise ValueError("reliability_bins must be an integer >= 2")
    forecasts = list(rows)
    if not forecasts:
        raise ValueError("at least one forecast is required")
    parsed = []
    for row in forecasts:
        if not isinstance(row, dict):
            raise ValueError("forecast rows must be objects")
        p = _probability(row.get("probability"))
        outcome = row.get("outcome")
        if outcome not in (0, 1, False, True):
            raise ValueError("outcome must be 0 or 1")
        parsed.append((p, int(outcome)))
    n = len(parsed)
    eps = 1e-15
    brier = sum((p - y) ** 2 for p, y in parsed) / n
    log_loss = -sum(y * math.log(max(eps, p)) + (1-y) * math.log(max(eps, 1-p)) for p, y in parsed) / n
    bins = []
    for index in range(reliability_bins):
        low, high = index / reliability_bins, (index + 1) / reliability_bins
        members = [(p, y) for p, y in parsed if low <= p < high or (index == reliability_bins - 1 and p == 1)]
        if members:
            bins.append({
                "lower_probability": round(low, 4),
                "upper_probability": round(high, 4),
                "count": len(members),
                "mean_predicted_probability": round(sum(p for p, _ in members) / len(members), 4),
                "observed_frequency": round(sum(y for _, y in members) / len(members), 4),
            })
    positives = [p for p, y in parsed if y == 1]
    negatives = [p for p, y in parsed if y == 0]
    auc = None
    if positives and negatives:
        wins = sum(1 if pos > neg else 0.5 if pos == neg else 0 for pos in positives for neg in negatives)
        auc = round(wins / (len(positives) * len(negatives)), 4)
    return {
        "sample_size": n,
        "positive_rate": round(sum(y for _, y in parsed) / n, 4),
        "brier_score": round(brier, 6),
        "log_loss": round(log_loss, 6),
        "roc_auc": auc,
        "reliability_bins": bins,
        "interpretation": "Evaluation only; no model is declared calibrated from this sample alone.",
    }


def evaluate_score_forecasts(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Measure point forecast bias and error without fitting on the holdout."""
    forecasts = list(rows)
    if not forecasts:
        raise ValueError("at least one score forecast is required")
    residuals = []
    for row in forecasts:
        predicted, actual = row.get("predicted"), row.get("actual")
        for value, field in ((predicted, "predicted"), (actual, "actual")):
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"{field} score must be finite and numeric")
        residuals.append(float(predicted) - float(actual))
    n = len(residuals)
    return {
        "sample_size": n,
        "mean_error_bias": round(sum(residuals) / n, 4),
        "mae": round(sum(abs(x) for x in residuals) / n, 4),
        "rmse": round(math.sqrt(sum(x*x for x in residuals) / n), 4),
        "interpretation": "Positive bias means forecasts run high; metrics are descriptive and not a calibration guarantee.",
    }


def assess_binary_calibration(
    rows: Iterable[dict[str, Any]], *, min_samples: int = 500,
    min_events: int = 100, max_expected_calibration_error: float = 0.05,
    min_brier_skill: float = 0.01,
) -> dict[str, Any]:
    """Apply a conservative release gate to genuinely out-of-sample forecasts.

    Callers must pass forecasts from a chronological holdout only. A large
    sample is not sufficient: Brier score must beat a constant base-rate
    forecast, log loss must also improve, and expected calibration error must
    remain within tolerance. This is a calibration gate, not a profitability
    or CLV test.
    """
    forecasts = list(rows)
    if min_samples < 1 or min_events < 1:
        raise ValueError("minimum sample and event counts must be positive")
    if not 0 < max_expected_calibration_error < 1:
        raise ValueError("max_expected_calibration_error must be between 0 and 1")
    if not 0 <= min_brier_skill < 1:
        raise ValueError("min_brier_skill must be between 0 and 1")
    event_ids = {str(row.get("event_id", "")).strip() for row in forecasts}
    if not forecasts:
        return {
            "ready": False, "sample_size": 0, "event_count": 0,
            "brier_score": None, "base_rate_brier_score": None,
            "brier_skill": None, "log_loss": None,
            "base_rate_log_loss": None, "expected_calibration_error": None,
            "thresholds": {
                "min_samples": min_samples, "min_events": min_events,
                "min_brier_skill": min_brier_skill,
                "max_expected_calibration_error": max_expected_calibration_error,
            },
            "blockers": ["no eligible holdout forecasts for this market"],
            "note": "No forecasts are not evidence of calibration or betting readiness.",
        }
    metrics = evaluate_binary_forecasts(forecasts)
    if "" in event_ids:
        raise ValueError("every calibration forecast requires an event_id")
    prevalence = metrics["positive_rate"]
    baseline_brier = prevalence * (1.0 - prevalence)
    eps = 1e-15
    baseline_log_loss = -(
        prevalence * math.log(max(eps, prevalence))
        + (1.0 - prevalence) * math.log(max(eps, 1.0 - prevalence))
    )
    brier_skill = (
        1.0 - metrics["brier_score"] / baseline_brier
        if baseline_brier > 0 else float("-inf")
    )
    ece = sum(
        item["count"] / metrics["sample_size"]
        * abs(item["mean_predicted_probability"] - item["observed_frequency"])
        for item in metrics["reliability_bins"]
    )
    blockers = []
    if metrics["sample_size"] < min_samples:
        blockers.append(f"holdout sample {metrics['sample_size']} is below {min_samples}")
    if len(event_ids) < min_events:
        blockers.append(f"holdout events {len(event_ids)} is below {min_events}")
    if not math.isfinite(brier_skill) or brier_skill < min_brier_skill:
        blockers.append("Brier skill does not clear the minimum improvement over the base-rate forecast")
    if metrics["log_loss"] >= baseline_log_loss:
        blockers.append("log loss does not beat the constant base-rate forecast")
    if ece > max_expected_calibration_error:
        blockers.append("expected calibration error exceeds the permitted tolerance")
    return {
        "ready": not blockers,
        "sample_size": metrics["sample_size"],
        "event_count": len(event_ids),
        "brier_score": metrics["brier_score"],
        "base_rate_brier_score": round(baseline_brier, 6),
        "brier_skill": round(brier_skill, 6) if math.isfinite(brier_skill) else None,
        "log_loss": metrics["log_loss"],
        "base_rate_log_loss": round(baseline_log_loss, 6),
        "expected_calibration_error": round(ece, 6),
        "thresholds": {
            "min_samples": min_samples,
            "min_events": min_events,
            "min_brier_skill": min_brier_skill,
            "max_expected_calibration_error": max_expected_calibration_error,
        },
        "blockers": blockers,
        "note": "Chronological holdout calibration only; this does not establish positive ROI, closing-line value, or betting readiness.",
    }
