import unittest
from datetime import datetime, timezone, timedelta

from betting_engine.availability_impact import (
    calculate_game_adjustments,
    validate_availability_payload,
)


class AvailabilityImpactTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 27, 18, 0, tzinfo=timezone.utc)
        self.payload = {
            "sport": "NBA",
            "source": "calibrated player impact model v1",
            "as_of": (self.now - timedelta(minutes=15)).isoformat(),
            "teams": {
                "BOS": [{
                    "player": "Starter A", "status": "OUT",
                    "projected_workload_share": 1.0,
                    "offense_points_above_replacement": 4.0,
                    "defense_points_above_replacement": 1.0,
                }],
                "NYK": [{
                    "player": "Starter B", "status": "QUESTIONABLE",
                    "absence_probability": 0.5,
                    "projected_workload_share": 0.8,
                    "offense_points_above_replacement": 2.0,
                    "defense_points_above_replacement": 3.0,
                }],
            },
        }

    def test_out_and_questionable_players_change_both_team_scores(self):
        result = calculate_game_adjustments(
            self.payload, "BOS", "NYK", now=self.now
        )
        self.assertAlmostEqual(result["home_points_delta"], -4.0 + 1.2)
        self.assertAlmostEqual(result["away_points_delta"], -0.8 + 1.0)

    def test_separate_offensive_and_defensive_workloads_are_applied(self):
        player = self.payload["teams"]["NYK"][0]
        player["projected_offensive_workload_share"] = 0.25
        player["projected_defensive_workload_share"] = 0.9
        result = calculate_game_adjustments(self.payload, "BOS", "NYK", now=self.now)
        nyk = result["team_breakdown"]["NYK"]["players"][0]
        self.assertAlmostEqual(nyk["expected_offense_loss"], 0.25)
        self.assertAlmostEqual(nyk["expected_defense_loss"], 1.35)
        self.assertAlmostEqual(result["home_points_delta"], -4.0 + 1.35)
        self.assertAlmostEqual(result["away_points_delta"], -0.25 + 1.0)

    def test_separate_workload_shares_must_be_bounded(self):
        self.payload["teams"]["NYK"][0]["projected_defensive_workload_share"] = 1.01
        with self.assertRaisesRegex(ValueError, "projected_defensive_workload_share"):
            validate_availability_payload(self.payload, "BOS", "NYK", now=self.now)

    def test_available_player_has_no_absence_adjustment(self):
        self.payload["teams"]["BOS"][0]["status"] = "AVAILABLE"
        result = calculate_game_adjustments(self.payload, "BOS", "NYK", now=self.now)
        self.assertEqual(result["team_breakdown"]["BOS"]["offensive_points_lost"], 0)

    def test_questionable_requires_explicit_absence_probability(self):
        del self.payload["teams"]["NYK"][0]["absence_probability"]
        with self.assertRaisesRegex(ValueError, "absence_probability"):
            validate_availability_payload(self.payload, "BOS", "NYK", now=self.now)

    def test_stale_data_is_rejected(self):
        self.payload["as_of"] = (self.now - timedelta(hours=13)).isoformat()
        with self.assertRaisesRegex(ValueError, "stale"):
            validate_availability_payload(self.payload, "BOS", "NYK", now=self.now)

    def test_wrong_matchup_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "both exact matchup teams"):
            calculate_game_adjustments(self.payload, "MIA", "NYK", now=self.now)

    def test_duplicate_player_is_rejected(self):
        self.payload["teams"]["BOS"].append(dict(self.payload["teams"]["BOS"][0]))
        with self.assertRaisesRegex(ValueError, "duplicate"):
            validate_availability_payload(self.payload, "BOS", "NYK", now=self.now)

    def test_unbounded_impact_is_rejected(self):
        self.payload["teams"]["BOS"][0]["offense_points_above_replacement"] = 99
        with self.assertRaisesRegex(ValueError, "impact values"):
            validate_availability_payload(self.payload, "BOS", "NYK", now=self.now)


if __name__ == "__main__":
    unittest.main()
