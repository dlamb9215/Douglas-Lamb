import unittest

from nfl_workload_redistribution import (
    apply_workload_multipliers,
    build_vacated_workload_multipliers,
)


class NFLWorkloadRedistributionTests(unittest.TestCase):
    def test_out_targets_and_carries_redistributed_only_to_confirmed_starters(self):
        pool = [
            {"name":"Out WR","team":"BUF","position":"WR","injury_status":"out","targets_per_game":8},
            {"name":"Active WR","team":"BUF","position":"WR","injury_status":"active","targets_per_game":6},
            {"name":"Out RB","team":"BUF","position":"RB","injury_status":"out","carries_per_game":10,"targets_per_game":2},
            {"name":"Active RB","team":"BUF","position":"RB","injury_status":"active","carries_per_game":8,"targets_per_game":2},
            {"name":"Unconfirmed WR","team":"BUF","position":"WR","injury_status":"active","targets_per_game":5},
        ]
        eligible = [
            {"name":"Active WR","team":"BUF","officially_confirmed_starter":True},
            {"name":"Active RB","team":"BUF","officially_confirmed_starter":True},
            {"name":"Unconfirmed WR","team":"BUF","officially_confirmed_starter":False},
        ]
        result = build_vacated_workload_multipliers(pool, eligible)
        self.assertGreater(result["BUF:active wr"]["target_multiplier"], 1)
        self.assertGreater(result["BUF:active rb"]["carry_multiplier"], 1)
        self.assertNotIn("unconfirmed wr", result)

    def test_caps_multipliers_and_does_not_invent_volume(self):
        pool = [
            {"name":"Out WR","team":"BUF","position":"WR","injury_status":"out","targets_per_game":20},
            {"name":"Active WR","team":"BUF","position":"WR","injury_status":"active","targets_per_game":1},
        ]
        eligible = [{"name":"Active WR","team":"BUF","officially_confirmed_starter":True}]
        result = build_vacated_workload_multipliers(pool, eligible, maximum_multiplier=1.15)
        self.assertEqual(result["BUF:active wr"]["target_multiplier"], 1.15)
        no_evidence = build_vacated_workload_multipliers(
            [{"name":"Out WR","team":"BUF","position":"WR","injury_status":"out"}],
            eligible,
        )
        self.assertEqual(no_evidence, {})

    def test_role_share_changes_player_specific_target_allocation(self):
        pool = [
            {"name":"Out WR","team":"BUF","position":"WR","injury_status":"out","targets_per_game":2},
            {"name":"High Snap WR","team":"BUF","position":"WR","injury_status":"active","targets_per_game":5,"offense_snap_pct_avg":90},
            {"name":"Low Snap WR","team":"BUF","position":"WR","injury_status":"active","targets_per_game":5,"offense_snap_pct_avg":30},
        ]
        eligible = [
            {"name":"High Snap WR","team":"BUF","officially_confirmed_starter":True},
            {"name":"Low Snap WR","team":"BUF","officially_confirmed_starter":True},
        ]
        result = build_vacated_workload_multipliers(pool, eligible)
        self.assertGreater(
            result["BUF:high snap wr"]["target_multiplier"],
            result["BUF:low snap wr"]["target_multiplier"],
        )
        self.assertEqual(result["BUF:high snap wr"]["role_weight_source"],
                         "recent offensive snap share")

    def test_applies_only_opportunity_linked_stats(self):
        projection = {"projected_stats":{
            "targets":8,"receptions":5,"receiving_yards":60,
            "receiving_tds":0.4,"carries":10,"rushing_yards":45,
            "passing_yards":250,
        }}
        result = apply_workload_multipliers(
            projection, {"target_multiplier":1.1,"carry_multiplier":1.2}
        )
        self.assertEqual(result["projected_stats"]["targets"], 8.8)
        self.assertEqual(result["projected_stats"]["rushing_yards"], 54)
        self.assertEqual(result["projected_stats"]["passing_yards"], 250)
        self.assertEqual(result["teammate_absence_workload_scenario"]["status"],
                         "EXPERIMENTAL_RESEARCH_SCENARIO_NOT_CALIBRATED")

    def test_rejects_invalid_configuration(self):
        with self.assertRaises(ValueError):
            build_vacated_workload_multipliers([], [], redistribution_fraction=1.2)


if __name__ == "__main__":
    unittest.main()
