import unittest

from nba.historical_feature_quality import FEATURES, audit_payload


class HistoricalFeatureQualityTests(unittest.TestCase):
    def test_coverage_requires_finite_values_and_minimum_sample(self):
        payload = {
            "status": "ready",
            "as_of": "2027-01-01",
            "source": "local public historical CSV files",
            "teams": {
                "BOS": {
                    "last_20": {"games": 12, "pace_est": 99.1, "off_rating": 115, "def_rating": 108},
                    "home": {"games": 6, "off_rating": 116, "def_rating": 107},
                    "away": {"games": 4, "off_rating": 114, "def_rating": 109},
                    "all": {"games": 12, "three_pa_rate": .45, "fg3_pct": .37,
                            "opp_three_pa_rate": .40, "opp_fg3_pct": .36, "score_sd": 11.2},
                },
                "NYK": {
                    "last_20": {"games": 8, "pace_est": 98.0, "off_rating": 112, "def_rating": 109},
                    "home": {"games": 4, "off_rating": 113, "def_rating": 110},
                    "away": {"games": 8, "off_rating": 111, "def_rating": 108},
                    "all": {"games": 8, "three_pa_rate": None, "fg3_pct": float("nan"),
                            "opp_three_pa_rate": None, "opp_fg3_pct": None, "score_sd": None},
                },
            },
        }
        report = audit_payload(payload)
        self.assertEqual(report["team_count"], 2)
        self.assertEqual(report["coverage"]["recent_pace"]["covered_teams"], 1)
        self.assertEqual(report["coverage"]["recent_pace"]["thin_sample_teams"], 1)
        self.assertEqual(report["coverage"]["home_off_rating"]["covered_teams"], 1)
        self.assertEqual(report["coverage"]["road_off_rating"]["covered_teams"], 1)
        self.assertEqual(report["coverage"]["fg3_pct"]["covered_teams"], 1)
        self.assertEqual(report["coverage"]["score_sd"]["covered_teams"], 1)
        self.assertEqual(report["coverage"]["recent_pace"]["status"], "partial")
        self.assertIn("does not alter simulator inputs", report["limitations"][1])

    def test_boolean_metrics_and_sample_counts_are_not_observations(self):
        payload = {
            "status": "ready",
            "teams": {
                "BOS": {
                    "last_20": {"games": 20, "pace_est": True, "off_rating": 110, "def_rating": 108},
                    "home": {"games": 8, "off_rating": 112, "def_rating": 109},
                    "away": {"games": 8, "off_rating": 111, "def_rating": 108},
                    "all": {"games": 20, "three_pa_rate": .45, "fg3_pct": .37,
                            "opp_three_pa_rate": .40, "opp_fg3_pct": .36, "score_sd": 11.2},
                },
                "NYK": {
                    "last_20": {"games": True, "pace_est": 99.0, "off_rating": 111, "def_rating": 109},
                    "home": {"games": 8, "off_rating": 113, "def_rating": 110},
                    "away": {"games": 8, "off_rating": 111, "def_rating": 108},
                    "all": {"games": 20, "three_pa_rate": .44, "fg3_pct": .36,
                            "opp_three_pa_rate": .41, "opp_fg3_pct": .35, "score_sd": 10.8},
                },
            },
        }
        report = audit_payload(payload)
        self.assertEqual(report["coverage"]["recent_pace"]["covered_teams"], 0)
        self.assertEqual(report["coverage"]["recent_pace"]["thin_sample_teams"], 0)
        self.assertEqual(report["coverage"]["recent_off_rating"]["covered_teams"], 1)

    def test_fractional_and_negative_sample_counts_are_rejected(self):
        payload = {
            "status": "ready",
            "teams": {
                "BOS": {
                    "last_20": {"games": 10.9, "pace_est": 99.0},
                    "home": {"games": -1, "off_rating": 115},
                },
                "NYK": {
                    "last_20": {"games": -2, "pace_est": 98.0},
                    "home": {"games": 5.5, "off_rating": 112},
                },
            },
        }
        report = audit_payload(payload)
        self.assertEqual(report["coverage"]["recent_pace"]["covered_teams"], 0)
        self.assertEqual(report["coverage"]["recent_pace"]["thin_sample_teams"], 0)
        self.assertEqual(report["coverage"]["home_off_rating"]["covered_teams"], 0)
        self.assertEqual(report["coverage"]["home_off_rating"]["thin_sample_teams"], 0)

    def test_empty_historical_data_reports_unavailable_without_fabricating(self):
        report = audit_payload({"status": "no_historical_team_data", "teams": {}})
        self.assertEqual(report["team_count"], 0)
        self.assertEqual(report["features_with_observations"], 0)
        self.assertEqual(report["fully_covered_features"], 0)
        self.assertTrue(all(item["status"] == "unavailable" for item in report["coverage"].values()))

    def test_rejects_invalid_root_and_teams(self):
        with self.assertRaisesRegex(ValueError, "root must be a JSON object"):
            audit_payload([])
        with self.assertRaisesRegex(ValueError, "teams must be an object"):
            audit_payload({"teams": []})


if __name__ == "__main__":
    unittest.main()
