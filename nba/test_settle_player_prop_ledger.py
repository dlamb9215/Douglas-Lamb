import csv
import tempfile
import unittest
from datetime import date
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
            "home": {"abbreviation": "ATL"}, "away": {"abbreviation": "BOS"},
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
                {"date": "2026-12-08", "team": "BOS", "opponent": "ATL",
                 "points": 25, "rebounds": 6, "assists": 5}
            ]) as log_fetch:
                result = settle_player_prop_ledger(path, scoreboard_fetcher=lambda day: [event()])
            self.assertEqual(result["settled"], 2)
            log_fetch.assert_called_once_with(
                "123", 2027, date(2026, 12, 9),
                provider="ESPN", team_code="BOS"
            )
            with open(path, newline="", encoding="utf-8") as handle:
                settled = list(csv.DictReader(handle))
            self.assertEqual([row["actual"] for row in settled], ["25.0", "36.0"])
            self.assertTrue(all(row["settled_at"] for row in settled))

    def test_settles_all_supported_single_and_combo_markets(self):
        stats = {
            "points": 20, "rebounds": 7, "assists": 5,
            "threes": 3, "steals": 2, "blocks": 1, "turnovers": 4,
            "pra": 32, "points_rebounds": 27, "points_assists": 25,
            "rebounds_assists": 12, "blocks_steals": 3,
        }
        payload = {
            "game_date": "2026-12-08", "home": "ATL", "away": "BOS",
            "retrieved_at": "2026-12-08T19:00:00Z",
            "teams": {"BOS": [{
                "player_id": "123", "player": "Example Player",
                "projections": {
                    stat: {"mean": value, "line": value - .5,
                           "over_probability": 60, "under_probability": 40}
                    for stat, value in stats.items()
                },
            }]},
        }
        readiness = {"sources": {"schedule_rest": {"event": {
            "event_id": "event-1", "date": "2026-12-08",
            "start_time": "2026-12-08T20:00:00Z",
            "home": {"abbreviation": "ATL"}, "away": {"abbreviation": "BOS"},
        }}}}
        rows = build_rows(payload, readiness, "run-all-markets", "sha-2")
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "player_props.csv")
            self.write_ledger(path, rows)
            game_log = {"date": "2026-12-08", "opponent": "BOS vs. ATL", **stats}
            with patch("nba.settle_player_prop_ledger.fetch_player_gamelog", return_value=[game_log]):
                result = settle_player_prop_ledger(path, scoreboard_fetcher=lambda day: [event()])
            self.assertEqual(result["settled"], len(stats))
            with open(path, newline="", encoding="utf-8") as handle:
                settled = {row["stat"]: float(row["actual"]) for row in csv.DictReader(handle)}
            self.assertEqual(settled, stats)

    def test_missing_optional_stat_remains_pending_instead_of_settling_zero(self):
        payload = {
            "game_date": "2026-12-08", "home": "ATL", "away": "BOS",
            "retrieved_at": "2026-12-08T19:00:00Z",
            "teams": {"BOS": [{
                "player_id": "123", "player": "Example Player",
                "projections": {"threes": {"mean": 2, "line": 1.5,
                                           "over_probability": 60, "under_probability": 40}},
            }]},
        }
        readiness = {"sources": {"schedule_rest": {"event": {
            "event_id": "event-1", "date": "2026-12-08",
            "start_time": "2026-12-08T20:00:00Z",
            "home": {"abbreviation": "ATL"}, "away": {"abbreviation": "BOS"},
        }}}}
        rows = build_rows(payload, readiness, "run-missing-stat", "sha-3")
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "player_props.csv")
            self.write_ledger(path, rows)
            with patch("nba.settle_player_prop_ledger.fetch_player_gamelog", return_value=[
                {"date": "2026-12-08", "opponent": "BOS vs. ATL", "points": 20}
            ]):
                result = settle_player_prop_ledger(path, scoreboard_fetcher=lambda day: [event()])
            self.assertEqual(result["settled"], 0)
            self.assertEqual(result["pending"], 1)
            self.assertTrue(any("omitted required stat" in error for error in result["errors"]))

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
