import unittest
from player_prop_simulator import project_player_stats, simulate_player_prop, project_from_recent_player_data

class TestPlayerPropSimulator(unittest.TestCase):
    def setUp(self):
        self.wr = {'name':'Test WR','team':'BUF','position':'WR','status':'active','starter':True}
        self.workload = {'projected_snaps':65,'projected_routes':40,'projected_targets':9,'projected_carries':0,'red_zone_opportunities':3}

    def test_receiver_projection(self):
        result = project_player_stats(self.wr,self.workload,{'catch_rate':0.7,'yards_per_reception':12.0})
        self.assertEqual(result['projected_stats']['receptions'],6.3)
        self.assertEqual(result['projected_stats']['receiving_yards'],75.6)

    def test_explicit_provisional_candidate_can_be_projected_without_confirmation(self):
        player = dict(self.wr, status="questionable", starter=False,
                      projection_only=True,
                      projection_status="PROVISIONAL — QUESTIONABLE — NOT CONFIRMED ACTIVE")
        result = project_player_stats(player, self.workload,
                                      {"catch_rate": 0.7, "yards_per_reception": 12})
        self.assertEqual(result["projected_stats"]["receiving_yards"], 75.6)

    def test_questionable_player_blocked(self):
        player=dict(self.wr,status='questionable')
        with self.assertRaises(ValueError):
            project_player_stats(player,self.workload,{'catch_rate':0.7,'yards_per_reception':12})

    def test_prop_reproducible_and_probabilities_sum(self):
        p=project_player_stats(self.wr,self.workload,{'catch_rate':0.7,'yards_per_reception':12})
        a=simulate_player_prop(p,'receiving_yards',70.5,trials=5000,seed=71)
        b=simulate_player_prop(p,'receiving_yards',70.5,trials=5000,seed=71)
        self.assertEqual(a,b)
        self.assertAlmostEqual(a['over_probability']+a['under_probability']+a['push_probability'],100.0,places=2)


    def test_recent_usage_row_creates_prop_projection(self):
        row = {
            "name":"Test Receiver","team":"BUF","position":"WR",
            "status":"active","starter":True,"games":4,
            "targets_per_game":8.5,"receptions_per_game":6.0,
            "receiving_yards_per_game":74.0,"receiving_tds_per_game":0.5,
            "offense_snaps_per_game":52.0,"offense_snap_pct_avg":78.0,
        }
        result = project_from_recent_player_data(row)
        self.assertEqual(result["projected_stats"]["receiving_yards"],74.0)
        self.assertEqual(result["projected_stats"]["targets"],8.5)

    def test_yardage_uses_nonnegative_moment_matched_lognormal(self):
        projection = project_player_stats(
            self.wr, self.workload,
            {"catch_rate": 0.7, "yards_per_reception": 12.0},
        )
        result = simulate_player_prop(
            projection, "receiving_yards", 70.5, trials=50000, seed=101
        )
        self.assertEqual(result["distribution"], "lognormal")
        self.assertGreaterEqual(result["p05"], 0)
        self.assertAlmostEqual(result["simulated_mean"], 75.6, delta=1.0)

    def test_empirical_overdispersion_uses_negative_binomial_for_counts(self):
        projection = {
            "player": "Test RB",
            "projected_stats": {"carries": 15.0, "carries_stddev": 6.0},
        }
        result = simulate_player_prop(
            projection, "carries", 14.5, trials=50000, seed=202
        )
        self.assertEqual(result["distribution"], "negative_binomial")
        self.assertEqual(result["dispersion_source"], "empirical player-game standard deviation")
        self.assertAlmostEqual(result["simulated_mean"], 15.0, delta=0.25)

    def test_count_stat_uses_poisson_when_variance_is_not_overdispersed(self):
        projection = {"player": "Test QB", "projected_stats": {"completions": 24.0}}
        result = simulate_player_prop(
            projection, "completions", 23.5, trials=50000, seed=303
        )
        self.assertEqual(result["distribution"], "poisson")
        self.assertAlmostEqual(result["simulated_mean"], 24.0, delta=0.25)

    def test_empirical_dispersion_changes_tail_probability(self):
        projection = {"player": "Test WR", "projected_stats": {"receiving_yards": 80.0}}
        narrow = simulate_player_prop(
            projection, "receiving_yards", 100.0, trials=50000, seed=404,
            standard_deviation=10.0,
        )
        wide = simulate_player_prop(
            projection, "receiving_yards", 100.0, trials=50000, seed=404,
            standard_deviation=35.0,
        )
        self.assertNotEqual(narrow["over_probability"], wide["over_probability"])
        self.assertGreater(wide["p95"], narrow["p95"])

if __name__ == '__main__':
    unittest.main()
