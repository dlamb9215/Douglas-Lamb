import unittest
from datetime import date, datetime, timezone, timedelta
from nba.player_props import parse_gamelog, project_player, _walk_players, confirmed_minutes, build_matchup_player_projections, validate_lineup_context, validate_game_availability

class TestNBAPlayerProps(unittest.TestCase):
    def test_roster_walker_ignores_team_objects(self):
        payload = {
            "team": {"id": "2", "displayName": "Boston Celtics"},
            "athletes": [
                {"id": "10", "fullName": "Player One", "displayName": "Player One", "position": {"abbreviation": "G"}},
                {"id": "11", "displayName": "Player Two", "jersey": "4", "position": {"abbreviation": "F"}},
            ],
        }
        found = list(_walk_players(payload))
        self.assertEqual({str(player["id"]) for player in found}, {"10", "11"})

    def test_roster_endpoint_rejects_wrong_returned_team(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        with patch("nba.player_props._get_json", return_value={
            "team": {"abbreviation": "BOS"},
            "athletes": [{"id": "1", "fullName": "Example Player"}],
        }):
            with self.assertRaisesRegex(RuntimeError, "roster team mismatch"):
                fetch_roster("WSH")

    def test_roster_ignores_nested_non_roster_athlete_references(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        payload = {
            "team": {"id": "1", "abbreviation": "ATL"},
            "athletes": [{
                "position": "Guards",
                "items": [{"id": "10", "fullName": "Roster Guard", "team": {"id": "1", "abbreviation": "ATL"}, "position": {"abbreviation": "G"}}],
                "metadata": {"id": "99", "fullName": "Unrelated Embedded Player"},
            }],
        }
        with patch("nba.player_props._get_json", return_value=payload):
            roster = fetch_roster("ATL")
        self.assertEqual([p["name"] for p in roster], ["Roster Guard"])

    def test_roster_checks_athlete_profile_when_roster_entry_has_no_team(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        roster_payload = {
            "team": {"id": "1", "abbreviation": "ATL"},
            "athletes": [{"id": "10", "fullName": "Profile-Verified Guard"}],
        }
        athlete_profile = {"id": "10", "displayName": "Profile-Verified Guard",
                           "team": {"$ref": "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/teams/1"}}
        with patch("nba.player_props._get_json", side_effect=[roster_payload, athlete_profile]):
            roster = fetch_roster("ATL")
        self.assertEqual([p["name"] for p in roster], ["Profile-Verified Guard"])

    def test_roster_excludes_profile_confirmed_cross_team_athlete(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        roster_payload = {
            "team": {"id": "1", "abbreviation": "ATL"},
            "athletes": [{"id": "10", "fullName": "Wrong Team Player"}],
        }
        athlete_profile = {"id": "10", "displayName": "Wrong Team Player",
                           "team": {"$ref": "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/teams/2"}}
        with patch("nba.player_props._get_json", side_effect=[roster_payload, athlete_profile]):
            with self.assertRaisesRegex(RuntimeError, "no direct player records"):
                fetch_roster("ATL")

    def test_roster_rejects_explicit_cross_team_athlete(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        payload = {
            "team": {"id": "1", "abbreviation": "ATL"},
            "athletes": [{"id": "10", "fullName": "Wrong Team", "team": {"id": "2", "abbreviation": "BOS"}}],
        }
        with patch("nba.player_props._get_json", return_value=payload):
            with self.assertRaisesRegex(RuntimeError, "cross-team athlete"):
                fetch_roster("ATL")

    def test_pelicans_roster_uses_espn_canonical_no_slug(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        payload = {
            "team": {"id": "3", "abbreviation": "NO"},
            "athletes": [{"id": "1", "fullName": "Example Pelican", "team": {"id": "3", "abbreviation": "NO"}}],
        }
        with patch("nba.player_props._get_json", return_value=payload) as get_json:
            roster = fetch_roster("NO")
        self.assertIn("/teams/no/roster", get_json.call_args_list[0].args[0])
        self.assertEqual(roster[0]["team_code"], "NO")

    def test_pelicans_modern_alias_normalizes_to_espn_no(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        payload = {
            "team": {"id": "3", "abbreviation": "NO"},
            "athletes": [{"id": "1", "fullName": "Example Pelican", "team": {"id": "3", "abbreviation": "NO"}}],
        }
        with patch("nba.player_props._get_json", return_value=payload) as get_json:
            roster = fetch_roster("NOP")
        self.assertIn("/teams/no/roster", get_json.call_args_list[0].args[0])
        self.assertEqual(roster[0]["team_code"], "NOP")

    def test_roster_endpoint_accepts_espn_canonical_alias(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        with patch("nba.player_props._get_json", return_value={
            "team": {"id": "5", "abbreviation": "WSH"},
            "athletes": [{"id": "1", "fullName": "Example Player", "team": {"id": "5", "abbreviation": "WSH"}}],
        }):
            roster = fetch_roster("WSH")
        self.assertEqual(roster[0]["team_code"], "WSH")

    def test_parse_gamelog_from_espn_v3_shape(self):
        payload = {
            "labels": ["MIN", "FG", "3PT", "FT", "REB", "AST", "STL", "BLK", "PTS"],
            "events": {
                "1": {"gameDate": "2026-11-01T00:00Z", "opponent": {"abbreviation": "NYK"}},
                "2": {"gameDate": "2026-11-03T00:00Z", "opponent": {"abbreviation": "MIA"}},
            },
            "seasonTypes": [{
                "displayName": "2026-27 Regular Season",
                "categories": [{"events": [
                    {"eventId": "1", "stats": ["34", "10-20", "2-5", "4-4", "8", "6", "1", "0", "26"]},
                    {"eventId": "2", "stats": ["DNP", "--", "--", "--", "--", "--", "--", "--", "--"]},
                ]}],
            }],
        }
        rows = parse_gamelog(payload, {"id": "p"}, None)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["minutes"], 34)
        self.assertEqual(rows[0]["points"], 26)
        self.assertEqual(rows[0]["rebounds"], 8)
        self.assertEqual(rows[0]["assists"], 6)

    def test_projector_excludes_questionable_and_out_players(self):
        player = {"id": "1", "name": "Test Player", "position": "G"}
        games = [{"minutes": 30, "points": 20, "rebounds": 5, "assists": 6} for _ in range(8)]
        self.assertIsNone(project_player(player, games, "Questionable"))
        self.assertIsNone(project_player(player, games, "Out"))

    def test_projector_generates_points_rebounds_assists_and_pra(self):
        player = {"id": "1", "name": "Test Player", "position": "G"}
        games = [
            {"minutes": 30 + (i % 3), "points": 18 + i, "rebounds": 4 + (i % 2), "assists": 5 + (i % 3)}
            for i in range(10)
        ]
        result = project_player(player, games, "Available", trials=5000, seed=10, lines={"points": 22.5, "rebounds": 5.5})
        self.assertIn("points", result["projections"])
        self.assertIn("rebounds", result["projections"])
        self.assertIn("assists", result["projections"])
        self.assertIn("pra", result["projections"])
        self.assertIsNotNone(result["projections"]["points"]["over_probability"])
        self.assertGreater(result["projected_minutes"], 0)

    def test_confirmed_lineup_gate(self):
        self.assertEqual(confirmed_minutes({"confirmed": True, "status": "available", "minutes": 34, "minutes_sd": 2}),
                         (34.0, 2.0, None))
        self.assertIsNotNone(confirmed_minutes({"confirmed": False, "status": "available", "minutes": 34, "minutes_sd": 2})[2])
        self.assertIsNotNone(confirmed_minutes({"confirmed": True, "status": "questionable", "minutes": 34, "minutes_sd": 2})[2])
        self.assertIsNotNone(confirmed_minutes({"confirmed": True, "status": "available", "minutes": 34, "minutes_sd": 9})[2])

    def test_lineup_starters_must_match_current_team_roster(self):
        from nba.player_props import validate_lineup_roster_membership
        lineup = {
            f"Player {i}": {"starter": True, "confirmed": True}
            for i in range(5)
        }
        roster = [{"name": f"Player {i}"} for i in range(5)]
        self.assertTrue(validate_lineup_roster_membership(lineup, roster)[0])
        roster.pop()
        self.assertFalse(validate_lineup_roster_membership(lineup, roster)[0])
        lineup["Player 5"] = {"starter": True, "confirmed": True}
        self.assertFalse(validate_lineup_roster_membership(lineup, roster)[0])

    def test_confirmed_lineup_source_and_freshness_gate(self):
        now = datetime(2026, 11, 9, 18, 0, tzinfo=timezone.utc)
        valid = {"source": "official team lineup", "confirmed_at": (now - timedelta(minutes=30)).isoformat(),
                 "teams": {"BOS": {}, "NYK": {}}}
        self.assertTrue(validate_lineup_context(valid, ["BOS", "NYK"], now)[0])
        stale = dict(valid, confirmed_at="2026-11-08T00:00:00+00:00")
        self.assertFalse(validate_lineup_context(stale, ["BOS", "NYK"], now)[0])
        missing_source = dict(valid, source="")
        self.assertFalse(validate_lineup_context(missing_source, ["BOS", "NYK"], now)[0])
        missing_team = dict(valid, teams={"BOS": {}})
        self.assertFalse(validate_lineup_context(missing_team, ["BOS", "NYK"], now)[0])

    def test_team_market_availability_requires_five_confirmed_starters_per_team(self):
        now = datetime.now(timezone.utc)
        teams = {}
        for team in ("BOS", "NYK"):
            teams[team] = {
                "Player " + str(i): {
                    "confirmed": True, "status": "available", "starter": True,
                    "minutes": 30, "minutes_sd": 2,
                }
                for i in range(5)
            }
        payload = {
            "source": "official team lineup",
            "confirmed_at": (now - timedelta(minutes=30)).isoformat(),
            "teams": teams,
        }
        self.assertTrue(validate_game_availability(payload, ["BOS", "NYK"], now)[0])
        payload["teams"]["BOS"].pop("Player 4")
        valid, reason = validate_game_availability(payload, ["BOS", "NYK"], now)
        self.assertFalse(valid)
        self.assertIn("five are required", reason)

    def test_player_props_withheld_without_confirmed_lineups(self):
        result = build_matchup_player_projections("BOS", "NYK", date(2026, 11, 9))
        self.assertEqual(result["teams"], {"BOS": [], "NY": []})
        self.assertIn("withheld", result["warnings"][0].lower())

    def test_player_props_fail_closed_when_either_official_team_report_is_unsubmitted(self):
        from unittest.mock import patch
        injury = {
            "source": "NBA official injury report",
            "team_submission": {"GS": "SUBMITTED", "MEM": "NOT YET SUBMITTED"},
            "player_statuses": [],
            "warnings": [],
        }
        with (
            patch("nba.player_props.validate_lineup_context", return_value=(True, "ok")),
            patch("nba.player_props.fetch_official_injuries", return_value=injury),
            patch("nba.player_props.fetch_roster") as roster_fetch,
        ):
            result = build_matchup_player_projections(
                "MEM", "GSW", date(2026, 11, 19),
                confirmed_lineups={"source": "test", "confirmed_at": datetime.now(timezone.utc).isoformat(),
                                   "teams": {"MEM": {}, "GS": {}}}
            )
        self.assertEqual(result["teams"], {"MEM": [], "GS": []})
        self.assertTrue(any("submission missing or incomplete" in warning for warning in result["warnings"]))
        roster_fetch.assert_not_called()

    def test_player_props_fail_closed_when_injury_row_does_not_match_team_roster(self):
        from unittest.mock import patch
        injury = {
            "source": "NBA official injury report",
            "team_submission": {"GS": "SUBMITTED", "MEM": "SUBMITTED"},
            "player_statuses": [{"team": "GS", "player": "Not A Warrior", "status": "Out", "reason": "test"}],
            "warnings": [],
        }
        rosters = {
            "GS": [{"id": "1", "name": "Actual Warrior", "active": True}],
            "MEM": [{"id": "2", "name": "Actual Grizzly", "active": True}],
        }
        with (
            patch("nba.player_props.validate_lineup_context", return_value=(True, "ok")),
            patch("nba.player_props.fetch_official_injuries", return_value=injury),
            patch("nba.player_props.fetch_roster", side_effect=lambda team: rosters[team]),
        ):
            result = build_matchup_player_projections(
                "MEM", "GSW", date(2026, 11, 19),
                confirmed_lineups={"source": "test", "confirmed_at": datetime.now(timezone.utc).isoformat(),
                                   "teams": {"MEM": {}, "GS": {}}}
            )
        self.assertEqual(result["teams"], {"MEM": [], "GS": []})
        self.assertTrue(any("roster mismatches" in warning for warning in result["warnings"]))

    def test_confirmed_minutes_override_historical_minutes(self):
        player = {"id": "1", "name": "Test Player", "position": "G"}
        games = [{"minutes": 20, "points": 12, "rebounds": 3, "assists": 4} for _ in range(8)]
        result = project_player(player, games, "Available", trials=5000, seed=4,
                                confirmed_minutes=35, confirmed_minutes_sd=1.5)
        self.assertEqual(result["projected_minutes"], 35)
        self.assertEqual(result["minutes_source"], "confirmed game-specific input")

    def test_projector_rejects_small_samples_and_low_minutes(self):
        player = {"id": "1", "name": "Test Player", "position": "G"}
        games = [{"minutes": 5, "points": 3, "rebounds": 1, "assists": 1} for _ in range(10)]
        self.assertIsNone(project_player(player, games))
        self.assertIsNone(project_player(player, games[:4]))


    def test_best_two_props_per_team_rank_by_no_vig_edge(self):
        from nba.player_props import select_best_two_props
        teams = {"BOS": [
            {"player": "A", "availability_confirmed": True, "projections": {
                "points": {"line": 20.5, "over_probability": 65.0, "under_probability": 35.0,
                           "market": {"over_odds": -110, "under_odds": -110, "book": "ESPN BET"}},
                "rebounds": {"line": 8.5, "over_probability": 55.0, "under_probability": 45.0,
                             "market": {"over_odds": -110, "under_odds": -110, "book": "ESPN BET"}},
                "assists": {"line": None, "over_probability": None, "under_probability": None},
            }},
            {"player": "B", "availability_confirmed": True, "projections": {
                "pra": {"line": 30.5, "over_probability": 62.0, "under_probability": 38.0,
                        "market": {"over_odds": -110, "under_odds": -110, "book": "ESPN BET"}},
            }},
        ]}
        result = select_best_two_props(teams)["BOS"]
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["player"], "A")
        self.assertEqual(result[0]["stat"], "POINTS")
        self.assertGreater(result[0]["edge_percentage_points"], 0)
        self.assertIsNotNone(result[0]["ev_per_100"])


    def test_provisional_watchlist_includes_research_candidates_but_never_eligible(self):
        from nba.player_props import select_provisional_prop_watchlist
        teams = {"GS": [{
            "player": "Test Guard", "availability": "not confirmed",
            "projected_minutes": 31.0, "minutes_source": "historical baseline",
            "projections": {"points": {
                "line": 19.5, "over_probability": 64.0, "under_probability": 36.0,
                "market": {"book": "DraftKings", "over_odds": -110, "under_odds": -110},
            }},
        }]}
        result = select_provisional_prop_watchlist(teams)
        self.assertEqual(result["GS"][0]["player"], "Test Guard")
        self.assertEqual(result["GS"][0]["side"], "OVER")
        self.assertFalse(result["GS"][0]["bet_eligible"])
        self.assertIn("historical-baseline", result["GS"][0]["ranking_basis"])

    def test_best_two_props_excludes_unconfirmed_player_availability(self):
        from nba.player_props import select_best_two_props
        teams = {"BOS": [{
            "player": "Provisional Player", "availability_confirmed": False, "games_used": 20,
            "projections": {"points": {
                "line": 20.5, "over_probability": 90.0, "under_probability": 10.0,
                "market": {"over_odds": -110, "under_odds": -110, "book": "DraftKings"},
            }},
        }]}
        self.assertEqual(select_best_two_props(teams)["BOS"], [])

    def test_numeric_and_structured_market_lines_are_supported(self):
        from nba.player_props import _market_line
        self.assertEqual(_market_line(22.5), (22.5, {}))
        line, market = _market_line({"line": 22.5, "over_odds": -110, "under_odds": -110, "book": "ESPN BET"})
        self.assertEqual(line, 22.5)
        self.assertEqual(market["book"], "ESPN BET")


    def test_provisional_props_blocked_when_official_injury_row_has_wrong_team(self):
        from unittest.mock import patch
        injury = {
            "source": "NBA official injury report",
            "report_url": "https://official.nba.com/report.pdf",
            "team_submission": {"BOS": "SUBMITTED", "ATL": "SUBMITTED"},
            "player_statuses": [{"team": "ATL", "player": "Player Listed On Wrong Team", "status": "Out"}],
            "warnings": [],
        }
        rosters = {
            "BOS": [{"id": "1", "name": "Boston Player", "active": True}],
            "ATL": [{"id": "2", "name": "Atlanta Player", "active": True}],
        }
        fallback = {
            "source": "ESPN public injury feed (third-party fallback; not the official NBA report)",
            "report_url": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries",
            "player_statuses": [{"team": "ATL", "player": "Not A Hawk", "status": "Out"}],
            "warnings": [],
        }
        with (
            patch("nba.player_props.fetch_official_injuries", return_value=injury),
            patch("nba.player_props.fetch_roster", side_effect=lambda team: rosters[team]),
            patch("nba.injuries._espn_injury_fallback", return_value=fallback),
        ):
            result = __import__("nba.player_props", fromlist=["build_provisional_matchup_projections"]).build_provisional_matchup_projections(
                "ATL", "BOS", date(2026, 12, 8)
            )
        self.assertEqual(result["mode"], "blocked_data_quality")
        self.assertEqual(result["teams"], {"ATL": [], "BOS": []})
        self.assertFalse(result["bet_eligible"])
        self.assertTrue(any("roster validation" in warning for warning in result["warnings"]))

    def test_provisional_props_blocked_when_official_team_report_not_submitted(self):
        from unittest.mock import patch
        injury = {
            "source": "NBA official injury report",
            "report_url": "https://official.nba.com/report.pdf",
            "team_submission": {"BOS": "SUBMITTED", "ATL": "NOT YET SUBMITTED"},
            "player_statuses": [],
            "warnings": [],
        }
        rosters = {
            "BOS": [{"id": "1", "name": "Boston Player", "active": True}],
            "ATL": [{"id": "2", "name": "Atlanta Player", "active": True}],
        }
        with (
            patch("nba.player_props.fetch_official_injuries", return_value=injury),
            patch("nba.player_props.fetch_roster", side_effect=lambda team: rosters[team]),
            patch("nba.injuries._espn_injury_fallback", side_effect=RuntimeError("test feed unavailable")),
        ):
            result = __import__("nba.player_props", fromlist=["build_provisional_matchup_projections"]).build_provisional_matchup_projections(
                "ATL", "BOS", date(2026, 12, 8)
            )
        self.assertEqual(result["mode"], "blocked_data_quality")
        self.assertEqual(result["teams"], {"ATL": [], "BOS": []})
        self.assertFalse(result["bet_eligible"])
        self.assertTrue(any("unsubmitted team report" in warning for warning in result["warnings"]))


    def test_render_prop_summary_displays_candidates_and_provisional_gate(self):
        from nba.player_props import render_prop_summary
        summary = render_prop_summary({
            "mode": "provisional_projection_only",
            "bet_eligible": False,
            "game_date": "2026-12-08",
            "home": "ATL",
            "away": "BOS",
            "top_provisional_props_by_team": {
                "BOS": [{
                    "player": "Test Player", "stat": "POINTS", "side": "OVER",
                    "line": 20.5, "model_probability": 65.2, "odds": -110,
                    "book": "DraftKings", "projected_minutes": 32.0,
                }],
                "ATL": [],
            },
            "warnings": ["Lineup not confirmed."],
        })
        self.assertIn("BOS — TOP PLAYER PROP CANDIDATES", summary)
        self.assertIn("Test Player | POINTS | OVER 20.5", summary)
        self.assertIn("PROVISIONAL RESEARCH ONLY", summary)
        self.assertIn("NOT BET ELIGIBLE", summary)
        self.assertIn("Lineup not confirmed.", summary)


if __name__ == "__main__":
    unittest.main()
