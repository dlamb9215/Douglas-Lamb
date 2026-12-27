import unittest
from nfl_player_data import build_player_pool


class TestNFLPlayerData(unittest.TestCase):
    def setUp(self):
        self.stats = [
            {"player_id":"P1","player_display_name":"Test Receiver","position":"WR",
             "recent_team":"BUF","season":"2026","week":"8","targets":"10",
             "receptions":"7","receiving_yards":"84","receiving_tds":"1","receiving_epa":"1.5"},
            {"player_id":"P1","player_display_name":"Test Receiver","position":"WR",
             "recent_team":"BUF","season":"2026","week":"7","targets":"8",
             "receptions":"6","receiving_yards":"72","receiving_tds":"0","receiving_epa":"-0.5"},
            {"player_id":"P1","player_display_name":"Test Receiver","position":"WR",
             "recent_team":"BUF","season":"2026","week":"6","targets":"7",
             "receptions":"5","receiving_yards":"61","receiving_tds":"0"},
        ]
        self.rosters = [{"gsis_id":"P1","status":"ACT","team":"BUF"}]
        self.depth = [{"gsis_id":"P1","depth_position":"WR","depth_order":"1"}]
        self.injuries = [{"gsis_id":"P1","team":"BUF","season":"2026","week":"8","report_status":""}]
        self.snaps = [
            {"player":"Test Receiver","team":"BUF","season":"2026","week":"8",
             "offense_snaps":"55","offense_pct":"82.0"},
            {"player":"Test Receiver","team":"BUF","season":"2026","week":"7",
             "offense_snaps":"50","offense_pct":"75.0"},
        ]

    def test_joins_usage_roster_depth_injury_and_snaps(self):
        players = build_player_pool(
            self.stats,self.rosters,self.depth,self.injuries,2026,5,self.snaps
        )
        self.assertEqual(len(players),1)
        player = players[0]
        self.assertTrue(player["starter"])
        self.assertAlmostEqual(player["targets_per_game"],25.0 / 3.0, places=2)
        self.assertAlmostEqual(player["receiving_yards_per_game"],217.0 / 3.0, places=2)
        self.assertEqual(player["offense_snaps_total"],105.0)
        self.assertEqual(player["offense_snap_pct_avg"],78.5)
        self.assertAlmostEqual(player["receiving_yards_stddev_per_game"],9.39, places=2)
        self.assertEqual(player["receiving_epa_per_game"],0.5)
        self.assertEqual(player["epa_observations_by_field"]["receiving_epa"],2)

    def test_2025_plus_depth_chart_schema_is_read_correctly(self):
        self.depth = [{
            "gsis_id": "P1", "team": "BUF",
            "dt": "2026-11-05T12:00:00Z",
            "pos_abb": "WR", "pos_rank": "1",
        }]
        player = build_player_pool(
            self.stats,self.rosters,self.depth,self.injuries,2026,5,self.snaps
        )[0]
        self.assertTrue(player["starter"])
        self.assertEqual(player["depth_order"], 1)

    def test_latest_team_injury_week_overrides_old_out_designation(self):
        self.injuries = [
            {"gsis_id":"P1","team":"BUF","season":"2026","week":"7","report_status":"Out"},
            {"gsis_id":"P1","team":"BUF","season":"2026","week":"8","report_status":"Questionable"},
        ]
        player = build_player_pool(
            self.stats,self.rosters,self.depth,self.injuries,2026,5,self.snaps
        )[0]
        self.assertEqual(player["status"], "questionable")

    def test_injury_rows_are_joined_by_player_and_current_team(self):
        self.injuries = [
            {"gsis_id": "P1", "team": "BUF", "season": "2026",
             "week": "8", "report_status": ""},
            {"gsis_id": "P1", "team": "MIA", "season": "2026",
             "week": "8", "report_status": "Out"},
        ]
        player = build_player_pool(
            self.stats, self.rosters, self.depth, self.injuries,
            2026, 5, self.snaps
        )[0]
        self.assertEqual(player["team"], "BUF")
        self.assertEqual(player["injury_status"], "active")
        self.assertTrue(player["starter"])

    def test_current_team_injury_is_not_lost_to_other_team_report(self):
        self.rosters[0]["team"] = "MIA"
        for row in self.stats:
            row["recent_team"] = "MIA"
        self.depth = [{
            "gsis_id": "P1", "team": "MIA", "dt": "2026-11-05T12:00:00Z",
            "pos_abb": "WR", "pos_rank": "1",
        }]
        self.injuries = [
            {"gsis_id": "P1", "team": "MIA", "season": "2026",
             "week": "8", "report_status": "Questionable"},
            {"gsis_id": "P1", "team": "BUF", "season": "2026",
             "week": "8", "report_status": ""},
        ]
        player = build_player_pool(
            self.stats, self.rosters, self.depth, self.injuries,
            2026, 5, self.snaps
        )[0]
        self.assertEqual(player["team"], "MIA")
        self.assertEqual(player["injury_status"], "questionable")
        self.assertFalse(player["starter"])

    def test_questionable_player_is_blocked(self):
        self.injuries[0]["report_status"] = "Questionable"
        player = build_player_pool(
            self.stats,self.rosters,self.depth,self.injuries,2026,5,self.snaps
        )[0]
        self.assertFalse(player["starter"])
        self.assertEqual(player["status"],"questionable")

    def test_doubtful_is_not_mislabeled_as_out(self):
        self.injuries[0]["report_status"] = "Doubtful"
        player = build_player_pool(
            self.stats,self.rosters,self.depth,self.injuries,2026,5,self.snaps
        )[0]
        self.assertFalse(player["starter"])
        self.assertEqual(player["status"], "doubtful")

    def test_not_first_depth_chart_player_is_blocked(self):
        self.depth[0]["depth_order"] = "2"
        player = build_player_pool(
            self.stats,self.rosters,self.depth,self.injuries,2026,5,self.snaps
        )[0]
        self.assertFalse(player["starter"])

    def test_active_roster_qb_without_current_stats_is_retained(self):
        rosters = self.rosters + [{
            "gsis_id": "QB2", "status": "ACT", "position": "QB",
            "full_name": "Kyle McCord", "team": "MIA",
        }]
        depth = self.depth + [{
            "gsis_id": "QB2", "team": "MIA", "dt": "2026-11-14T12:00:00Z",
            "pos_abb": "QB", "pos_rank": "1",
        }]
        players = build_player_pool(
            self.stats, rosters, depth, self.injuries, 2026, 5, self.snaps
        )
        qb = next(p for p in players if p["name"] == "Kyle McCord")
        self.assertEqual(qb["team"], "MIA")
        self.assertEqual(qb["roster_status"], "act")
        self.assertEqual(qb["games"], 0)
        self.assertEqual(qb["depth_order"], 1)

    def test_non_active_roster_player_is_blocked(self):
        self.rosters[0]["status"] = "RES"
        player = build_player_pool(
            self.stats,self.rosters,self.depth,self.injuries,2026,5,self.snaps
        )[0]
        self.assertFalse(player["starter"])



    def test_traded_player_uses_only_current_team_game_logs(self):
        self.rosters[0]["team"] = "MIA"
        self.depth = [{
            "gsis_id": "P1", "team": "MIA", "dt": "2026-11-05T12:00:00Z",
            "pos_abb": "WR", "pos_rank": "1",
        }]
        self.injuries = [{
            "gsis_id": "P1", "team": "MIA", "season": "2026",
            "week": "8", "report_status": "",
        }]
        self.stats.extend([
            {"player_id":"P1","player_display_name":"Test Receiver","position":"WR",
             "recent_team":"MIA","season":"2026","week":"8","targets":"4",
             "receptions":"3","receiving_yards":"30","receiving_tds":"0"},
            {"player_id":"P1","player_display_name":"Test Receiver","position":"WR",
             "recent_team":"MIA","season":"2026","week":"7","targets":"6",
             "receptions":"4","receiving_yards":"40","receiving_tds":"0"},
        ])
        self.snaps = [
            {"player":"Test Receiver","team":"MIA","season":"2026","week":"8",
             "offense_snaps":"30","offense_pct":"45.0"},
            {"player":"Test Receiver","team":"MIA","season":"2026","week":"7",
             "offense_snaps":"40","offense_pct":"60.0"},
        ]
        players = build_player_pool(
            self.stats, self.rosters, self.depth, self.injuries, 2026, 5, self.snaps
        )
        self.assertEqual(len(players), 1)
        self.assertEqual(players[0]["team"], "MIA")
        self.assertEqual(players[0]["targets_per_game"], 5.0)
        self.assertEqual(players[0]["receiving_yards_per_game"], 35.0)
        self.assertEqual(players[0]["offense_snaps_total"], 70.0)

if __name__ == "__main__":
    unittest.main()
