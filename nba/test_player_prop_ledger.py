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
                "date": "2026-12-08", "home": {"abbreviation": "ATL"},
                "away": {"abbreviation": "BOS"}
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

    def test_string_false_readiness_flags_remain_false(self):
        payload = dict(self.payload)
        teams = {"BOS": [dict(self.payload["teams"]["BOS"][0])]}
        player = teams["BOS"][0]
        player["availability_confirmed"] = "false"
        player["bet_eligible"] = "false"
        payload["teams"] = teams
        row = build_rows(payload, self.readiness, "run-1", "sha-1")[0]
        self.assertFalse(row["availability_confirmed"])
        self.assertFalse(row["bet_eligible"])

    def test_string_true_readiness_flags_are_true(self):
        payload = dict(self.payload)
        teams = {"BOS": [dict(self.payload["teams"]["BOS"][0])]}
        player = teams["BOS"][0]
        player["availability_confirmed"] = "true"
        player["bet_eligible"] = "1"
        payload["teams"] = teams
        row = build_rows(payload, self.readiness, "run-1", "sha-1")[0]
        self.assertTrue(row["availability_confirmed"])
        self.assertTrue(row["bet_eligible"])

    def test_refuses_postgame_or_missing_start_time_forecasts(self):
        payload = dict(self.payload, retrieved_at="2026-12-08T20:00:00Z")
        with self.assertRaisesRegex(ValueError, "at or after game start"):
            build_rows(payload, self.readiness, "run-2", "sha-2")
        with self.assertRaisesRegex(ValueError, "scheduled game start"):
            build_rows(self.payload, {"sources": {}}, "run-2", "sha-2")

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


    def test_rejects_non_finite_projection_values(self):
        for bad_value in (None, "not-a-number", "nan", "inf"):
            with self.subTest(projection_mean=bad_value):
                payload = dict(self.payload)
                teams = {"BOS": [dict(self.payload["teams"]["BOS"][0])]}
                player = teams["BOS"][0]
                player["projections"] = {"points": dict(player["projections"]["points"])}
                player["projections"]["points"]["mean"] = bad_value
                payload["teams"] = teams
                with self.assertRaisesRegex(ValueError, "invalid numeric|non-finite"):
                    build_rows(payload, self.readiness, "run-invalid", "sha-invalid")

    def test_rejects_nan_or_infinite_probability_and_line(self):
        for field, bad_value in (("over_probability", "nan"),
                                 ("under_probability", "inf"),
                                 ("line", "nan")):
            with self.subTest(field=field):
                payload = dict(self.payload)
                teams = {"BOS": [dict(self.payload["teams"]["BOS"][0])]}
                player = teams["BOS"][0]
                player["projections"] = {"points": dict(player["projections"]["points"])}
                player["projections"]["points"][field] = bad_value
                payload["teams"] = teams
                with self.assertRaisesRegex(ValueError, "non-finite"):
                    build_rows(payload, self.readiness, "run-invalid", "sha-invalid")


    def test_rejects_payload_for_different_scheduled_matchup(self):
        readiness = {
            "sources": {"schedule_rest": {"event": {
                "event_id": "event-1",
                "start_time": "2026-12-08T20:00:00Z",
                "home": {"abbreviation": "PHX"},
                "away": {"abbreviation": "SAC"},
            }}}
        }
        with self.assertRaisesRegex(ValueError, "does not match scheduled event"):
            build_rows(self.payload, readiness, "run-mismatch", "sha-mismatch")

    def test_requires_scheduled_home_and_away_identity(self):
        readiness = {
            "sources": {"schedule_rest": {"event": {
                "event_id": "event-1",
                "start_time": "2026-12-08T20:00:00Z",
            }}}
        }
        with self.assertRaisesRegex(ValueError, "missing scheduled home/away"):
            build_rows(self.payload, readiness, "run-no-teams", "sha-no-teams")

    def test_normalizes_espn_team_aliases_before_comparison(self):
        payload = dict(self.payload, home="GSW", away="NOP", teams={"NOP": self.payload["teams"]["BOS"]})
        readiness = {
            "sources": {"schedule_rest": {"event": {
                "event_id": "event-2",
                "start_time": "2026-12-08T20:00:00Z",
                "home": {"abbreviation": "GS"},
                "away": {"abbreviation": "NO"},
            }}}
        }
        rows = build_rows(payload, readiness, "run-alias", "sha-alias")
        self.assertEqual(rows[0]["home_team"], "GS")
        self.assertEqual(rows[0]["away_team"], "NO")

if __name__ == "__main__":
    unittest.main()
