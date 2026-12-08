import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nba.player_prop_ledger import FIELDS, build_rows
from nba.settle_player_prop_ledger import settle_player_prop_ledger


def event():
    return {
        "id": "event-1",
        "date": "2026-12-08T20:00:00Z",
        "competitions": [{
            "status": {"type": {"state": "post", "completed": True}},
            "competitors": [
                {"homeAway": "home", "team": {"abbreviation": "ATL"}, "score": "110"},
                {"homeAway": "away", "team": {"abbreviation": "BOS"}, "score": "112"},
            ],
        }],
    }


class TestNBAPlayerPropSettlement(unittest.TestCase):
    def make_rows(self):
        payload = {
            "game_date": "2026-12-08", "home": "ATL", "away": "BOS",
            "retrieved_at": "2026-12-08T19:00:00Z",
            "teams": {"BOS": [{
                "player_id": "123", "player": "Example Player",
                "projected_minutes": 32, "minutes_source": "projected rotation input",
                "projected_starter": True, "availability": "not confirmed",
                "availability_confirmed": False, "bet_eligible": False,
                "projections": {
                    "points": {"mean": 21, "line": 20.5, "over_probability": 60,
                               "under_probability": 40, "market": {}},
                    "pra": {"mean": 32, "line": 31.5, "over_probability": 55,
                            "under_probability": 45, "market": {}},
                },
            }]},
        }
        readiness = {"sources": {"schedule_rest": {"event": {
            "event_id": "event-1", "date": "2026-12-08",
            "start_time": "2026-12-08T20:00:00Z",
        }}}}
        return build_rows(payload, readiness, "run-1", "sha-1")

    def write_ledger(self, path, rows):
        with open(path, "w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows(rows)

    def test_settles_points_and_pra_from_verified_completed_event(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "player_props.csv")
            rows = self.make_rows()
            self.write_ledger(path, rows)
            with patch("nba.settle_player_prop_ledger.fetch_player_gamelog", return_value=[
                {"date": "2026-12-08", "opponent": "BOS vs. ATL",
                 "points": 25, "rebounds": 6, "assists": 5}
            ]) as log_fetch:
                result = settle_player_prop_ledger(path, scoreboard_fetcher=lambda day: [event()])
            self.assertEqual(result["settled"], 2)
            log_fetch.assert_called_once()
            with open(path, newline="", encoding="utf-8") as handle:
                settled = list(csv.DictReader(handle))
            self.assertEqual([row["actual"] for row in settled], ["25.0", "36.0"])
            self.assertTrue(all(row["settled_at"] for row in settled))

    def test_dnp_or_missing_game_log_is_not_assigned_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "player_props.csv")
            self.write_ledger(path, self.make_rows())
            with patch("nba.settle_player_prop_ledger.fetch_player_gamelog", return_value=[]):
                result = settle_player_prop_ledger(path, scoreboard_fetcher=lambda day: [event()])
            self.assertEqual(result["settled"], 0)
            self.assertEqual(result["pending"], 2)
            with open(path, newline="", encoding="utf-8") as handle:
                pending = list(csv.DictReader(handle))
            self.assertTrue(all(row["actual"] == "" for row in pending))

    def test_refuses_player_log_for_wrong_team(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "player_props.csv")
            self.write_ledger(path, self.make_rows())
            with patch("nba.settle_player_prop_ledger.fetch_player_gamelog", return_value=[
                {"date": "2026-12-08", "opponent": "ATL vs. BOS",
                 "points": 25, "rebounds": 6, "assists": 5}
            ]):
                result = settle_player_prop_ledger(path, scoreboard_fetcher=lambda day: [event()])
            self.assertEqual(result["settled"], 0)
            self.assertTrue(any("team mismatch" in error for error in result["errors"]))

    def test_does_not_settle_before_game_is_final(self):
        in_progress = event()
        in_progress["competitions"][0]["status"]["type"]["completed"] = False
        in_progress["competitions"][0]["status"]["type"]["state"] = "in"
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "player_props.csv")
            self.write_ledger(path, self.make_rows())
            with patch("nba.settle_player_prop_ledger.fetch_player_gamelog") as log_fetch:
                result = settle_player_prop_ledger(path, scoreboard_fetcher=lambda day: [in_progress])
            self.assertEqual(result["settled"], 0)
            log_fetch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
