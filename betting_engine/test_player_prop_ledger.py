import csv
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from betting_engine.player_prop_ledger import append_forecasts, append_report_forecasts, settle_forecast, evaluate_ledger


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

    def test_rejects_quote_timestamp_after_forecast_issuance(self):
        bad = dict(
            self.record,
            quoted_at_utc=(datetime.now(timezone.utc)+timedelta(minutes=1)).isoformat(),
        )
        with self.assertRaises(ValueError):
            append_forecasts([bad], self.path)

    def test_rejects_conflicting_rewrite_of_existing_forecast_id(self):
        append_forecasts([self.record], self.path)
        revised = dict(self.record, over_probability=60.0, under_probability=40.0)
        with self.assertRaisesRegex(ValueError, "conflicting rewrite"):
            append_forecasts([revised], self.path)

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

    def test_report_adapter_records_only_priced_nfl_props(self):
        report = {
            "generated_at_utc": self.record["issued_at_utc"],
            "matchup": {"home":"BUF","away":"MIA"},
            "players": [{
                "player":"Example Receiver","team":"BUF","position":"WR",
                "projection_status":"OFFICIALLY CONFIRMED ACTIVE STARTER",
                "props":[
                    {"stat":"receiving_yards","simulation":{
                        "line":64.5,"over_probability":55.0,
                        "under_probability":45.0,"push_probability":0.0,
                    }},
                    {"stat":"receptions","opponent_adjusted_projection":5.0},
                ],
            }],
        }
        result = append_report_forecasts(
            report, "NFL", event_id="BUF-MIA-2026W17",
            kickoff_utc=self.record["kickoff_utc"], path=self.path,
        )
        self.assertEqual(result["records_considered"], 1)
        self.assertEqual(result["added"], 1)

    def test_report_adapter_records_nba_market_projection(self):
        report = {
            "home":"BOS","away":"NYK",
            "retrieved_at":self.record["issued_at_utc"],
            "teams":{"BOS":[{
                "player":"Example Guard","position":"G",
                "injury_status":"Available",
                "projections":{"points":{
                    "line":22.5,"over_probability":54.0,
                    "under_probability":46.0,"push_probability":0.0,
                    "market":{"book":"ExampleBook","quoted_at":self.record["issued_at_utc"]},
                }},
            }]},
        }
        result = append_report_forecasts(
            report, "NBA", event_id="BOS-NYK-2026-12-27",
            kickoff_utc=self.record["kickoff_utc"], path=self.path,
        )
        self.assertEqual(result["added"], 1)

    def test_holdout_groups_all_forecasts_from_same_game(self):
        now = datetime.now(timezone.utc)
        first = dict(self.record)
        second = dict(self.record, player="Second Receiver",
                      issued_at_utc=(now+timedelta(minutes=5)).isoformat())
        later = dict(
            self.record, event_id="BUF-NYJ-2026W18",
            kickoff_utc=(now+timedelta(days=7)).isoformat(),
            issued_at_utc=(now+timedelta(days=7)-timedelta(hours=2)).isoformat(),
        )
        append_forecasts([first, second, later], self.path)
        with self.path.open(newline="", encoding="utf-8") as handle:
            ids = [row["forecast_id"] for row in csv.DictReader(handle)]
        settled_at = (now+timedelta(days=8)).isoformat()
        for forecast_id in ids:
            settle_forecast(forecast_id, 70, settled_at, self.path)
        result = evaluate_ledger(self.path)
        holdout = result["chronological_holdout"]
        self.assertEqual(holdout["development_events"], 1)
        self.assertEqual(holdout["holdout_events"], 1)
        self.assertEqual(holdout["holdout_props"], 1)
        self.assertEqual(holdout["metrics"]["over"]["sample_size"], 1)
        self.assertEqual(holdout["metrics"]["under"]["sample_size"], 1)

    def test_evaluation_does_not_claim_calibration_without_sample(self):
        result = evaluate_ledger(self.path)
        self.assertFalse(result["calibrated"])
        self.assertEqual(result["status"], "NO_LEDGER")


if __name__ == "__main__":
    unittest.main()
