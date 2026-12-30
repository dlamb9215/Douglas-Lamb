import csv
import tempfile
import unittest
from pathlib import Path

from nba.player_prop_ledger import FIELDS, append_rows, build_rows


class TestNBAPlayerPropLedger(unittest.TestCase):
    def setUp(self):
        self.payload = {
            "mode": "provisional_projection_only",
            "bet_eligible": False,
            "game_date": "2026-12-08",
            "home": "ATL",
            "away": "BOS",
            "retrieved_at": "2026-12-08T19:00:00Z",
            "teams": {
                "BOS": [{
                    "player_id": "123",
                    "player": "Example Player",
                    "projected_minutes": 32,
                    "minutes_source": "projected rotation input",
                    "projected_starter": True,
                    "availability": "not confirmed",
                    "availability_confirmed": False,
                    "bet_eligible": False,
                    "projections": {
                        "points": {
                            "mean": 21.4, "line": 20.5,
                            "over_probability": 61.0, "under_probability": 39.0,
                            "market": {"over_odds": -110, "under_odds": -110,
                                       "book": "DraftKings", "quoted_at": "2026-12-08T18:58:00Z"}
                        }
                    }
                }]
            }
        }
        self.readiness = {
            "sources": {"schedule_rest": {"event": {
                "event_id": "event-1", "start_time": "2026-12-08T20:00:00Z",
                "date": "2026-12-08"
            }}}
        }

    def test_build_rows_keeps_projected_inputs_provisional(self):
        rows = build_rows(self.payload, self.readiness, "run-1", "sha-1")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["forecast_id"], "run-1:event-1:BOS:123:points")
        self.assertEqual(row["projected_minutes"], 32)
        self.assertEqual(row["minutes_source"], "projected rotation input")
        self.assertEqual(row["projected_starter"], True)
        self.assertFalse(row["availability_confirmed"])
        self.assertFalse(row["bet_eligible"])
        self.assertEqual(row["actual"], "")

    def test_refuses_postgame_or_missing_start_time_forecasts(self):
        payload = dict(self.payload, retrieved_at="2026-12-08T20:00:00Z")
        with self.assertRaisesRegex(ValueError, "at or after game start"):
            build_rows(payload, self.readiness, "run-2", "sha-2")
        with self.assertRaisesRegex(ValueError, "scheduled game start"):
            build_rows(self.payload, {"sources": {}}, "run-2", "sha-2")

    def test_build_rows_archives_research_forecast_without_market_line(self):
        payload = {
            **self.payload,
            "teams": {"BOS": [{
                "player_id": "456", "player": "No Line Player",
                "projected_minutes": 28, "availability_confirmed": False,
                "bet_eligible": False,
                "projections": {"points": {
                    "mean": 18.7, "line": None,
                    "over_probability": 50.1, "under_probability": 49.9,
                    "probability_line_type": "model_reference", "market": {},
                }},
            }]},
        }
        rows = build_rows(payload, self.readiness, "run-2", "sha-2")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["projection"], 18.7)
        self.assertEqual(rows[0]["line"], "")
        self.assertEqual(rows[0]["over_probability"], "")
        self.assertFalse(rows[0]["bet_eligible"])

    def test_append_is_idempotent_and_schema_checked(self):
        rows = build_rows(self.payload, self.readiness, "run-1", "sha-1")
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "player_props.csv")
            first = append_rows(rows, path)
            second = append_rows(rows, path)
            self.assertEqual(first["rows_added"], 1)
            self.assertEqual(second["rows_added"], 0)
            with open(path, newline="", encoding="utf-8") as handle:
                reader = csv.DictReader(handle)
                self.assertEqual(reader.fieldnames, FIELDS)
                self.assertEqual(len(list(reader)), 1)


if __name__ == "__main__":
    unittest.main()
