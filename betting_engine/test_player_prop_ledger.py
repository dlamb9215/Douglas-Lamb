import csv
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from betting_engine.player_prop_ledger import append_forecasts, settle_forecast, evaluate_ledger


class PlayerPropLedgerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = Path(self.directory.name) / "props.csv"
        now = datetime.now(timezone.utc)
        self.record = {
            "sport":"NFL","event_id":"BUF-MIA-2026W17",
            "kickoff_utc":(now+timedelta(hours=2)).isoformat(),
            "issued_at_utc":now.isoformat(),
            "home_team":"BUF","away_team":"MIA",
            "player":"Example Receiver","team":"BUF","position":"WR",
            "stat":"receiving_yards","line":64.5,
            "over_probability":55.0,"under_probability":45.0,
            "push_probability":0.0,"over_odds":-110,"under_odds":-110,
            "sportsbook":"TestBook","quoted_at_utc":now.isoformat(),
            "availability_status":"confirmed_active","bet_eligible":False,
        }

    def tearDown(self):
        self.directory.cleanup()

    def test_append_is_idempotent_and_requires_pregame_timestamp(self):
        first = append_forecasts([self.record], self.path)
        second = append_forecasts([self.record], self.path)
        self.assertEqual(first["added"], 1)
        self.assertEqual(second["added"], 0)
        bad = dict(self.record, issued_at_utc=self.record["kickoff_utc"])
        with self.assertRaises(ValueError):
            append_forecasts([bad], self.path)

    def test_rejects_noncomplementary_probabilities(self):
        bad = dict(self.record, under_probability=40.0)
        with self.assertRaises(ValueError):
            append_forecasts([bad], self.path)

    def test_settlement_is_one_way_and_push_is_not_binary_outcome(self):
        saved = append_forecasts([self.record], self.path)
        row = settle_forecast(
            saved["path"] and self._read_id(),
            64.5, (datetime.now(timezone.utc)+timedelta(hours=3)).isoformat(),
            self.path,
        )
        self.assertEqual(row["outcome_over"], "")
        with self.assertRaises(ValueError):
            settle_forecast(row["forecast_id"], 70,
                            (datetime.now(timezone.utc)+timedelta(hours=4)).isoformat(),
                            self.path)

    def _read_id(self):
        with self.path.open(newline="", encoding="utf-8") as handle:
            return next(csv.DictReader(handle))["forecast_id"]

    def test_evaluation_does_not_claim_calibration_without_sample(self):
        result = evaluate_ledger(self.path)
        self.assertFalse(result["calibrated"])
        self.assertEqual(result["status"], "NO_LEDGER")


if __name__ == "__main__":
    unittest.main()
