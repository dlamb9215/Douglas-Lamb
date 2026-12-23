import unittest
from datetime import datetime, timezone, timedelta
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from nba.slate_runner import _game_result, _rank_research_props, run_slate


class TestNBASlateRunner(unittest.TestCase):
    def test_game_result_extracts_full_score_and_half_projection(self):
        payload = {
            "result": {
                "home_points": 116.5, "away_points": 104.2, "total_points": 220.7,
                "home_margin": 12.3, "trials": 1_000_000, "home_win": 77.0,
                "away_win": 23.0, "home_cover": 54.0, "away_cover": 46.0,
                "over": 56.0, "under": 44.0,
                "first_half": {"home_avg": 58.0, "away_avg": 52.0,
                               "total_avg": 110.0, "home_win": 65.0, "away_win": 35.0},
            },
            "spread_line": -7.5, "total_line": 219.5,
            "data_ready": False, "availability_confirmed": False,
            "calibration_ready": False,
            "historical_context": {"status":"applied","applied_features":{"teams_adjusted":28,"venue_adjusted":20}},
            "team_comparison": {"home":{"pace":100,"off_rating":115,"def_rating":110},
                                "away":{"pace":98,"off_rating":112,"def_rating":114}},
            "home_travel_miles":0.0,"away_travel_miles":187.5,
        }
        result = _game_result("BOS", "WSH", payload)
        self.assertEqual((result["home"], result["away"]), ("BOS", "WSH"))
        self.assertEqual((result["home_score"], result["away_score"]), (116.5, 104.2))
        self.assertEqual(result["first_half_total"], 110.0)
        self.assertFalse(result["calibration_ready"])
        self.assertEqual(result["historical_context"]["status"],"applied")
        self.assertEqual(result["team_comparison"]["home"]["off_rating"],115)
        self.assertEqual(result["away_travel_miles"],187.5)

    def test_ranks_best_available_props_and_separates_85_percent_screen(self):
        teams = {
            "BOS": [{
                "player": "Example Player", "projected_minutes": 34, "availability": "unconfirmed",
                "projections": {
                    "points": {"mean": 24.2, "line": None, "probability_line": 24.5, "probability_line_type": "model_reference", "over_probability": 82.0, "under_probability": 17.0, "market": {}},
                    "rebounds": {"mean": 9.1, "line": 8.5, "probability_line": 8.5, "probability_line_type": "sportsbook", "over_probability": 87.0, "under_probability": 12.0, "market": {"over_odds": -110, "under_odds": -110, "book": "TestBook", "source": "TestFeed", "quoted_at": datetime.now(timezone.utc).isoformat()}},
                },
            }],
            "NYK": [],
        }
        best, qualified = _rank_research_props(teams)
        self.assertEqual(len(best["BOS"]), 1)
        self.assertEqual(best["BOS"][0]["stat"], "REBOUNDS")
        self.assertEqual(best["BOS"][0]["line_type"], "sportsbook")
        self.assertTrue(best["BOS"][0]["clears_85_percent"])
        self.assertEqual(len(qualified["BOS"]), 1)
        self.assertEqual(best["NYK"], [])

    def test_excludes_stale_and_one_sided_sportsbook_quotes_from_top_props(self):
        now = datetime.now(timezone.utc)
        teams = {"BOS": [{
            "player": "Example Player", "projected_minutes": 30,
            "projections": {
                "points": {
                    "mean": 25, "line": 24.5, "probability_line_type": "sportsbook",
                    "over_probability": 88, "under_probability": 12,
                    "market": {"over_odds": -110, "under_odds": -110, "book": "TestBook",
                               "source": "TestFeed", "quoted_at": (now - timedelta(hours=13)).isoformat()},
                },
                "rebounds": {
                    "mean": 8, "line": 7.5, "probability_line_type": "sportsbook",
                    "over_probability": 88, "under_probability": 12,
                    "market": {"over_odds": -110, "book": "TestBook",
                               "source": "TestFeed", "quoted_at": now.isoformat()},
                },
            },
        }]}
        best, qualified = _rank_research_props(teams, now=now)
        self.assertEqual(best["BOS"], [])
        self.assertEqual(qualified["BOS"], [])

    def test_player_prop_args_use_confirmed_game_lineup_when_file_exists(self):
        from nba.slate_runner import _player_prop_args

        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            game_dir = root / "props"
            game_dir.mkdir()
            lineup = root / "tor-at-wsh.json"
            lineup.write_text('{"source":"official","teams":{}}', encoding="utf-8")
            args = _player_prop_args("WSH", "TOR", date(2026, 12, 23), 100_000, game_dir, lineup)
            self.assertIn("--lineups-json", args)
            self.assertIn(str(lineup), args)
            self.assertNotIn("--provisional", args)

    def test_player_prop_args_remain_provisional_without_confirmed_file(self):
        from nba.slate_runner import _player_prop_args

        with TemporaryDirectory() as tmp:
            args = _player_prop_args(
                "WSH", "TOR", date(2026, 12, 23), 100_000, Path(tmp),
                Path(tmp) / "tor-at-wsh.json",
            )
            self.assertIn("--provisional", args)
            self.assertNotIn("--lineups-json", args)

    def test_refuses_to_publish_incomplete_slate(self):
        with TemporaryDirectory() as tmp:
            fake_events = [{"id": str(i)} for i in range(12)]
            with patch("nba.slate_runner.fetch_scoreboard", return_value=fake_events):
                with self.assertRaisesRegex(RuntimeError, "no NBA games|expected 13"):
                    run_slate(date(2026, 12, 16), Path(tmp), expected_games=13)


if __name__ == "__main__":
    unittest.main()
