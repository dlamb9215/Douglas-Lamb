import unittest

from betting_engine.calibration import (
    chronological_holdout,
    evaluate_binary_forecasts,
    evaluate_score_forecasts, assess_binary_calibration,
)


class CalibrationEvaluationTests(unittest.TestCase):
    def test_holdout_splits_whole_events_in_time_order(self):
        rows = [
            {"event_id": f"g{i}", "issued_at": f"2026-01-{i:02d}T12:00:00Z",
             "market": "moneyline", "probability": 0.6, "outcome": i % 2}
            for i in range(1, 11)
        ]
        split = chronological_holdout(rows, holdout_fraction=0.2)
        self.assertEqual(split["train_event_ids"], [f"g{i}" for i in range(1, 9)])
        self.assertEqual(split["holdout_event_ids"], ["g9", "g10"])
        self.assertTrue(set(split["train_event_ids"]).isdisjoint(split["holdout_event_ids"]))

    def test_same_event_cannot_have_conflicting_timestamps(self):
        rows = [
            {"event_id": "g1", "issued_at": "2026-01-01T12:00:00Z"},
            {"event_id": "g1", "issued_at": "2026-01-01T13:00:00Z"},
            {"event_id": "g2", "issued_at": "2026-01-02T12:00:00Z"},
        ]
        with self.assertRaisesRegex(ValueError, "inconsistent issuance"):
            chronological_holdout(rows)

    def test_binary_metrics_and_reliability_bins(self):
        rows = [
            {"probability": 0.9, "outcome": 1},
            {"probability": 0.8, "outcome": 1},
            {"probability": 0.2, "outcome": 0},
            {"probability": 0.1, "outcome": 0},
        ]
        result = evaluate_binary_forecasts(rows, reliability_bins=5)
        self.assertEqual(result["sample_size"], 4)
        self.assertEqual(result["brier_score"], 0.025)
        self.assertEqual(result["roc_auc"], 1.0)
        self.assertEqual(sum(x["count"] for x in result["reliability_bins"]), 4)

    def test_binary_metrics_reject_invalid_inputs(self):
        with self.assertRaises(ValueError):
            evaluate_binary_forecasts([{"probability": 1.2, "outcome": 1}])
        with self.assertRaises(ValueError):
            evaluate_binary_forecasts([{"probability": 0.5, "outcome": 2}])

    def test_empty_market_holdout_fails_closed_without_crashing(self):
        result = assess_binary_calibration([])
        self.assertFalse(result["ready"])
        self.assertEqual(result["sample_size"], 0)
        self.assertIn("no eligible holdout forecasts for this market", result["blockers"])

    def test_score_forecast_bias_and_error(self):
        result = evaluate_score_forecasts([
            {"predicted": 24, "actual": 20},
            {"predicted": 18, "actual": 20},
        ])
        self.assertEqual(result["mean_error_bias"], 1.0)
        self.assertEqual(result["mae"], 3.0)
        self.assertAlmostEqual(result["rmse"], 3.1623, places=4)


if __name__ == "__main__":
    unittest.main()
