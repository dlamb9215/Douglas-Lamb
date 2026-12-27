import unittest

from nfl_prop_report import render_report


class NflPropReportTests(unittest.TestCase):
    def test_strict_85_percent_filter_hides_lower_probability_props(self):
        report = {
            "matchup": {"home": "BUF", "away": "MIA"},
            "eligible_players": 1,
            "trials_per_priced_prop": 100000,
            "players": [{
                "player": "Example QB", "team": "BUF", "position": "QB",
                "projection_status": "PROVISIONAL",
                "props": [
                    {"stat": "passing_yards", "simulation": {
                        "line": 245.5, "projected_mean": 260.1,
                        "over_probability": 61.2, "under_probability": 38.1,
                        "push_probability": 0.7}},
                    {"stat": "completions", "simulation": {
                        "line": 22.5, "projected_mean": 26.0,
                        "over_probability": 87.4, "under_probability": 12.6,
                        "push_probability": 0.0},
                     "market_comparison": {"sportsbook": "DraftKings",
                                           "quoted_at_utc": "2026-12-20T16:00:00+00:00",
                                           "over_edge_percentage_points": 9.2,
                                           "under_edge_percentage_points": -9.9}},
                ],
            }],
            "blocked_players": [],
        }
        output = render_report(report)
        self.assertIn("Matchup: MIA at BUF", output)
        self.assertIn("Example QB COMPLETIONS OVER", output)
        self.assertIn("OVER 87.4%", output)
        self.assertNotIn("OVER 61.2%", output)
        self.assertNotIn("PASSING_YARDS line", output)
        self.assertIn("85%+ ONLY", output)

    def test_research_epa_and_workload_context_are_labeled_unqualified(self):
        report = {
            "matchup":{"home":"BUF","away":"MIA"},
            "players":[{
                "player":"Example WR","team":"BUF","position":"WR",
                "projection_status":"OFFICIALLY CONFIRMED ACTIVE STARTER",
                "offensive_epa_value_context":{
                    "status":"RESEARCH_ONLY_NOT_CALIBRATED",
                    "offensive_epa_above_replacement":1.25,
                    "projected_snaps":48,
                },
                "teammate_absence_workload_scenario":{
                    "applied":True,"target_multiplier":1.1,
                    "carry_multiplier":1.0,"role_weight_source":"recent offensive snap share",
                },
                "props":[],
            }],
        }
        output = render_report(report)
        self.assertIn("1.25 EPA above positional replacement", output)
        self.assertIn("NOT calibrated and not a team-score adjustment", output)
        self.assertIn("Experimental teammate-absence workload", output)
        self.assertIn("not calibrated", output)

    def test_below_threshold_candidates_are_not_displayed(self):
        report = {
            "matchup": {"home": "BUF", "away": "MIA"},
            "eligible_players": 2,
            "confirmed_players": 0,
            "players": [
                {"player": "Example QB", "team": "BUF", "projection_status": "PROVISIONAL",
                 "props": [{"stat": "passing_yards", "simulation": {
                     "line": 245.5, "projected_mean": 260.0,
                     "over_probability": 61.0, "under_probability": 39.0,
                     "push_probability": 0.0}}]},
                {"player": "Example WR", "team": "MIA", "projection_status": "PROVISIONAL",
                 "props": [{"stat": "receiving_yards", "simulation": {
                     "line": 65.5, "projected_mean": 75.0,
                     "over_probability": 62.0, "under_probability": 38.0,
                     "push_probability": 0.0}}]},
            ],
            "blocked_players": [],
        }
        output = render_report(report)
        self.assertIn("BUF — PLAYER PROPS AT 85%+ ONLY", output)
        self.assertIn("MIA — PLAYER PROPS AT 85%+ ONLY", output)
        self.assertNotIn("Example QB PASSING_YARDS", output)
        self.assertNotIn("Example WR RECEIVING_YARDS", output)
        self.assertIn("No player props reached the 85% threshold.", output)

    def test_unpriced_props_are_not_presented_as_qualifying_picks(self):
        report = {
            "matchup": {"home": "BUF", "away": "MIA"},
            "eligible_players": 1,
            "confirmed_players": 0,
            "players": [{
                "player": "Example WR", "team": "MIA", "position": "WR",
                "projection_status": "PROVISIONAL — TOP-TWO DEPTH CHART — NOT CONFIRMED ACTIVE",
                "props": [{"stat": "receiving_yards", "opponent_adjusted_projection": 74.2}],
            }],
            "blocked_players": [],
        }
        output = render_report(report)
        self.assertNotIn("RECEIVING_YARDS: projected 74.2", output)
        self.assertIn("No priced prop reached 85%.", output)
        self.assertIn("PROVISIONAL", output)

    def test_anytime_touchdown_section_shows_only_85_percent_plus(self):
        report = {
            "matchup": {"home": "BUF", "away": "MIA"},
            "players": [],
            "anytime_touchdown_85_plus": [
                {"player": "Example RB", "team": "BUF", "probability": 86.1,
                 "expected_rushing_receiving_tds": 1.97}
            ],
        }
        output = render_report(report)
        self.assertIn("ANYTIME TOUCHDOWN SCORERS — 85%+ ONLY", output)
        self.assertIn("Example RB (BUF) — 86.1%", output)

    def test_no_unpriced_prop_probability_is_invented(self):
        report = {
            "matchup": {"home": "BUF", "away": "MIA"},
            "eligible_players": 1,
            "players": [{
                "player": "Example WR", "team": "MIA", "position": "WR",
                "props": [{"stat": "receiving_yards", "opponent_adjusted_projection": 74.2}],
            }],
            "blocked_players": [{"player": "Unknown", "team": "BUF", "reason": "No confirmation"}],
        }
        output = render_report(report)
        self.assertIn("No player props reached the 85% threshold.", output)
        self.assertNotIn("OVER 60%", output)
        self.assertIn("BLOCKED PLAYERS", output)


if __name__ == "__main__":
    unittest.main()
