import unittest

from nfl_prop_report import render_report


class NflPropReportTests(unittest.TestCase):
    def test_renders_priced_over_under_and_market_edge(self):
        report = {
            "matchup": {"home": "BUF", "away": "MIA"},
            "eligible_players": 1,
            "trials_per_priced_prop": 100000,
            "players": [{
                "player": "Example QB", "team": "BUF", "position": "QB",
                "games_in_sample": 8,
                "recent_workload_baseline": {"snaps_per_game": 62, "targets_per_game": 0, "carries_per_game": 3},
                "props": [{
                    "stat": "passing_yards",
                    "simulation": {"line": 245.5, "projected_mean": 260.1,
                                   "over_probability": 61.2, "under_probability": 38.1,
                                   "push_probability": 0.7},
                    "market_comparison": {"sportsbook": "The Odds API / DraftKings",
                                          "quoted_at_utc": "2026-12-20T16:00:00+00:00",
                                          "vig_free_over_probability": 52.0,
                                          "vig_free_under_probability": 48.0,
                                          "over_edge_percentage_points": 9.2,
                                          "under_edge_percentage_points": -9.9,
                                          "over_expected_value_per_100": 12.3,
                                          "under_expected_value_per_100": -22.1},
                }],
            }],
            "blocked_players": [],
            "warnings": ["Calibration remains provisional."],
        }
        output = render_report(report)
        self.assertIn("Matchup: MIA at BUF", output)
        self.assertIn("OVER 61.2%", output)
        self.assertIn("Book: The Odds API / DraftKings", output)
        self.assertIn("edge O 9.2 pp", output)
        self.assertIn("Calibration remains provisional.", output)

    def test_top_four_priced_candidates_are_listed_per_team_and_remain_provisional(self):
        report = {
            "matchup": {"home": "BUF", "away": "MIA"},
            "eligible_players": 2,
            "confirmed_players": 0,
            "players": [
                {"player": "Example QB", "team": "BUF", "projection_status": "PROVISIONAL",
                 "props": [{"stat": "passing_yards", "simulation": {
                     "line": 245.5, "projected_mean": 260.0,
                     "over_probability": 61.0, "under_probability": 39.0,
                     "push_probability": 0.0},
                     "market_comparison": {"over_edge_percentage_points": 8.0,
                                           "under_edge_percentage_points": -8.0,
                                           "sportsbook": "Book", "quoted_at_utc": "now"}}]},
                {"player": "Example WR", "team": "MIA", "projection_status": "PROVISIONAL",
                 "props": [{"stat": "receiving_yards", "simulation": {
                     "line": 65.5, "projected_mean": 75.0,
                     "over_probability": 62.0, "under_probability": 38.0,
                     "push_probability": 0.0}}]},
            ],
            "blocked_players": [],
        }
        output = render_report(report)
        self.assertIn("BUF — TOP FOUR PRICED PROP CANDIDATES", output)
        self.assertIn("MIA — TOP FOUR PRICED PROP CANDIDATES", output)
        self.assertIn("Example QB PASSING_YARDS OVER", output)
        self.assertIn("Example WR RECEIVING_YARDS OVER", output)
        self.assertIn("PROVISIONAL", output)
        self.assertIn("NOT BET APPROVALS", output)

    def test_unpriced_props_show_numeric_projection_without_fake_probability(self):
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
        self.assertIn("RECEIVING_YARDS: projected 74.2", output)
        self.assertIn("PROVISIONAL", output)
        self.assertNotIn("OVER 60%", output)

    def test_never_invents_probabilities_for_unpriced_props(self):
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
        self.assertIn("No supplied sportsbook line", output)
        self.assertNotIn("OVER 60%", output)
        self.assertIn("BLOCKED PLAYERS", output)


if __name__ == "__main__":
    unittest.main()
