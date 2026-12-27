import unittest

from nba.usage_redistribution import derive_vacated_usage_multipliers


class NBAUsageRedistributionTests(unittest.TestCase):
    def test_out_usage_is_redistributed_conservatively_to_active_players(self):
        players = [{"name": "Unavailable Star"}, {"name": "Active Guard"}]
        logs = {
            "unavailable star": [
                {"minutes": 36, "fga": 20, "fta": 8, "turnovers": 4}
            ],
            "active guard": [
                {"minutes": 30, "fga": 12, "fta": 4, "turnovers": 2}
            ],
        }
        result = derive_vacated_usage_multipliers(
            players, logs, out_player_names={"Unavailable Star"},
            projected_minutes={"active guard": 30},
        )
        self.assertGreater(result["active guard"]["points"], 1.0)
        self.assertEqual(result["active guard"]["points"], result["active guard"]["assists"])
        self.assertLessEqual(result["active guard"]["points"], 1.2)

    def test_no_out_or_missing_usage_means_no_boost(self):
        players = [{"name": "Active Guard"}]
        logs = {"active guard": [{"minutes": 30, "points": 20}]}
        self.assertEqual(
            derive_vacated_usage_multipliers(
                players, logs, out_player_names=set(),
                projected_minutes={"active guard": 30},
            ),
            {},
        )

    def test_missing_out_usage_does_not_invent_redistribution(self):
        players = [{"name": "Unavailable Star"}, {"name": "Active Guard"}]
        logs = {"active guard": [
            {"minutes": 30, "fga": 12, "fta": 4, "turnovers": 2}
        ]}
        self.assertEqual(
            derive_vacated_usage_multipliers(
                players, logs, out_player_names={"Unavailable Star"},
                projected_minutes={"active guard": 30},
            ),
            {},
        )

    def test_rejects_unsafe_configuration(self):
        with self.assertRaises(ValueError):
            derive_vacated_usage_multipliers(
                [], {}, out_player_names=set(), projected_minutes={},
                redistribution_fraction=1.5,
            )


if __name__ == "__main__":
    unittest.main()
