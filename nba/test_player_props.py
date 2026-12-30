import unittest
from datetime import date, datetime, timezone, timedelta
from nba.player_props import parse_gamelog, project_player, _walk_players, confirmed_minutes, build_matchup_player_projections, validate_lineup_context, validate_game_availability, render_prop_summary, _injury_reporting_by_team

class TestNBAPlayerProps(unittest.TestCase):
    def test_confirmed_injury_reporting_maps_official_out_names_by_team(self):
        statuses, excluded = _injury_reporting_by_team(
            {
                ("BOS", "example center"): "Out",
                ("NY", "example guard"): "Questionable",
            },
            {
                "BOS": [{"name": "Example Center"}],
                "NY": [{"name": "Example Guard"}],
            },
            ["BOS", "NY"],
        )
        self.assertEqual(statuses["BOS"], [{"player_key": "example center", "status": "Out"}])
        self.assertEqual(excluded["BOS"], [{
            "player": "Example Center", "status": "Out",
            "source": "NBA official injury report",
        }])
        self.assertEqual(excluded["NY"], [])

    def test_prop_summary_lists_out_players_and_marks_them_excluded(self):
        summary = render_prop_summary({
            "home": "BOS", "away": "NY", "game_date": "2026-12-22",
            "mode": "provisional_projection_only", "bet_eligible": False,
            "listed_out_by_team": {
                "NY": [{"player": "Example Guard", "status": "Out"}],
                "BOS": [],
            },
            "teams": {"NY": [], "BOS": []},
        })
        self.assertIn("LISTED OUT — EXCLUDED FROM PLAYER PROJECTIONS", summary)
        self.assertIn("NY: Example Guard (Out)", summary)
        self.assertIn("BOS: No verified OUT designation captured", summary)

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

    def test_roster_uses_nba_official_common_team_roster(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        payload = {
            "resultSets": [{
                "name": "CommonTeamRoster",
                "headers": ["TeamID", "PLAYER", "PLAYER_ID", "POSITION"],
                "rowSet": [
                    ["1610612737", f"Atlanta Player {i}", 100 + i, "G"]
                    for i in range(12)
                ],
            }]
        }
        with patch("nba.player_props._get_nba_stats_json", return_value=payload) as get_json:
            roster = fetch_roster("ATL", 2027)
        self.assertIn("commonteamroster", get_json.call_args.args[0])
        self.assertIn("TeamID=1610612737", get_json.call_args.args[0])
        self.assertIn("Season=2026-27", get_json.call_args.args[0])
        self.assertEqual(len(roster), 12)
        self.assertTrue(all(p["roster_source"] == "NBA Stats CommonTeamRoster" for p in roster))
        self.assertTrue(all(p["team_code"] == "ATL" for p in roster))

    def test_roster_rejects_official_response_with_wrong_team_id(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        payload = {
            "resultSets": [{
                "name": "CommonTeamRoster",
                "headers": ["TeamID", "PLAYER", "PLAYER_ID", "POSITION"],
                "rowSet": [["1610612738", "Wrong Team Player", 1, "G"]] * 10,
            }]
        }
        with patch("nba.player_props._get_nba_stats_json", return_value=payload):
            with self.assertRaisesRegex(RuntimeError, "official roster team mismatch"):
                fetch_roster("ATL")

    def test_roster_fails_closed_when_official_source_unavailable(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        with (
            patch("nba.player_props._get_nba_stats_json", side_effect=RuntimeError("blocked")),
            patch("nba.player_props._fetch_espn_roster", side_effect=RuntimeError("ESPN unavailable")),
        ):
            with self.assertRaisesRegex(RuntimeError, "verified ESPN roster fallback also failed"):
                fetch_roster("ATL")


    def test_roster_falls_back_to_team_verified_espn_roster(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        payload = {
            "team": {"abbreviation": "ATL"},
            "athletes": [
                {"id": str(i), "fullName": f"Atlanta Player {i}", "position": {"abbreviation": "G"}}
                for i in range(12)
            ],
        }
        with (
            patch("nba.player_props._get_nba_stats_json", side_effect=RuntimeError("NBA Stats timeout")),
            patch("nba.player_props._get_json", return_value=payload),
        ):
            roster = fetch_roster("ATL", 2027)
        self.assertEqual(len(roster), 12)
        self.assertTrue(all(p["gamelog_provider"] == "ESPN" for p in roster))

    def test_projection_roster_requires_independent_nba_stats_and_espn_intersection(self):
        from unittest.mock import patch
        from nba.player_props import fetch_projection_roster
        espn = [{
            "id": str(i), "name": f"Atlanta Player {i}", "position": "G",
            "active": True, "team_code": "ATL",
            "roster_source": "ESPN team roster (team identity verified)",
            "gamelog_provider": "ESPN",
        } for i in range(12)]
        official = [{
            "id": str(100+i), "name": f"Atlanta Player {i}", "team_code": "ATL",
            "official_team_id": "1610612737",
            "roster_source": "NBA Stats CommonTeamRoster",
        } for i in range(10)]
        with (
            patch("nba.player_props.fetch_roster", return_value=official),
            patch("nba.player_props._fetch_espn_roster", return_value=espn),
        ):
            result = fetch_projection_roster("ATL", 2027)
        self.assertEqual(len(result), 10)
        self.assertTrue(all(row["gamelog_provider"] == "ESPN" for row in result))
        self.assertTrue(all(row["roster_verification"] == "independent NBA Stats/ESPN intersection" for row in result))
        self.assertEqual({row["name"] for row in result}, {f"Atlanta Player {i}" for i in range(10)})

    def test_projection_roster_fails_closed_when_sources_disagree(self):
        from unittest.mock import patch
        from nba.player_props import fetch_projection_roster
        espn = [{
            "id": str(i), "name": f"Wrong Team Player {i}", "team_code": "ATL",
            "roster_source": "ESPN team roster (team identity verified)",
            "gamelog_provider": "ESPN",
        } for i in range(12)]
        official = [{
            "id": str(100+i), "name": f"Atlanta Player {i}", "team_code": "ATL",
            "official_team_id": "1610612737",
            "roster_source": "NBA Stats CommonTeamRoster",
        } for i in range(10)]
        with (
            patch("nba.player_props.fetch_roster", return_value=official),
            patch("nba.player_props._fetch_espn_roster", return_value=espn),
        ):
            with self.assertRaisesRegex(RuntimeError, "intersection too small"):
                fetch_projection_roster("ATL", 2027)

    def test_espn_roster_fallback_rejects_wrong_team_identity(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        payload = {"team": {"abbreviation": "BOS"}, "athletes": [
            {"id": str(i), "fullName": f"Player {i}"} for i in range(12)
        ]}
        with (
            patch("nba.player_props._get_nba_stats_json", side_effect=RuntimeError("timeout")),
            patch("nba.player_props._get_json", return_value=payload),
        ):
            with self.assertRaisesRegex(RuntimeError, "team identity mismatch"):
                fetch_roster("ATL", 2027)

    def test_espn_player_gamelog_requires_team_code(self):
        from nba.player_props import fetch_player_gamelog
        with self.assertRaisesRegex(RuntimeError, "verified current team code"):
            fetch_player_gamelog("espn-123", 2027, provider="ESPN")

    def test_espn_scoreboard_lookup_checks_previous_local_date_for_utc_gamelog_events(self):
        from unittest.mock import patch
        from nba.player_props import _espn_event_teams_for_date, _ESPN_EVENT_TEAM_CACHE
        _ESPN_EVENT_TEAM_CACHE.clear()
        previous_day_payload = {
            "events": [{
                "id": "late-game",
                "competitions": [{
                    "competitors": [
                        {"team": {"abbreviation": "GSW"}},
                        {"team": {"abbreviation": "DEN"}},
                    ]
                }],
            }]
        }
        with patch("nba.player_props._get_json", side_effect=[{"events": []}, previous_day_payload]) as get_json:
            mapping = _espn_event_teams_for_date(date(2026, 11, 2))
        self.assertEqual(mapping["late-game"], {"GS", "DEN"})
        self.assertEqual(get_json.call_count, 2)
        self.assertIn("dates=20261102", get_json.call_args_list[0].args[0])
        self.assertIn("dates=20261101", get_json.call_args_list[1].args[0])

    def test_espn_gamelog_converts_utc_midnight_to_eastern_game_date(self):
        from nba.player_props import _espn_local_game_date, parse_gamelog
        self.assertEqual(_espn_local_game_date("2026-12-09T00:00:00Z"), date(2026, 12, 8))
        payload = {
            "labels": ["MIN", "REB", "AST", "PTS"],
            "events": {
                "late-game": {
                    "gameDate": "2026-12-09T00:00:00Z",
                    "opponent": {"abbreviation": "BOS"},
                }
            },
            "seasonTypes": [{
                "displayName": "2026-27 Regular Season",
                "categories": [{"events": [
                    {"eventId": "late-game", "stats": ["34", "8", "6", "26"]}
                ]}],
            }],
        }
        rows = parse_gamelog(
            payload, {"id": "espn-123"}, cutoff=date(2026, 12, 9),
            team_code="ATL", event_team_map={"late-game": {"ATL", "BOS"}},
        )
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2026-12-08")
        self.assertEqual(rows[0]["team"], "ATL")

    def test_espn_player_gamelog_filters_rows_by_scoreboard_team(self):
        from unittest.mock import patch
        from nba.player_props import fetch_player_gamelog
        payload = {
            "labels": ["MIN", "REB", "AST", "PTS"],
            "events": {
                "1": {"gameDate": "2026-11-01T19:00:00-04:00", "opponent": {"abbreviation": "BOS"}},
                "2": {"gameDate": "2026-11-03T19:00:00-05:00", "opponent": {"abbreviation": "MIA"}},
                "3": {"gameDate": "2026-11-04T19:00:00-05:00", "opponent": {"abbreviation": "ATL"}},
            },
            "seasonTypes": [{
                "displayName": "2026-27 Regular Season",
                "categories": [{"events": [
                    {"eventId": "1", "stats": ["34", "8", "6", "26"]},
                    {"eventId": "2", "stats": ["31", "5", "4", "18"]},
                    {"eventId": "3", "stats": ["29", "7", "3", "15"]},
                ]}],
            }],
        }
        with (
            patch("nba.player_props._get_json", return_value=payload) as get_json,
            patch("nba.player_props._espn_event_teams_for_date",
                  side_effect=[{"1": {"ATL", "BOS"}}, {"2": {"MIA", "CHI"}}, {"3": {"ATL", "BOS"}}]),
        ):
            rows = fetch_player_gamelog(
                "espn-123", 2027, date(2026, 12, 10), provider="ESPN", team_code="ATL"
            )
        self.assertIn("site.web.api.espn.com/apis/common/v3/sports/basketball/nba/athletes/espn-123/gamelog", get_json.call_args.args[0])
        self.assertIn("season=2027", get_json.call_args.args[0])
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["game_id"], "1")
        self.assertEqual(rows[0]["points"], 26)

    def test_roster_rejects_implausible_roster_size(self):
        from unittest.mock import patch
        from nba.player_props import fetch_roster
        payload = {
            "resultSets": [{
                "name": "CommonTeamRoster",
                "headers": ["TeamID", "PLAYER", "PLAYER_ID", "POSITION"],
                "rowSet": [["1610612737", "Only Player", 1, "G"]],
            }]
        }
        with patch("nba.player_props._get_nba_stats_json", return_value=payload):
            with self.assertRaisesRegex(RuntimeError, "implausible"):
                fetch_roster("ATL")

    def test_team_aliases_resolve_to_official_nba_team_ids(self):
        from nba.player_props import NBA_TEAM_IDS, ALIASES
        self.assertEqual(NBA_TEAM_IDS[ALIASES["NOP"]], "1610612740")
        self.assertEqual(NBA_TEAM_IDS[ALIASES["GSW"]], "1610612744")
        self.assertEqual(NBA_TEAM_IDS[ALIASES["WAS"]], "1610612764")

    def test_parse_nba_stats_gamelog_uses_nba_columns_and_cutoff(self):
        from nba.player_props import parse_nba_stats_gamelog
        payload = {
            "resultSets": [{
                "name": "PlayerGameLog",
                "headers": ["Game_ID", "GAME_DATE", "MATCHUP", "MIN", "PTS", "REB", "AST"],
                "rowSet": [
                    ["0022600300", "DEC 07, 2026", "ATL vs. BOS", "34:30", 25, 7, 6],
                    ["0022600290", "DEC 05, 2026", "ATL @ NYK", "DNP - Coach's Decision", 0, 0, 0],
                    ["0022600280", "DEC 03, 2026", "ATL @ MIA", "31:00", 18, 5, 4],
                ],
            }]
        }
        rows = parse_nba_stats_gamelog(payload, date(2026, 12, 6))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["date"], "2026-12-03")
        self.assertEqual(rows[0]["minutes"], 31)
        self.assertEqual(rows[0]["points"], 18)

    def test_parse_nba_stats_gamelog_includes_three_pointers_steals_and_blocks(self):
        from nba.player_props import parse_nba_stats_gamelog
        payload = {
            "resultSets": [{
                "name": "PlayerGameLog",
                "headers": ["Game_ID", "GAME_DATE", "MATCHUP", "MIN", "PTS", "REB", "AST", "FG3M", "STL", "BLK"],
                "rowSet": [["0022600300", "DEC 07, 2026", "ATL vs. BOS", "34:30", 25, 7, 6, 4, 2, 1]],
            }]
        }
        rows = parse_nba_stats_gamelog(payload)
        self.assertEqual(rows[0]["threes"], 4)
        self.assertEqual(rows[0]["steals"], 2)
        self.assertEqual(rows[0]["blocks"], 1)

    def test_fetch_player_gamelog_uses_nba_player_id_endpoint(self):
        from unittest.mock import patch
        from nba.player_props import fetch_player_gamelog
        payload = {
            "resultSets": [{
                "name": "PlayerGameLog",
                "headers": ["Game_ID", "GAME_DATE", "MATCHUP", "MIN", "PTS", "REB", "AST"],
                "rowSet": [["0022600300", "DEC 07, 2026", "ATL vs. BOS", "34:30", 25, 7, 6]],
            }]
        }
        with patch("nba.player_props._get_nba_stats_json", return_value=payload) as get_json:
            rows = fetch_player_gamelog("1630162", 2027)
        self.assertIn("/playergamelog?", get_json.call_args.args[0])
        self.assertIn("PlayerID=1630162", get_json.call_args.args[0])
        self.assertEqual(rows[0]["points"], 25)

    def test_parse_gamelog_from_espn_v3_shape(self):
        payload = {
            "labels": ["MIN", "FG", "3PT", "FT", "REB", "AST", "STL", "BLK", "PTS", "FGA", "FTA", "TO"],
            "events": {
                "1": {"gameDate": "2026-11-01T00:00Z", "opponent": {"abbreviation": "NYK"}},
                "2": {"gameDate": "2026-11-03T00:00Z", "opponent": {"abbreviation": "MIA"}},
            },
            "seasonTypes": [{
                "displayName": "2026-27 Regular Season",
                "categories": [{"events": [
                    {"eventId": "1", "stats": ["34", "10-20", "2-5", "4-4", "8", "6", "1", "0", "26", "20", "4", "3"]},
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
        self.assertEqual(rows[0]["threes"], 2)
        self.assertEqual(rows[0]["steals"], 1)
        self.assertEqual(rows[0]["blocks"], 0)
        self.assertEqual(rows[0]["fga"], 20)
        self.assertEqual(rows[0]["fta"], 4)
        self.assertEqual(rows[0]["turnovers"], 3)

    def test_projector_includes_questionable_but_excludes_out_players(self):
        player = {"id": "1", "name": "Test Player", "position": "G"}
        games = [{"minutes": 30, "points": 20, "rebounds": 5, "assists": 6} for _ in range(8)]
        self.assertIsNotNone(project_player(player, games, "Questionable", trials=1000))
        self.assertIsNone(project_player(player, games, "Out"))

    def test_projector_generates_points_rebounds_assists_and_pra(self):
        player = {"id": "1", "name": "Test Player", "position": "G"}
        games = [
            {"minutes": 30 + (i % 3), "points": 18 + i, "rebounds": 4 + (i % 2),
             "assists": 5 + (i % 3), "threes": 2 + (i % 2),
             "steals": 1 + (i % 2), "blocks": i % 2,
             "fga": 15 + (i % 2), "fta": 4, "turnovers": 2, "three_pa": 6}
            for i in range(10)
        ]
        result = project_player(player, games, "Available", trials=5000, seed=10,
                                lines={"points": 22.5, "rebounds": 5.5, "threes": 2.5, "steals": 1.5})
        self.assertIn("points", result["projections"])
        self.assertIn("rebounds", result["projections"])
        self.assertIn("assists", result["projections"])
        self.assertIn("pra", result["projections"])
        self.assertIn("threes", result["projections"])
        self.assertIn("steals", result["projections"])
        self.assertIn("blocks", result["projections"])
        self.assertIn("blocks_steals", result["projections"])
        self.assertIn("turnovers", result["projections"])
        self.assertIn("points_rebounds", result["projections"])
        self.assertIn("points_assists", result["projections"])
        self.assertIn("rebounds_assists", result["projections"])
        self.assertIn("double_double", result["projections"])
        self.assertIn("triple_double", result["projections"])
        self.assertIsNotNone(result["projections"]["threes"]["over_probability"])
        self.assertIsNotNone(result["projections"]["points"]["over_probability"])
        self.assertGreater(result["projected_minutes"], 0)
        self.assertGreater(result["usage_proxy_per36"], 0)
        self.assertIsNotNone(result["recent5_usage_proxy_per36"])
        self.assertIn("not official NBA usage percentage",result["usage_proxy_note"])

    def test_automatic_team_minutes_scale_normalizes_player_minutes_and_draws(self):
        player = {"id": "123", "name": "Example Player", "position": "G"}
        games = [
            {"minutes": 30.0, "points": 20, "rebounds": 4, "assists": 5,
             "threes": 2, "steals": 1, "blocks": 0, "turnovers": 2,
             "fga": 15, "fta": 4},
        ] * 10
        baseline = project_player(player, games, trials=2000, seed=7)
        scaled = project_player(player, games, trials=2000, seed=7, team_minutes_scale=0.8)
        self.assertAlmostEqual(scaled["projected_minutes"], baseline["projected_minutes"] * 0.8, places=6)
        self.assertAlmostEqual(
            scaled["projections"]["points"]["mean"],
            baseline["projections"]["points"]["mean"] * 0.8,
            places=6,
        )
        self.assertEqual(scaled["team_minutes_scale"], 0.8)
        with self.assertRaisesRegex(ValueError, "between 0.5 and 1.5"):
            project_player(player, games, team_minutes_scale=2.0)

    def test_matchup_rate_multipliers_use_bounded_team_pace_and_defense(self):
        import json
        import tempfile
        from pathlib import Path
        from nba.player_props import matchup_rate_multipliers
        payload = {"teams": {
            "CHA": {"pace": 110, "def_rating": 110, "opp_efg_pct": 0.56, "tov_pct": 0.16},
            "SA": {"pace": 100, "def_rating": 105, "opp_efg_pct": 0.54, "tov_pct": 0.14},
            "BOS": {"pace": 95, "def_rating": 100, "opp_efg_pct": 0.52, "tov_pct": 0.12},
        }}
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "team_stats.json"
            path.write_text(json.dumps(payload), encoding="utf-8")
            factors = matchup_rate_multipliers("CHA", "SAS", str(path))
        self.assertGreater(factors["points"], 1.0)
        self.assertGreater(factors["rebounds"], 1.0)
        self.assertTrue(all(0.90 <= value <= 1.10 for value in factors.values()))

    def test_recent_usage_shift_is_applied_as_a_bounded_role_adjustment(self):
        player = {"id": "124", "name": "Usage Example", "position": "G"}
        games = []
        for i in range(10):
            games.append({
                "minutes": 30.0, "points": 15 + (i >= 5) * 5, "rebounds": 4,
                "assists": 5, "threes": 2, "steals": 1, "blocks": 0,
                "turnovers": 2, "fga": 10 if i < 5 else 20, "fta": 2,
            })
        result = project_player(player, games, trials=2000, seed=8)
        self.assertGreater(result["role_usage_multiplier"], 1.0)
        self.assertLessEqual(result["role_usage_multiplier"], 1.10)
        self.assertGreater(result["projections"]["points"]["mean"], 0)

    def test_official_report_status_is_not_confirmed_when_roster_validation_is_incomplete(self):
        from nba.player_props import availability_label
        label = availability_label("Available", "NBA official injury report", False)
        self.assertIn("roster/team validation incomplete", label)
        self.assertNotIn("verified NBA official", label)

    def test_rotation_allocation_requires_full_regulation_minutes(self):
        from nba.player_props import rotation_allocation_status
        self.assertEqual(rotation_allocation_status(240.0), "passed")
        self.assertEqual(rotation_allocation_status(239.0), "underfilled")
        self.assertEqual(rotation_allocation_status(241.0), "failed_overallocated")

    def test_third_party_availability_is_never_labeled_as_official(self):
        from nba.player_props import availability_label
        self.assertIn(
            "third-party", availability_label("Available", "ESPN public injury feed", False)
        )
        self.assertIn(
            "verified NBA official", availability_label("Available", "NBA official injury report", True)
        )
        self.assertIn("not confirmed", availability_label(None, "unavailable", False))

    def test_dunkapi_lineup_parser_requires_exact_matchup_and_five_unique_starters(self):
        from nba.player_props import parse_dunkapi_starting_lineups
        payload = {"data": {"games": [{
            "game_id": "401937999", "date": "2026-12-31",
            "home": "CHA", "away": "SAS",
            "teams": [
                {"team": "CHA", "lineup_status": "Expected",
                 "starters": [{"name": f"Charlotte Player {i}"} for i in range(5)],
                 "inactive": [{"name": "Charlotte Inactive"}],
                 "expected_at": "2026-12-31T14:00:00Z"},
                {"team": "SA", "lineup_status": "Confirmed",
                 "starters": [f"San Antonio Player {i}" for i in range(5)],
                 "inactive": [], "confirmed_at": "2026-12-31T14:30:00Z"},
            ],
        }]}}
        result = parse_dunkapi_starting_lineups(payload, date(2026, 12, 31), "CHA", "SAS")
        self.assertEqual(result["teams"]["CHA"]["lineup_status"], "Expected")
        self.assertEqual(result["teams"]["SA"]["lineup_status"], "Confirmed")
        self.assertEqual(len(result["teams"]["CHA"]["starters"]), 5)
        self.assertEqual(result["away"], "SA")

    def test_dunkapi_lineup_parser_rejects_wrong_game_or_bad_starter_count(self):
        from nba.player_props import parse_dunkapi_starting_lineups
        payload = {"games": [{
            "date": "2026-12-31", "home": "CHA", "away": "SAS",
            "teams": [
                {"team": "CHA", "lineup_status": "Expected", "starters": ["A", "B", "C", "D"]},
                {"team": "SA", "lineup_status": "Expected", "starters": ["E", "F", "G", "H", "I"]},
            ],
        }]}
        with self.assertRaisesRegex(ValueError, "exactly five"):
            parse_dunkapi_starting_lineups(payload, date(2026, 12, 31), "CHA", "SAS")
        with self.assertRaisesRegex(ValueError, "exact SA@CHA games"):
            parse_dunkapi_starting_lineups(payload, date(2026, 12, 30), "CHA", "SAS")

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
            patch("nba.player_props.fetch_roster", side_effect=lambda team, season=2027: rosters[team]),
        ):
            result = build_matchup_player_projections(
                "MEM", "GSW", date(2026, 11, 19),
                confirmed_lineups={"source": "test", "confirmed_at": datetime.now(timezone.utc).isoformat(),
                                   "teams": {"MEM": {}, "GS": {}}}
            )
        self.assertEqual(result["teams"], {"MEM": [], "GS": []})
        self.assertTrue(any("roster mismatches" in warning for warning in result["warnings"]))

    def test_player_props_withheld_for_both_teams_when_one_lineup_roster_mismatches(self):
        from unittest.mock import patch
        injury = {
            "source": "NBA official injury report",
            "player_statuses_verified": True,
            "report_url": "https://official.nba.com/report.pdf",
            "team_submission": {"GS": "SUBMITTED", "MEM": "SUBMITTED"},
            "player_statuses": [],
            "warnings": [],
        }
        rosters = {
            "GS": [{"id": str(i), "name": f"Warrior {i}", "active": True, "team_code": "GS"} for i in range(5)],
            "MEM": [{"id": str(i+10), "name": f"Grizzly {i}", "active": True, "team_code": "MEM"} for i in range(5)],
        }
        def lineup(prefix, mismatch=False):
            return {
                f"{prefix} {i}": {
                    "starter": True, "confirmed": True, "status": "Available",
                    "minutes": 30, "minutes_sd": 2,
                }
                for i in range(4)
            } | {
                ("Wrong Team Starter" if mismatch else f"{prefix} 4"): {
                    "starter": True, "confirmed": True, "status": "Available",
                    "minutes": 30, "minutes_sd": 2,
                }
            }
        confirmed = {
            "source": "test confirmed lineup feed",
            "confirmed_at": datetime.now(timezone.utc).isoformat(),
            "teams": {"GS": lineup("Warrior", mismatch=True), "MEM": lineup("Grizzly")},
        }
        with (
            patch("nba.player_props.validate_lineup_context", return_value=(True, "ok")),
            patch("nba.player_props.fetch_official_injuries", return_value=injury),
            patch("nba.player_props.fetch_roster", side_effect=lambda team, season=2027: rosters[team]),
            patch("nba.player_props.fetch_player_gamelog") as gamelog,
        ):
            result = build_matchup_player_projections(
                "MEM", "GSW", date(2026, 12, 22), confirmed_lineups=confirmed
            )
        self.assertEqual(result["teams"], {"MEM": [], "GS": []})
        self.assertTrue(any("entire matchup" in warning for warning in result["warnings"]))
        gamelog.assert_not_called()

    def test_explicit_role_rate_scenario_adjusts_only_selected_stat(self):
        player = {"id": "scenario-1", "name": "Scenario Player"}
        games = [{
            "minutes": 30, "points": 20, "rebounds": 5, "assists": 4,
            "threes": 2, "steals": 1, "blocks": 1, "turnovers": 2,
        } for _ in range(8)]
        baseline = project_player(player, games, "Available", trials=5000, seed=17)
        scenario = project_player(player, games, "Available", trials=5000, seed=17,
                                  stat_rate_multipliers={"points": 1.2})
        self.assertAlmostEqual(scenario["projections"]["points"]["mean"],
                               baseline["projections"]["points"]["mean"] * 1.2, places=8)
        self.assertAlmostEqual(scenario["projections"]["rebounds"]["mean"],
                               baseline["projections"]["rebounds"]["mean"], places=8)
        self.assertEqual(scenario["stat_rate_multipliers"], {"points": 1.2})

    def test_explicit_role_rate_scenario_rejects_unsafe_inputs(self):
        player = {"id": "scenario-2", "name": "Scenario Player"}
        games = [{"minutes": 30, "points": 20, "rebounds": 5, "assists": 4} for _ in range(8)]
        for invalid in ({"points": 1.6}, {"points": 0.4}, {"points": float("nan")}, {"usage": 1.1}):
            with self.subTest(invalid=invalid):
                with self.assertRaises(ValueError):
                    project_player(player, games, "Available", trials=1000,
                                   stat_rate_multipliers=invalid)

    def test_projected_minutes_override_historical_baseline_without_confirmation(self):
        player = {"id": "1", "name": "Projected Player", "position": "G"}
        games = [{"minutes": 20, "points": 12, "rebounds": 3, "assists": 4} for _ in range(8)]
        result = project_player(player, games, "Available", trials=5000, seed=4,
                                projected_rotation_minutes=34, projected_rotation_minutes_sd=2.5)
        self.assertEqual(result["projected_minutes"], 34)
        self.assertEqual(result["minutes_source"], "projected rotation input")
        self.assertFalse(result["availability_confirmed"])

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
                "points": {"line": 20.5, "over_probability": 90.0, "under_probability": 10.0,
                           "market": {"over_odds": -110, "under_odds": -110, "book": "ESPN BET"}},
                "rebounds": {"line": 8.5, "over_probability": 85.0, "under_probability": 15.0,
                             "market": {"over_odds": -110, "under_odds": -110, "book": "ESPN BET"}},
                "threes": {"line": 2.5, "over_probability": 88.0, "under_probability": 12.0,
                           "market": {"over_odds": -110, "under_odds": -110, "book": "ESPN BET"}},
                "assists": {"line": None, "over_probability": None, "under_probability": None},
            }},
            {"player": "B", "availability_confirmed": True, "projections": {
                "pra": {"line": 30.5, "over_probability": 62.0, "under_probability": 38.0,
                        "market": {"over_odds": -110, "under_odds": -110, "book": "ESPN BET"}},
                "assists": {"line": 4.5, "over_probability": 87.0, "under_probability": 13.0,
                            "market": {"over_odds": -110, "under_odds": -110, "book": "ESPN BET"}},
            }},
        ]}
        result = select_best_two_props(teams)["BOS"]
        self.assertEqual(len(result), 2)
        self.assertEqual(result[0]["player"], "A")
        self.assertEqual(result[0]["stat"], "POINTS")
        self.assertGreater(result[0]["edge_percentage_points"], 0)
        self.assertIsNotNone(result[0]["ev_per_100"])
        self.assertTrue(all(item["model_probability"] >= 85 for item in result))
        self.assertEqual(len(select_best_two_props(teams, limit_per_team=4)["BOS"]), 4)


    def test_provisional_watchlist_includes_research_candidates_but_never_eligible(self):
        from nba.player_props import select_provisional_prop_watchlist
        teams = {"GS": [{
            "player": "Test Guard", "availability": "not confirmed",
            "projected_minutes": 31.0, "minutes_source": "historical baseline",
            "projections": {"points": {
                "line": 19.5, "over_probability": 86.0, "under_probability": 14.0,
                "market": {"book": "DraftKings", "over_odds": -110, "under_odds": -110},
            }},
        }]}
        result = select_provisional_prop_watchlist(teams)
        self.assertEqual(result["GS"][0]["player"], "Test Guard")
        self.assertEqual(result["GS"][0]["side"], "OVER")
        self.assertFalse(result["GS"][0]["bet_eligible"])
        self.assertIn("historical-baseline", result["GS"][0]["ranking_basis"])

    def test_provisional_watchlist_excludes_model_reference_and_zero_lines(self):
        from nba.player_props import select_provisional_prop_watchlist
        teams = {"GS": [{
            "player": "Research Player", "projected_minutes": 30,
            "projections": {
                "points": {
                    "line": None, "probability_line": 20.5,
                    "probability_line_type": "model_reference",
                    "over_probability": 70.0, "under_probability": 30.0,
                    "market": {},
                },
                "blocks": {
                    "line": 0, "over_probability": 100.0, "under_probability": 0.0,
                    "market": {"over_odds": -110, "under_odds": -110, "book": "DraftKings"},
                },
                "rebounds": {
                    "line": 5.5, "over_probability": 97.0, "under_probability": 3.0,
                    "market": {"over_odds": -110, "under_odds": -110, "book": "DraftKings"},
                },
                "assists": {
                    "line": 4.5, "over_probability": 90.0, "under_probability": 10.0,
                    "market": {"over_odds": -110, "under_odds": -110, "book": "DraftKings"},
                },
            },
        }]}
        result = select_provisional_prop_watchlist(teams)
        self.assertEqual(len(result["GS"]), 1)
        self.assertTrue(all(row["line_type"] == "sportsbook" for row in result["GS"]))
        self.assertTrue(all(row["line"] > 0 for row in result["GS"]))
        self.assertEqual({row["side"] for row in result["GS"]}, {"OVER"})
        self.assertTrue(all(row["player"] == "Research Player" for row in result["GS"]))
        self.assertTrue(all(row["bet_eligible"] is False for row in result["GS"]))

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


    def test_provisional_props_mark_availability_unknown_when_injury_rows_have_wrong_team(self):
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
            patch("nba.player_props.fetch_projection_roster", side_effect=lambda team, season=2027: rosters[team]),
            patch("nba.injuries._espn_injury_fallback", return_value=fallback),
            patch("nba.player_props.fetch_player_gamelog", return_value=[]),
        ):
            result = __import__("nba.player_props", fromlist=["build_provisional_matchup_projections"]).build_provisional_matchup_projections(
                "ATL", "BOS", date(2026, 12, 8),
                projected_lineups={
                    "source": "unit-test projected rotation",
                    "projected_at": datetime.now(timezone.utc).isoformat(),
                    "teams": {
                        "ATL": {"Atlanta Player": {"minutes": 30, "minutes_sd": 3, "starter": True}},
                        "BOS": {"Boston Player": {"minutes": 30, "minutes_sd": 3, "starter": True}},
                    },
                },
            )
        self.assertEqual(result["mode"], "provisional_projection_only")
        self.assertEqual(result["teams"], {"ATL": [], "BOS": []})
        self.assertFalse(result["bet_eligible"])
        self.assertTrue(any("all injury statuses ignored" in warning for warning in result["warnings"]))

    def test_provisional_props_mark_availability_unknown_when_official_team_report_not_submitted(self):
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
            patch("nba.player_props.fetch_projection_roster", side_effect=lambda team, season=2027: rosters[team]),
            patch("nba.injuries._espn_injury_fallback", side_effect=RuntimeError("test feed unavailable")),
            patch("nba.player_props.fetch_player_gamelog", return_value=[]),
        ):
            result = __import__("nba.player_props", fromlist=["build_provisional_matchup_projections"]).build_provisional_matchup_projections(
                "ATL", "BOS", date(2026, 12, 8),
                projected_lineups={
                    "source": "unit-test projected rotation",
                    "projected_at": datetime.now(timezone.utc).isoformat(),
                    "teams": {
                        "ATL": {"Atlanta Player": {"minutes": 30, "minutes_sd": 3, "starter": True}},
                        "BOS": {"Boston Player": {"minutes": 30, "minutes_sd": 3, "starter": True}},
                    },
                },
            )
        self.assertEqual(result["mode"], "provisional_projection_only")
        self.assertEqual(result["teams"], {"ATL": [], "BOS": []})
        self.assertFalse(result["bet_eligible"])
        self.assertTrue(any("submission is not confirmed" in warning for warning in result["warnings"]))
        self.assertTrue(any("availability is unknown" in warning for warning in result["warnings"]))


    def test_provisional_props_emit_roster_verified_candidates_when_lineup_is_not_confirmed(self):
        from unittest.mock import patch
        from nba.player_props import build_provisional_matchup_projections
        injury = {
            "source": "NBA official injury report",
            "player_statuses_verified": True,
            "report_url": "https://official.nba.com/report.pdf",
            "team_submission": {"BOS": "SUBMITTED", "ATL": "SUBMITTED"},
            "player_statuses": [],
            "warnings": [],
        }
        rosters = {
            "BOS": [{"id": "1001", "name": "Boston Player", "active": True}],
            "ATL": [{"id": "1002", "name": "Atlanta Player", "active": True}],
        }
        games = [
            {"date": f"2026-11-{i:02d}", "minutes": 30, "points": 20 + i % 3,
             "rebounds": 5, "assists": 4, "opponent": "OPP"}
            for i in range(1, 11)
        ]
        lines = {
            "boston player": {"points": {"line": 21.5, "over_odds": -110, "under_odds": -110, "book": "DraftKings"}},
            "atlanta player": {"points": {"line": 20.5, "over_odds": -110, "under_odds": -110, "book": "DraftKings"}},
        }
        with (
            patch("nba.player_props.fetch_official_injuries", return_value=injury),
            patch("nba.player_props.fetch_projection_roster", side_effect=lambda team, season=2027: rosters[team]),
            patch("nba.player_props.fetch_player_gamelog", return_value=games),
        ):
            result = build_provisional_matchup_projections(
                "ATL", "BOS", date(2026, 12, 8), trials=2000, lines_by_player=lines,
                projected_lineups={
                    "source": "Projected lineup provider",
                    "projected_at": datetime.now(timezone.utc).isoformat(),
                    "teams": {
                        "BOS": {"Boston Player": {"starter": True, "minutes": 35, "minutes_sd": 2}},
                        "ATL": {"Atlanta Player": {"starter": True, "minutes": 34, "minutes_sd": 2}},
                    },
                }
            )
        self.assertEqual(result["mode"], "provisional_projection_only")
        self.assertFalse(result["bet_eligible"])
        self.assertEqual(result["teams"]["BOS"][0]["player"], "Boston Player")
        self.assertEqual(result["teams"]["BOS"][0]["projected_minutes"], 35)
        self.assertEqual(result["teams"]["BOS"][0]["minutes_source"], "projected rotation input")
        self.assertTrue(result["teams"]["BOS"][0]["projected_starter"])
        self.assertEqual(result["teams"]["ATL"][0]["player"], "Atlanta Player")
        self.assertEqual(result["top_provisional_props_by_team"]["BOS"], [], "Degenerate near-certain estimates must not be shortlisted.")
        self.assertTrue(result["teams"]["BOS"][0]["projections"], "Full projections remain available for research.")

    def test_render_prop_summary_separates_model_forecasts_from_market_probabilities(self):
        from nba.player_props import render_prop_summary
        summary = render_prop_summary({
            "mode": "provisional_projection_only", "bet_eligible": False,
            "game_date": "2026-12-12", "home": "WAS", "away": "CHA",
            "teams": {"CHA": [{
                "player": "Example Player", "projected_minutes": 30.0,
                "projections": {
                    "points": {"mean": 20.0, "probability_line": 19.5,
                               "probability_line_type": "model_reference",
                               "over_probability": 61.0, "under_probability": 39.0},
                    "rebounds": {"mean": 5.0, "probability_line": 5.5,
                                 "probability_line_type": "model_reference",
                                 "over_probability": 42.0, "under_probability": 58.0},
                    "assists": {"mean": 4.0, "probability_line": 3.5,
                                "probability_line_type": "sportsbook",
                                "over_probability": 55.0, "under_probability": 45.0},
                    "pra": {"mean": 29.0, "probability_line": 28.5,
                            "probability_line_type": "model_reference",
                            "over_probability": 57.0, "under_probability": 43.0},
                },
            }], "WAS": []},
            "warnings": [],
        })
        self.assertIn("ALL PLAYER PROJECTIONS", summary)
        self.assertIn("POINTS FORECAST: mean 20.0", summary)
        self.assertIn("REBOUNDS FORECAST: mean 5.0", summary)
        self.assertIn("PRA FORECAST: mean 29.0", summary)
        self.assertIn("ASSISTS OVER 55.0% | UNDER 45.0%", summary)
        self.assertNotIn("POINTS OVER 61.0%", summary)
        self.assertNotIn("REBOUNDS OVER 42.0%", summary)
        self.assertNotIn("PRA OVER 57.0%", summary)
        self.assertIn("no sportsbook line; no market over/under probability", summary)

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
        self.assertIn("BOS — ALL PLAYER PROJECTIONS", summary)
        self.assertIn("Test Player | POINTS | OVER 20.5", summary)
        self.assertIn("PROVISIONAL RESEARCH ONLY", summary)
        self.assertIn("NOT BET ELIGIBLE", summary)
        self.assertIn("Lineup not confirmed.", summary)


    def test_provisional_projection_uses_provider_matching_verified_roster(self):
        from unittest.mock import patch
        from nba.player_props import build_provisional_matchup_projections
        injury = {
            "source": "NBA official injury report",
            "player_statuses_verified": True,
            "report_url": "https://official.nba.com/report.pdf",
            "team_submission": {"BOS": "SUBMITTED", "ATL": "SUBMITTED"},
            "player_statuses": [],
            "warnings": [],
        }
        rosters = {
            "BOS": [{"id": "1001", "name": "Boston Player", "active": True, "gamelog_provider": "ESPN"}],
            "ATL": [{"id": "1002", "name": "Atlanta Player", "active": True, "gamelog_provider": "ESPN"}],
        }
        games = [
            {"date": f"2026-11-{i:02d}", "minutes": 30, "points": 20, "rebounds": 5, "assists": 4}
            for i in range(1, 11)
        ]
        with (
            patch("nba.player_props.fetch_official_injuries", return_value=injury),
            patch("nba.player_props.fetch_projection_roster", side_effect=lambda team, season=2027: rosters[team]) as roster_fetch,
            patch("nba.player_props.fetch_player_gamelog", return_value=games) as log_fetch,
        ):
            result = build_provisional_matchup_projections(
                "ATL", "BOS", date(2026, 12, 8), trials=1000,
                projected_lineups={
                    "source": "test projected rotation feed",
                    "projected_at": datetime.now(timezone.utc).isoformat(),
                    "teams": {
                        "ATL": {"Atlanta Player": {"starter": True, "minutes": 34, "minutes_sd": 2}},
                        "BOS": {"Boston Player": {"starter": True, "minutes": 35, "minutes_sd": 2}},
                    },
                },
            )
        self.assertEqual(len(result["teams"]["ATL"]), 1)
        self.assertEqual(len(result["teams"]["BOS"]), 1)
        self.assertEqual(log_fetch.call_count, 2)
        self.assertTrue(all(call.args[3] == "ESPN" for call in log_fetch.call_args_list))
        # The rosters fetched for injury validation are reused for projection.
        self.assertEqual(roster_fetch.call_count, 2)



    def test_provisional_props_auto_build_from_roster_logs_without_rotation_file(self):
        from unittest.mock import patch
        from nba.player_props import build_provisional_matchup_projections
        injury = {
            "source": "NBA official injury report",
            "player_statuses_verified": True,
            "report_url": "https://official.nba.gov/injury-report.pdf",
            "team_submission": {"BOS": "SUBMITTED", "ATL": "SUBMITTED"},
            "player_statuses": [],
            "warnings": [],
        }
        rosters = {
            "BOS": [{"id": "1001", "name": "Boston Player", "position": "G", "active": True, "gamelog_provider": "ESPN"}],
            "ATL": [{"id": "1002", "name": "Atlanta Player", "position": "G", "active": True, "gamelog_provider": "ESPN"}],
        }
        games = [
            {"date": f"2026-11-{i:02d}", "minutes": 30, "points": 20 + i % 3,
             "rebounds": 5, "assists": 4, "opponent": "OPP"}
            for i in range(1, 11)
        ]
        lines = {
            "boston player": {"points": {"line": 21.5, "over_odds": -110, "under_odds": -110, "book": "DraftKings"}},
            "atlanta player": {"points": {"line": 20.5, "over_odds": -110, "under_odds": -110, "book": "DraftKings"}},
        }
        with (
            patch("nba.player_props.fetch_official_injuries", return_value=injury),
            patch("nba.player_props.fetch_projection_roster", side_effect=lambda team, season=2027: rosters[team]),
            patch("nba.player_props.fetch_player_gamelog", return_value=games),
        ):
            result = build_provisional_matchup_projections(
                "ATL", "BOS", date(2026, 12, 8), trials=2000, lines_by_player=lines,
                projected_lineups=None,
            )
        self.assertEqual(result["mode"], "provisional_projection_only")
        self.assertFalse(result["bet_eligible"])
        self.assertEqual(result["teams"]["BOS"][0]["player"], "Boston Player")
        self.assertEqual(result["teams"]["ATL"][0]["player"], "Atlanta Player")
        self.assertEqual(result["teams"]["BOS"][0]["minutes_source"], "unconfirmed historical baseline")
        self.assertFalse(result["teams"]["BOS"][0]["availability_confirmed"])
        self.assertEqual(result["top_provisional_props_by_team"]["BOS"], [], "Degenerate near-certain estimates must not be shortlisted.")
        self.assertTrue(result["teams"]["BOS"][0]["projections"], "Full projections remain available for research.")
        self.assertIn("automatic", result["projected_lineup_source"].lower())


    def test_projection_roster_keeps_official_nba_ids_for_team_filtered_logs(self):
        from unittest.mock import patch
        from nba.player_props import fetch_projection_roster
        official = [
            {"id": str(1000+i), "name": f"Player {i}", "team_code": "ATL",
             "official_team_id": "1610612737",
             "roster_source": "NBA Stats CommonTeamRoster"}
            for i in range(10)
        ]
        espn = [
            {"id": str(2000+i), "name": f"Player {i}", "team_code": "ATL",
             "roster_source": "ESPN team roster (team identity verified)",
             "gamelog_provider": "ESPN"}
            for i in range(10)
        ]
        with (
            patch("nba.player_props.fetch_roster", return_value=official),
            patch("nba.player_props._fetch_espn_roster", return_value=espn),
        ):
            roster = fetch_projection_roster("ATL", 2027)
        self.assertEqual([p["id"] for p in roster], [str(2000+i) for i in range(10)])
        self.assertTrue(all(p["roster_source"] == "NBA Stats CommonTeamRoster + ESPN team-verified intersection" for p in roster))
        self.assertTrue(all(p["roster_verification"] == "independent NBA Stats/ESPN intersection" for p in roster))
        self.assertTrue(all(p["official_team_id"] == "1610612737" for p in roster))
        self.assertTrue(all(p["gamelog_provider"] == "ESPN" for p in roster))

    def test_protected_props_require_stable_recent_role_and_real_book_line(self):
        from nba.player_props import select_protected_prop_watchlist
        teams = {"BOS": [{
            "player": "Stable Starter", "projected_minutes": 34,
            "recent_starts": 8, "recent_start_sample": 10,
            "recent5_minutes_avg": 34, "recent5_minutes_sd": 2,
            "projections": {
                "points": {"line": 21.5, "over_probability": 68, "under_probability": 32,
                           "market": {"over_odds": -110, "under_odds": -110, "book": "DraftKings"}},
                "rebounds": {"line": None, "over_probability": 80, "under_probability": 20},
            },
        }, {
            "player": "Unstable Bench Player", "recent_starts": 1, "recent_start_sample": 10,
            "recent5_minutes_avg": 14, "recent5_minutes_sd": 7,
            "projections": {"points": {"line": 9.5, "over_probability": 72, "under_probability": 28,
                                       "market": {"over_odds": -110, "under_odds": -110}}},
        }]}
        result = select_protected_prop_watchlist(teams)
        self.assertEqual(len(result["BOS"]), 1)
        self.assertEqual(result["BOS"][0]["player"], "Stable Starter")
        self.assertFalse(result["BOS"][0]["bet_eligible"])

    def test_nba_stats_gamelog_filters_each_row_by_player_team(self):
        from nba.player_props import parse_nba_stats_gamelog
        payload = {"resultSets": [{
            "name": "PlayerGameLog",
            "headers": ["Game_ID", "GAME_DATE", "MATCHUP", "TEAM_ABBREVIATION", "MIN", "PTS", "REB", "AST"],
            "rowSet": [
                ["1", "DEC 07, 2026", "ATL vs. BOS", "ATL", "34:00", 24, 6, 5],
                ["2", "DEC 05, 2026", "BOS vs. ATL", "BOS", "32:00", 18, 4, 7],
            ],
        }]}
        rows = parse_nba_stats_gamelog(payload, date(2026, 12, 8), "ATL")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["game_id"], "1")
        self.assertEqual(rows[0]["points"], 24)

    def test_nba_stats_gamelog_preserves_recent_start_position(self):
        from nba.player_props import parse_nba_stats_gamelog
        payload = {"resultSets": [{
            "name": "PlayerGameLog",
            "headers": ["Game_ID", "GAME_DATE", "MATCHUP", "TEAM_ABBREVIATION", "START_POSITION", "MIN", "PTS", "REB", "AST"],
            "rowSet": [
                ["1", "DEC 12, 2026", "ATL vs. BOS", "ATL", "G", "34:00", 24, 6, 5],
                ["2", "DEC 10, 2026", "ATL @ MIA", "ATL", "", "22:00", 10, 3, 2],
            ],
        }]}
        rows = parse_nba_stats_gamelog(payload, date(2026, 12, 13), "ATL")
        # Parser returns chronological order (oldest first), so the most
        # recent Dec 12 start is the final row.
        self.assertFalse(rows[0]["started"])
        self.assertTrue(rows[-1]["started"])
        self.assertTrue(rows[-1]["start_status_available"])
        self.assertEqual(sum(bool(row["started"]) for row in rows), 1)


    def test_out_status_is_case_insensitive_and_hard_excluded(self):
        from nba.player_props import _is_out_status
        self.assertTrue(_is_out_status("Out"))
        self.assertTrue(_is_out_status("OUT"))
        self.assertTrue(_is_out_status(" out "))
        self.assertFalse(_is_out_status("Doubtful"))
        self.assertFalse(_is_out_status("Questionable"))
        self.assertFalse(_is_out_status("Available"))

    def test_projector_excludes_out_even_when_status_is_lowercase(self):
        player = {"id": "1", "name": "Unavailable Player", "position": "G"}
        games = [{"minutes": 30, "points": 20, "rebounds": 5, "assists": 6} for _ in range(8)]
        self.assertIsNone(project_player(player, games, "out"))

    def test_roster_validated_espn_fallback_excludes_model_reference_props_and_excludes_injured(self):
        from unittest.mock import patch
        from nba.player_props import build_provisional_matchup_projections
        injury = {
            "source": "NBA official injury report",
            "player_statuses_verified": False,
            "report_url": "https://official.nba.com/report.pdf",
            "team_submission": {"BOS": "SUBMITTED", "ATL": "SUBMITTED"},
            "player_statuses": [],
            "warnings": ["official rows not structurally verified"],
        }
        rosters = {
            "BOS": [
                {"id": "1001", "name": "Boston Active", "active": True},
                {"id": "1002", "name": "Boston Questionable", "active": True},
            ],
            "ATL": [
                {"id": "2001", "name": "Atlanta Active", "active": True},
                {"id": "2002", "name": "Atlanta Out", "active": True},
            ],
        }
        fallback = {
            "source": "ESPN public injury feed (third-party fallback; not the official NBA report)",
            "report_url": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries",
            "player_statuses": [
                {"team": "BOS", "player": "Boston Questionable", "status": "Questionable"},
                {"team": "ATL", "player": "Atlanta Out", "status": "Out"},
            ],
            "warnings": [],
        }
        games = [
            {"date": f"2026-12-{i:02d}", "minutes": 30, "points": 20 + i % 3,
             "rebounds": 5, "assists": 4, "threes": 2, "steals": 1, "blocks": 1}
            for i in range(1, 11)
        ]
        with (
            patch("nba.player_props.fetch_official_injuries", return_value=injury),
            patch("nba.player_props.fetch_projection_roster", side_effect=lambda team, season=2027: rosters[team]),
            patch("nba.injuries._espn_injury_fallback", return_value=fallback),
            patch("nba.player_props.fetch_player_gamelog", return_value=games),
        ):
            result = build_provisional_matchup_projections("BOS", "ATL", date(2026, 12, 16), trials=2000)
        self.assertFalse(result["bet_eligible"])
        self.assertEqual([p["player"] for p in result["teams"]["BOS"]], ["Boston Active"])
        self.assertEqual([p["player"] for p in result["teams"]["ATL"]], ["Atlanta Active"])
        # Model-reference lines can be displayed in player projections but
        # must never be promoted into the 85% sportsbook shortlist.
        self.assertEqual(result["top_provisional_props_by_team"]["BOS"], [])
        self.assertEqual(result["top_provisional_props_by_team"]["ATL"], [])


    def test_research_projection_roster_uses_exact_team_espn_fallback_for_research(self):
        from unittest.mock import patch
        from nba.player_props import fetch_research_projection_roster
        roster = [{
            "id": str(i), "name": f"Boston Player {i}", "position": "G",
            "active": True, "team_code": "BOS",
            "roster_source": "ESPN team roster (team identity verified)",
            "gamelog_provider": "ESPN",
        } for i in range(12)]
        with (
            patch("nba.player_props.fetch_projection_roster",
                  side_effect=RuntimeError("NBA Stats unavailable")),
            patch("nba.player_props._fetch_espn_roster", return_value=roster) as espn,
        ):
            result = fetch_research_projection_roster("BOS", 2027)
        self.assertEqual(len(result), 12)
        self.assertTrue(all("research-only fallback" in p["roster_source"] for p in result))
        espn.assert_called_once_with("BOS", 2027)

    def test_provisional_projection_continues_when_injury_feed_is_unavailable(self):
        from unittest.mock import patch
        from nba.player_props import build_provisional_matchup_projections
        rosters = {
            "BOS": [{"id": "1", "name": "Boston Player", "position": "G", "active": True,
                     "team_code": "BOS", "gamelog_provider": "ESPN"}],
            "ATL": [{"id": "2", "name": "Atlanta Player", "position": "G", "active": True,
                     "team_code": "ATL", "gamelog_provider": "ESPN"}],
        }
        games = [
            {"date": f"2026-11-{i:02d}", "minutes": 30, "points": 20, "rebounds": 5,
             "assists": 4, "threes": 2, "steals": 1, "blocks": 1, "turnovers": 2}
            for i in range(1, 11)
        ]
        with (
            patch("nba.player_props.fetch_official_injuries",
                  side_effect=RuntimeError("official injury PDF unavailable")),
            patch("nba.player_props.fetch_research_projection_roster",
                  side_effect=lambda team, season=2027: rosters[team]),
            patch("nba.player_props.fetch_player_gamelog", return_value=games),
        ):
            result = build_provisional_matchup_projections(
                "ATL", "BOS", date(2026, 12, 8), trials=2000
            )
        self.assertEqual(len(result["teams"]["ATL"]), 1)
        self.assertEqual(len(result["teams"]["BOS"]), 1)
        self.assertFalse(result["bet_eligible"])
        self.assertTrue(all(p["availability"] == "not confirmed; check official report and lineup"
                            for team in result["teams"].values() for p in team))
        self.assertTrue(any("availability unknown" in warning for warning in result["warnings"]))

    def test_research_projection_roster_does_not_fallback_to_wrong_team_espn(self):
        from unittest.mock import patch
        from nba.player_props import fetch_research_projection_roster
        roster = [{
            "id": str(i), "name": f"Other Team Player {i}", "team_code": "NY",
            "roster_source": "ESPN team roster (team identity verified)",
            "gamelog_provider": "ESPN",
        } for i in range(12)]
        with (
            patch("nba.player_props.fetch_projection_roster",
                  side_effect=RuntimeError("NBA Stats unavailable")),
            patch("nba.player_props._fetch_espn_roster", return_value=roster) as espn,
        ):
            with self.assertRaisesRegex(RuntimeError, "exact-team/uniqueness checks"):
                fetch_research_projection_roster("BOS", 2027)
        espn.assert_called_once_with("BOS", 2027)



if __name__ == "__main__":
    unittest.main()
