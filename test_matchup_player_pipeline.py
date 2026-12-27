import unittest
import json
import tempfile
from pathlib import Path
from datetime import datetime, timezone
from game_day_confirmations import validate_confirmation_file, confirmed_player_copy
from matchup_player_pipeline import analyze_matchup, load_prop_lines, summarize_pregame_qb_context


class TestGameDayConfirmations(unittest.TestCase):
    def setUp(self):
        self.data = {
            "source": "official team inactive report",
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "players": [{"name": "Example Receiver", "team": "BUF",
                         "status": "active", "starter": True}],
        }

    def test_fresh_active_starter_is_confirmed(self):
        confirmations = validate_confirmation_file(self.data)
        player = {"name": "Example Receiver", "team": "BUF",
                  "status": "unknown", "starter": False}
        confirmed = confirmed_player_copy(player, confirmations)
        self.assertTrue(confirmed["starter"])
        self.assertEqual(confirmed["status"], "active")

    def test_inactive_player_is_not_confirmed(self):
        self.data["players"][0]["status"] = "inactive"
        confirmations = validate_confirmation_file(self.data)
        player = {"name": "Example Receiver", "team": "BUF"}
        self.assertIsNone(confirmed_player_copy(player, confirmations))

    def test_stale_confirmation_rejected(self):
        self.data["checked_at_utc"] = "2020-01-01T00:00:00+00:00"
        with self.assertRaises(ValueError):
            validate_confirmation_file(self.data)

    def test_missing_source_rejected(self):
        del self.data["source"]
        with self.assertRaises(ValueError):
            validate_confirmation_file(self.data)


