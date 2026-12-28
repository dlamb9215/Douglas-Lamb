import unittest

from nfl_offensive_value import estimate_offensive_epa_above_replacement


class NFLOffensiveValueTests(unittest.TestCase):
    def _players(self):
        rows = []
        for index, epa in enumerate((-0.2, -0.1, 0.0, 0.1, 0.2, 0.8)):
            rows.append({
                "name": f"Receiver {index}", "team": "BUF",
                "position": "WR", "games": 5,
                "offense_snaps_per_game": 40 + index,
                "receiving_epa_per_game": epa * (40 + index),
                "rushing_epa_per_game": 0.0,
                "epa_observations": 5, "epa_observations_by_field": {"receiving_epa":5,"rushing_epa":5},
            })
        return rows

    def test_estimates_shrunk_epa_above_positional_replacement(self):
        result = estimate_offensive_epa_above_replacement(self._players())
        estimate = result["players"]["BUF:receiver 5"]
        self.assertEqual(estimate["status"], "RESEARCH_ONLY_NOT_CALIBRATED")
        self.assertGreater(estimate["offensive_epa_above_replacement"], 0)
        self.assertFalse(result["bet_eligible"])

    def test_wr_value_uses_receiving_epa_not_rushing_epa(self):
        baseline = estimate_offensive_epa_above_replacement(self._players())
        altered = self._players()
        for player in altered:
            player["rushing_epa_per_game"] = 9999.0
            player["epa_observations_by_field"]["rushing_epa"] = 0
        changed = estimate_offensive_epa_above_replacement(altered)
        self.assertEqual(
            baseline["players"]["BUF:receiver 5"]["offensive_epa_above_replacement"],
            changed["players"]["BUF:receiver 5"]["offensive_epa_above_replacement"],
        )

    def test_insufficient_position_peers_fails_closed(self):
        result = estimate_offensive_epa_above_replacement(
            self._players()[:4], minimum_position_peers=5
        )
        self.assertEqual(
            result["players"]["BUF:receiver 0"]["status"],
            "UNAVAILABLE_INSUFFICIENT_POSITION_PEERS",
        )

    def test_missing_epa_observations_are_not_inferred(self):
        players = self._players()
        players[0]["epa_observations"] = 0
        players[0]["epa_observations_by_field"] = {"receiving_epa": 0, "rushing_epa": 0}
        result = estimate_offensive_epa_above_replacement(players)
        self.assertNotIn("BUF:receiver 0", result["players"])

    def test_invalid_projected_snaps_are_rejected_for_that_player(self):
        result = estimate_offensive_epa_above_replacement(
            self._players(),
            projected_snaps_by_player={"BUF:receiver 5": 150},
        )
        self.assertEqual(
            result["players"]["BUF:receiver 5"]["status"],
            "UNAVAILABLE_INVALID_PROJECTED_SNAPS",
        )

    def test_rejects_invalid_configuration(self):
        with self.assertRaises(ValueError):
            estimate_offensive_epa_above_replacement(self._players(), prior_snaps=-1)


if __name__ == "__main__":
    unittest.main()
