import unittest
from datetime import date, datetime, timezone
from unittest.mock import patch
from urllib.error import HTTPError

from nfl_player_prop_odds import fetch_nfl_player_prop_lines


class NflPlayerPropOddsTests(unittest.TestCase):
    def test_fetches_two_sided_same_book_lines_for_game_roster(self):
        events = [{
            "id": "event-123",
            "home_team": "Buffalo Bills",
            "away_team": "Miami Dolphins",
            "commence_time": "2026-12-20T18:00:00Z",
        }]
        odds = {
            "bookmakers": [{
                "key": "draftkings", "title": "DraftKings",
                "markets": [{
                    "key": "player_pass_yds",
                    "last_update": "2026-12-20T16:00:00Z",
                    "outcomes": [
                        {"description": "Josh Allen", "name": "Over", "point": 255.5, "price": -110},
                        {"description": "Josh Allen", "name": "Under", "point": 255.5, "price": -110},
                        {"description": "Not On Roster", "name": "Over", "point": 50.5, "price": -110},
                    ],
                }],
            }],
         }
        with patch("nfl_player_prop_odds._get_json", side_effect=[events, odds]) as mocked:
            lines, metadata = fetch_nfl_player_prop_lines(
                "BUF", "MIA", date(2026, 12, 20), "test-key",
                {"players": [{"name": "Josh Allen", "team": "BUF"}]},
                now=datetime(2026, 12, 20, 16, 10, tzinfo=timezone.utc),
            )
        self.assertEqual(mocked.call_count, 2)
        quote = lines["BUF:Josh Allen:passing_yards"]
        self.assertEqual(quote["line"], 255.5)
        self.assertEqual(quote["over_odds"], -110)
        self.assertEqual(quote["under_odds"], -110)
        self.assertEqual(metadata["quoted_props"], 1)
        self.assertEqual(metadata["bookmaker"], "draftkings")

    def test_rejects_stale_player_prop_quotes(self):
        events = [{
            "id": "event-123", "home_team": "Buffalo Bills",
            "away_team": "Miami Dolphins", "commence_time": "2026-12-20T18:00:00Z",
        }]
        odds = {"bookmakers": [{
            "key": "draftkings", "title": "DraftKings",
            "markets": [{
                "key": "player_pass_yds", "last_update": "2026-12-20T09:00:00Z",
                "outcomes": [
                    {"description": "Josh Allen", "name": "Over", "point": 255.5, "price": -110},
                    {"description": "Josh Allen", "name": "Under", "point": 255.5, "price": -110},
                ],
            }],
        }]}
        with patch("nfl_player_prop_odds._get_json", side_effect=[events, odds]):
            with self.assertRaisesRegex(RuntimeError, "No two-sided"):
                fetch_nfl_player_prop_lines(
                    "BUF", "MIA", date(2026, 12, 20), "test-key",
                    {"players": [{"name": "Josh Allen", "team": "BUF"}]},
                    now=datetime(2026, 12, 20, 16, 10, tzinfo=timezone.utc),
                )

    def test_rejects_missing_event_and_missing_api_key(self):
        with patch("nfl_player_prop_odds._get_json", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "No matching Odds API event"):
                fetch_nfl_player_prop_lines("BUF", "MIA", date(2026, 12, 20), "test-key", {"players": []})
        with self.assertRaisesRegex(RuntimeError, "ODDS_API_KEY"):
            fetch_nfl_player_prop_lines("BUF", "MIA", date(2026, 12, 20), "", {"players": []})

    def test_http_401_explains_how_to_fix_repository_secret(self):
        error = HTTPError("https://api.the-odds-api.com", 401, "Unauthorized", {}, None)
        with patch("nfl_player_prop_odds.urllib.request.urlopen", side_effect=error):
            with self.assertRaisesRegex(RuntimeError, "Replace the ODDS_API_KEY"):
                from nfl_player_prop_odds import _get_json
                _get_json("https://api.the-odds-api.com/test")


if __name__ == "__main__":
    unittest.main()
