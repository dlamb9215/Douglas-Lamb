import csv, tempfile, unittest, json
from pathlib import Path
from nba.historical_backtest import run, _paired_mae_evidence

class HistoricalBacktestTests(unittest.TestCase):
    def test_paired_mae_evidence_rejects_misaligned_actual_outcomes(self):
        model_pairs = [(10.0, 9.0), (12.0, 11.0)]
        baseline_pairs = [(11.0, 8.0), (12.0, 10.0)]
        with self.assertRaisesRegex(ValueError, "same actual outcomes"):
            _paired_mae_evidence(model_pairs, baseline_pairs, ["2026-01-01", "2026-01-02"])

    def test_walk_forward_uses_only_prior_games(self):
        with tempfile.TemporaryDirectory() as d:
            team=Path(d)/"team.csv"; player=Path(d)/"player.csv"; out=Path(d)/"out.json"
            with team.open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["game_date","team","opponent","is_home","points_for","points_against"])
                w.writeheader()
                for i in range(1,9):
                    day=f"2026-01-{i:02d}"
                    a=100+i; b=90+i
                    w.writerow({"game_date":day,"team":"BOS","opponent":"NYK","is_home":"","points_for":a,"points_against":b})
                    w.writerow({"game_date":day,"team":"NYK","opponent":"BOS","is_home":"","points_for":b,"points_against":a})
            with player.open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["game_date","player","team","minutes","points","rebounds","assists"])
                w.writeheader()
                for i in range(1,9):
                    w.writerow({"game_date":f"2026-01-{i:02d}","player":"Test Player","team":"BOS","minutes":30,"points":20+i,"rebounds":5,"assists":6})
            result=run(team,player,out,"2026-01-09",min_history=5)
            self.assertEqual(result["team"]["score_samples"],6)
            self.assertEqual(result["players"]["points"]["samples"],3)
            self.assertEqual(result["as_of_exclusive"],"2026-01-09")
            self.assertTrue(out.exists())
            evidence=result["team"]["paired_mae_evidence"]
            self.assertEqual(evidence["samples"],6)
            self.assertIn("ci95_excludes_zero",evidence)
    def test_verified_home_road_split_backtest_uses_only_prior_venue_games(self):
        with tempfile.TemporaryDirectory() as d:
            team=Path(d)/"team.csv"; player=Path(d)/"player.csv"
            with team.open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["game_date","team","opponent","is_home","points_for","points_against"])
                w.writeheader()
                for i in range(1,9):
                    day=f"2026-02-{i:02d}"
                    w.writerow({"game_date":day,"team":"BOS","opponent":"NYK","is_home":"true","points_for":120,"points_against":100})
                    w.writerow({"game_date":day,"team":"NYK","opponent":"BOS","is_home":"false","points_for":100,"points_against":120})
            player.write_text("game_date,player,team,minutes,points,rebounds,assists\n",encoding="utf-8")
            result=run(team,player,Path(d)/"out.json","2026-02-09",min_history=3)
        self.assertEqual(result["venue_split"]["verified_samples"],10)
        self.assertEqual(result["venue_split"]["venue_blended_score_mae"],0.0)
        self.assertEqual(result["venue_split"]["all_games_score_mae_on_same_sample"],0.0)

    def test_paired_mae_evidence_is_reported_for_player_stats(self):
        with tempfile.TemporaryDirectory() as d:
            team=Path(d)/"team.csv"; player=Path(d)/"player.csv"
            team.write_text("game_date,team,opponent,is_home,points_for,points_against\\n",encoding="utf-8")
            with player.open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["game_date","player","team","minutes","points","rebounds","assists"])
                w.writeheader()
                for i in range(1,9):
                    w.writerow({"game_date":f"2026-03-{i:02d}","player":"A","team":"BOS","minutes":30,"points":20+i,"rebounds":5,"assists":6})
            result=run(team,player,Path(d)/"out.json","2026-03-09",min_history=5)
            evidence=result["players"]["points"]["paired_mae_evidence"]
            self.assertEqual(evidence["samples"],3)
            self.assertEqual(evidence["interval_method"],"date-cluster bootstrap percentile; descriptive, not betting validation")


    def test_traded_player_history_is_separated_by_team(self):
        with tempfile.TemporaryDirectory() as d:
            team=Path(d)/"team.csv"; player=Path(d)/"player.csv"
            team.write_text("game_date,team,opponent,is_home,points_for,points_against\\n",encoding="utf-8")
            with player.open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["game_date","player","team","minutes","points","rebounds","assists"])
                w.writeheader()
                for i in range(1,7):
                    w.writerow({"game_date":f"2026-04-{i:02d}","player":"Same Player","team":"BOS",
                                "minutes":30,"points":20,"rebounds":5,"assists":6})
                for i in range(7,13):
                    w.writerow({"game_date":f"2026-04-{i:02d}","player":"Same Player","team":"NYK",
                                "minutes":18,"points":8,"rebounds":3,"assists":2})
            result=run(team,player,Path(d)/"out.json","2026-04-13",min_history=5)
        # One evaluated game per team after five prior games. The two team stints
        # must not be combined into one 12-game player history.
        self.assertEqual(result["players"]["points"]["samples"],2)

    def test_same_day_player_rows_share_only_prior_day_history(self):
        with tempfile.TemporaryDirectory() as d:
            team=Path(d)/"team.csv"; player=Path(d)/"player.csv"
            team.write_text("game_date,team,opponent,is_home,points_for,points_against\\n",encoding="utf-8")
            with player.open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["game_date","player","team","minutes","points","rebounds","assists"])
                w.writeheader()
                for i in range(1,6):
                    w.writerow({"game_date":f"2026-05-{i:02d}","player":"Same Player","team":"BOS",
                                "minutes":30,"points":10,"rebounds":5,"assists":4})
                # Both rows must use the five prior dates, not each other's outcome.
                w.writerow({"game_date":"2026-05-06","player":"Same Player","team":"BOS",
                            "minutes":30,"points":100,"rebounds":5,"assists":4})
                w.writerow({"game_date":"2026-05-06","player":"Same Player","team":"BOS",
                            "minutes":30,"points":0,"rebounds":5,"assists":4})
            result=run(team,player,Path(d)/"out.json","2026-05-07",min_history=5)
        self.assertEqual(result["players"]["points"]["samples"],2)
        self.assertEqual(result["players"]["points"]["rolling_last_10_mae"],50.0)

    def test_future_only_rows_do_not_leak(self):
        with tempfile.TemporaryDirectory() as d:
            team=Path(d)/"team.csv"; player=Path(d)/"player.csv"
            team.write_text("game_date,team,opponent,is_home,points_for,points_against\n2026-01-10,BOS,NYK,,100,90\n")
            player.write_text("game_date,player,team,minutes,points,rebounds,assists\n2026-01-10,A,BOS,30,20,5,5\n")
            result=run(team,player,Path(d)/"out.json","2026-01-09")
            self.assertEqual(result["status"],"insufficient_history")
            self.assertEqual(result["team"]["score_samples"],0)

    def test_cluster_bootstrap_is_reproducible_and_groups_dates(self):
        model = [(10, 10), (10, 10), (10, 9), (10, 9), (10, 9)]
        baseline = [(10, 0), (10, 0), (10, 10), (10, 10), (10, 10)]
        clusters = ["2026-06-01", "2026-06-01", "2026-06-02", "2026-06-03", "2026-06-03"]
        first = _paired_mae_evidence(model, baseline, clusters, bootstrap_samples=500, seed=17)
        second = _paired_mae_evidence(model, baseline, clusters, bootstrap_samples=500, seed=17)
        self.assertEqual(first, second)
        self.assertEqual(first["samples"], 5)
        self.assertEqual(first["clusters"], 3)
        self.assertEqual(first["bootstrap_samples"], 500)

    def test_cluster_bootstrap_rejects_mismatched_cluster_ids(self):
        with self.assertRaisesRegex(ValueError, "cluster_ids must match"):
            _paired_mae_evidence([(1, 1)], [(1, 2)], ["one", "two"])

if __name__=="__main__": unittest.main()
