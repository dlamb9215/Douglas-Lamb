import unittest
from datetime import date
from unittest.mock import patch

from nba.player_prop_odds import fetch_player_prop_lines, STAT_MAP


class FakeResponse:
    def __init__(self, payload):
        import json
        self.payload = json.dumps(payload).encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload


class TestSportsGameOddsPlayerProps(unittest.TestCase):
    def test_parses_two_sided_draftkings_points_market_for_requested_matchup(self):
        event = {
            "eventID": "event-1",
            "teams": {
                "home": {"teamID": "INDIANA_PACERS_NBA", "names": {"short": "IND"}},
                "away": {"teamID": "MIAMI_HEAT_NBA", "names": {"short": "MIA"}},
            },
            "status": {"startsAt": "2026-12-08T00:00:00Z"},
            "players": {
                "PASCAL_SIAKAM_1_NBA": {
                    "playerID": "PASCAL_SIAKAM_1_NBA", "name": "Pascal Siakam",
                    "teamID": "INDIANA_PACERS_NBA",
                }
            },
            "odds": {
                "points-PASCAL_SIAKAM_1_NBA-game-ou-over": {
                    "statID": "points", "statEntityID": "PASCAL_SIAKAM_1_NBA",
                    "playerID": "PASCAL_SIAKAM_1_NBA", "periodID": "game",
                    "betTypeID": "ou", "sideID": "over",
                    "byBookmaker": {"draftkings": {
                        "available": True, "overUnder": "22.5", "odds": "-115",
                        "lastUpdatedAt": "2026-12-07T00:10:00Z",
                    }},
                },
                "points-PASCAL_SIAKAM_1_NBA-game-ou-under": {
                    "statID": "points", "statEntityID": "PASCAL_SIAKAM_1_NBA",
                    "playerID": "PASCAL_SIAKAM_1_NBA", "periodID": "game",
                    "betTypeID": "ou", "sideID": "under",
                    "byBookmaker": {"draftkings": {
                        "available": True, "overUnder": "22.5", "odds": "-105",
                        "lastUpdatedAt": "2026-12-07T00:10:00Z",
                    }},
                },
            },
        }
        with patch("nba.player_prop_odds.urllib.request.urlopen", return_value=FakeResponse({
            "success": True, "data": [event]
        })):
            lines, metadata = fetch_player_prop_lines("IND", "MIA", date(2026, 12, 7), "test-key")
        self.assertEqual(lines["pascal siakam"]["points"]["line"], 22.5)
        self.assertEqual(lines["pascal siakam"]["points"]["over_odds"], -115)
        self.assertEqual(lines["pascal siakam"]["points"]["under_odds"], -105)
        self.assertEqual(metadata["status"], "available")
        self.assertEqual(metadata["two_sided_markets"], 1)

    def test_does_not_attach_a_player_to_an_unrelated_team(self):
        event = {
            "eventID": "event-1",
            "teams": {
                "home": {"teamID": "INDIANA_PACERS_NBA", "names": {"short": "IND"}},
                "away": {"teamID": "MIAMI_HEAT_NBA", "names": {"short": "MIA"}},
            },
            "players": {
                "STEPHEN_CURRY_1_NBA": {
                    "playerID": "STEPHEN_CURRY_1_NBA", "name": "Stephen Curry",
                    "teamID": "GOLDEN_STATE_WARRIORS_NBA",
                }
            },
            "odds": {
                "points-STEPHEN_CURRY_1_NBA-game-ou-over": {
                    "statID": "points", "playerID": "STEPHEN_CURRY_1_NBA",
                    "statEntityID": "STEPHEN_CURRY_1_NBA", "periodID": "game",
                    "betTypeID": "ou", "sideID": "over",
                    "byBookmaker": {"draftkings": {
                        "available": True, "overUnder": "25.5", "odds": "-110",
                    }},
                },
            },
        }
        with patch("nba.player_prop_odds.urllib.request.urlopen", return_value=FakeResponse({
            "success": True, "data": [event]
        })):
            lines, metadata = fetch_player_prop_lines("IND", "MIA", date(2026, 12, 7), "test-key")
        self.assertEqual(lines, {})
        self.assertEqual(metadata["status"], "no_two_sided_player_props")

    def test_maps_additional_nba_prop_markets(self):
        self.assertEqual(STAT_MAP["threepointersmade"], "threes")
        self.assertEqual(STAT_MAP["steals"], "steals")
        self.assertEqual(STAT_MAP["blocks"], "blocks")
        self.assertEqual(STAT_MAP["blocks+steals"], "blocks_steals")
        self.assertEqual(STAT_MAP["turnovers"], "turnovers")
        self.assertEqual(STAT_MAP["points+rebounds"], "points_rebounds")
        self.assertEqual(STAT_MAP["points+assists"], "points_assists")
        self.assertEqual(STAT_MAP["rebounds+assists"], "rebounds_assists")

    def test_missing_api_key_returns_explicit_not_configured_status(self):
        lines, metadata = fetch_player_prop_lines("IND", "MIA", date(2026, 12, 7), "")
        self.assertEqual(lines, {})
        self.assertEqual(metadata["status"], "not_configured")


    def test_dunkapi_player_props_require_exact_roster_team_and_fresh_two_sided_quote(self):
        import json
        from datetime import datetime, timedelta, timezone
        from unittest.mock import patch
        from nba.player_prop_odds import fetch_dunkapi_player_prop_lines

        now = datetime.now(timezone.utc)
        payload = {"data": {"props": [
            {
                "game_id": "game-1", "game_date": "2026-12-31",
                "player_name": "Example Player", "market": "player_points",
                "bookmaker": "draftkings", "line": 20.5,
                "over_odds": -110, "under_odds": -115,
                "captured_at": (now - timedelta(minutes=5)).isoformat(),
                "scheduled_start": (now + timedelta(hours=2)).isoformat(),
            },
            {
                "game_id": "game-1", "game_date": "2026-12-31",
                "player_name": "Unknown Player", "market": "player_rebounds",
                "bookmaker": "draftkings", "line": 5.5,
                "over_odds": -110, "under_odds": -110,
                "captured_at": (now - timedelta(minutes=5)).isoformat(),
                "scheduled_start": (now + timedelta(hours=2)).isoformat(),
            },
        ]}}

        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def read(self):
                return json.dumps(payload).encode()

        with patch("urllib.request.urlopen", return_value=Response()):
            lines, metadata = fetch_dunkapi_player_prop_lines(
                "game-1", date(2026, 12, 31), "CHA", "SAS", "test-key",
                {"Example Player": "SA"},
            )
        self.assertEqual(metadata["status"], "available")
        self.assertEqual(lines["SA:example player"]["points"]["line"], 20.5)
        self.assertEqual(lines["SA:example player"]["points"]["under_odds"], -115)
        self.assertNotIn("unknown player", str(lines))

if __name__ == "__main__":
    unittest.main()
