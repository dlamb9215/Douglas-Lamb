import csv, tempfile, unittest, json
from pathlib import Path
from nba.historical_backtest import run

class HistoricalBacktestTests(unittest.TestCase):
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
    def test_future_only_rows_do_not_leak(self):
        with tempfile.TemporaryDirectory() as d:
            team=Path(d)/"team.csv"; player=Path(d)/"player.csv"
            team.write_text("game_date,team,opponent,is_home,points_for,points_against\n2026-01-10,BOS,NYK,,100,90\n")
            player.write_text("game_date,player,team,minutes,points,rebounds,assists\n2026-01-10,A,BOS,30,20,5,5\n")
            result=run(team,player,Path(d)/"out.json","2026-01-09")
            self.assertEqual(result["status"],"insufficient_history")
            self.assertEqual(result["team"]["score_samples"],0)
if __name__=="__main__": unittest.main()