class TestMatchupPlayerPipeline(unittest.TestCase):
    def setUp(self):
        self.pool = {
            "source": "test-fixture",
            "retrieved_at_utc": datetime.now(timezone.utc).isoformat(),
            "season": 2026, "last_n_weeks": 5,
            "players": [{
                "name": "Example Receiver", "team": "BUF", "position": "WR",
                "status": "active", "starter": True, "games": 5,
                "targets_per_game": 8.0, "receptions_per_game": 6.0,
                "receiving_yards_per_game": 72.0, "receiving_tds_per_game": 0.4,
                "offense_snaps_per_game": 55.0, "offense_snap_pct_avg": 80.0,
            }]
        }
        self.confirmations = {
            ("BUF", "example receiver"): {
                "status": "active", "starter": True, "note": "official inactive report"
            }
        }

    def test_prop_line_file_requires_fresh_source_timestamp(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "lines.json"
            payload = {
                "source":"Example Sportsbook",
                "checked_at_utc":datetime.now(timezone.utc).isoformat(),
                "props":{"BUF:Example Receiver:receiving_yards":{
                    "line":69.5,"over_odds":-110,"under_odds":-110
                }}
            }
            path.write_text(json.dumps(payload),encoding="utf-8")
            props, metadata = load_prop_lines(path)
            self.assertEqual(props["BUF:Example Receiver:receiving_yards"]["line"],69.5)
            self.assertEqual(metadata["source"],"Example Sportsbook")

    def test_unconfirmed_players_are_blocked_by_default(self):
        report = analyze_matchup("BUF", "MIA", self.pool)
        self.assertEqual(report["eligible_players"], 0)
        self.assertEqual(len(report["blocked_players"]), 1)

    def test_unconfirmed_active_top_two_depth_chart_player_still_gets_projection(self):
        pool = dict(self.pool)
        pool["players"] = [dict(self.pool["players"][0], roster_status="act",
                                depth_order=1, injury_status="active")]
        report = analyze_matchup("BUF", "MIA", pool)
        self.assertEqual(report["eligible_players"], 1)
        self.assertEqual(report["confirmed_players"], 0)
        player = report["players"][0]
        self.assertIn("PROVISIONAL", player["projection_status"])
        self.assertTrue(any(prop.get("opponent_adjusted_projection") is not None
                            for prop in player["props"]))

    def test_officially_out_teammate_usage_adjusts_only_confirmed_active_receiver(self):
        pool = dict(self.pool)
        pool["players"] = [
            dict(self.pool["players"][0], targets_per_game=8.0),
            {
                "name": "Unavailable Receiver", "team": "BUF", "position": "WR",
                "status": "out", "injury_status": "out", "roster_status": "act",
                "depth_order": 1, "games": 5, "targets_per_game": 8.0,
                "receptions_per_game": 5.0, "receiving_yards_per_game": 60.0,
                "receiving_tds_per_game": 0.3,
            },
        ]
        report = analyze_matchup(
            "BUF", "MIA", pool, trials=1000, confirmations=self.confirmations
        )
        receiver = report["players"][0]
        self.assertTrue(receiver["teammate_absence_workload_scenario"]["applied"])
        self.assertGreater(
            receiver["props"][2]["opponent_adjusted_projection"], 72.0
        )
        self.assertEqual(
            receiver["teammate_absence_workload_scenario"]["status"],
            "EXPERIMENTAL_RESEARCH_SCENARIO_NOT_CALIBRATED",
        )

    def test_stale_player_pool_skips_teammate_absence_adjustment(self):
        pool = dict(self.pool)
        pool["retrieved_at_utc"] = "2020-01-01T00:00:00+00:00"
        pool["players"] = [
            dict(self.pool["players"][0], roster_status="act", depth_order=1,
                 injury_status="active"),
            {
                "name": "Unavailable Receiver", "team": "BUF", "position": "WR",
                "injury_status": "out", "games": 5, "targets_per_game": 8.0,
            },
        ]
        confirmations = dict(self.confirmations)
        report = analyze_matchup(
            "BUF", "MIA", pool, trials=1000, confirmations=confirmations
        )
        self.assertEqual(report["teammate_absence_workload_scenarios"], {})
        self.assertTrue(any("stale or invalid" in warning for warning in report["warnings"]))

    def test_confirmed_player_gets_recent_baseline(self):
        report = analyze_matchup("BUF", "MIA", self.pool,
                                 trials=5000, confirmations=self.confirmations)
        self.assertEqual(report["eligible_players"], 1)
        self.assertEqual(report["players"][0]["props"][2]["opponent_adjusted_projection"], 72.0)
        self.assertEqual(
            report["players"][0]["offensive_epa_value_context"]["status"],
            "UNAVAILABLE_OR_INSUFFICIENT_EPA_DATA",
        )

    def test_priced_prop_runs_reproducible_trial_set(self):
        lines = {"BUF:Example Receiver:receiving_yards": 69.5}
        a = analyze_matchup("BUF", "MIA", self.pool, lines, 5000, 77, self.confirmations)
        b = analyze_matchup("BUF", "MIA", self.pool, lines, 5000, 77, self.confirmations)
        sim = a["players"][0]["props"][2]["simulation"]
        self.assertEqual(sim, b["players"][0]["props"][2]["simulation"])
        self.assertEqual(sim["trials"], 5000)
        self.assertAlmostEqual(sim["over_probability"] + sim["under_probability"]
                               + sim["push_probability"], 100.0, places=2)

    def test_recent_player_baseline_is_adjusted_for_opponent_defense(self):
        team_records = [
            {"team":"BUF","defense":{"passing":{"yards_per_game":200},"rushing":{"yards_per_game":100}}},
            {"team":"MIA","defense":{"passing":{"yards_per_game":250},"rushing":{"yards_per_game":150}}},
        ]
        report = analyze_matchup("BUF", "MIA", self.pool, trials=1000,
                                 confirmations=self.confirmations,
                                 team_records=team_records)
        projection = report["players"][0]
        self.assertGreater(projection["props"][2]["opponent_adjusted_projection"], 72.0)
        self.assertTrue(projection["opponent_adjustment"]["applied"])
        self.assertEqual(projection["opponent_adjustment"]["opponent"], "MIA")

    def test_qb_passing_yards_uses_completions_times_opponent_yards_per_completion(self):
        pool = dict(self.pool)
        pool["players"] = list(self.pool["players"]) + [{
            "name":"Example QB","team":"BUF","position":"QB","status":"active",
            "starter":True,"games":5,"completions_per_game":25.0,
            "passing_yards_per_game":220.0,"passing_attempts_per_game":36.0,
            "passing_tds_per_game":1.5,"interceptions_per_game":0.5,
            "rushing_yards_per_game":12.0,"carries_per_game":2.0,
        }]
        confirmations = dict(self.confirmations)
        confirmations[("BUF","example qb")] = {
            "status":"active","starter":True,"note":"official team starter report"
        }
        team_records = [
            {"team":"BUF","defense":{"passing":{"yards_per_game":200,"completions_per_game":20},"rushing":{"yards_per_game":100}}},
            {"team":"MIA","defense":{"passing":{"yards_per_game":250,"completions_per_game":20},"rushing":{"yards_per_game":150}}},
        ]
        report = analyze_matchup("BUF","MIA",pool,trials=1000,
                                 confirmations=confirmations,team_records=team_records)
        qb = next(player for player in report["players"] if player["position"] == "QB")
        self.assertEqual(qb["props"][0]["opponent_adjusted_projection"],266.25)
        self.assertEqual(qb["opponent_adjustment"]["qb_completions_times_opponent_yards_per_completion"],312.5)

    def test_player_prop_market_comparison_removes_vig_and_reports_ev(self):
        lines = {"BUF:Example Receiver:receiving_yards": {
            "line": 69.5, "over_odds": -110, "under_odds": -110
        }}
        report = analyze_matchup("BUF", "MIA", self.pool, lines, 5000, 77,
                                 self.confirmations)
        market = report["players"][0]["props"][2]["market_comparison"]
        self.assertAlmostEqual(market["vig_free_over_probability"], 50.0, places=2)
        self.assertIn("over_expected_value_per_100", market)
        self.assertIn("under_edge_percentage_points", market)

    def test_missing_recent_history_skips_only_that_player(self):
        pool = dict(self.pool)
        valid = dict(self.pool["players"][0])
        missing = dict(valid, name="Newly Promoted Receiver", games=0,
                       targets_per_game=0, receptions_per_game=0,
                       receiving_yards_per_game=0, receiving_tds_per_game=0)
        pool["players"] = [missing, valid]
        confirmations = dict(self.confirmations)
        confirmations[("BUF", "newly promoted receiver")] = {
            "status": "active", "starter": True,
            "note": "official inactive report"
        }
        report = analyze_matchup("BUF", "MIA", pool, trials=1000,
                                 confirmations=confirmations)
        self.assertEqual(report["eligible_players"], 1)
        self.assertEqual(len(report["players"]), 1)
        self.assertEqual(report["players"][0]["player"], "Example Receiver")
        self.assertEqual(len(report["projection_failures"]), 1)
        self.assertEqual(report["projection_failures"][0]["player"],
                         "Newly Promoted Receiver")
        self.assertIn("Newly Promoted Receiver",
                      report["blocked_players"][0]["player"])
        self.assertIn("1 player(s) were skipped individually",
                      " ".join(report["warnings"]))

    def test_invalid_same_team_matchup_rejected(self):
        with self.assertRaises(ValueError):
            analyze_matchup("BUF", "BUF", self.pool, confirmations=self.confirmations)


    def test_pregame_qb_context_is_preserved_as_availability_only(self):
        context = {
            "home": "BUF", "away": "MIA", "team_simulation_ready": True,
            "teams": {
                "BUF": {
                    "projected_qb1": "Home QB",
                    "projected_qb1_available_in_feed": True,
                    "official_starting_quarterback_confirmed": False,
                    "quarterback_confirmation_source": None,
                },
                "MIA": {
                    "projected_qb1": "Away QB",
                    "projected_qb1_available_in_feed": True,
                    "official_starting_quarterback_confirmed": True,
                    "quarterback_confirmation_source": "https://team.example/qb",
                },
            },
        }
        summary = summarize_pregame_qb_context(context, "BUF", "MIA")
        self.assertEqual(summary["status"],
                         "availability context only; no player or scoring adjustment applied")
        self.assertTrue(summary["team_simulation_ready"])
        self.assertEqual(summary["teams"]["BUF"]["projected_qb1"], "Home QB")
        self.assertFalse(summary["teams"]["BUF"]["official_starting_quarterback_confirmed"])
        self.assertTrue(summary["teams"]["MIA"]["official_starting_quarterback_confirmed"])

    def test_pregame_qb_context_rejects_mismatched_or_incomplete_matchup(self):
        context = {
            "home": "BUF", "away": "MIA",
            "teams": {"BUF": {"projected_qb1": "Home QB"}},
        }
        with self.assertRaisesRegex(ValueError, "does not match"):
            summarize_pregame_qb_context(context, "KC", "MIA")
        with self.assertRaisesRegex(ValueError, "both matchup teams"):
            summarize_pregame_qb_context(context, "BUF", "MIA")


if __name__ == "__main__":
    unittest.main()
