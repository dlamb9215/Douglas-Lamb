import csv, tempfile, unittest
from pathlib import Path
from nba.historical_edges import build

class HistoricalEdgesTests(unittest.TestCase):
    def test_empty_inputs_are_not_fabricated(self):
        with tempfile.TemporaryDirectory() as d:
            out=Path(d)/"edges.json"
            result=build(Path(d)/"missing_team.csv",Path(d)/"missing_player.csv",out,"2026-12-15")
            self.assertEqual(result["status"],"no_historical_team_data")
            self.assertEqual(result["team_games"],0)
            self.assertEqual(result["teams"],{})
            self.assertTrue(out.exists())

    def test_team_home_away_and_player_rolling_summaries(self):
        with tempfile.TemporaryDirectory() as d:
            team=Path(d)/"teams.csv"; player=Path(d)/"players.csv"; out=Path(d)/"out.json"
            with team.open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["game_date","team","opponent","is_home","points_for","points_against"])
                w.writeheader()
                w.writerow(dict(game_date="2026-12-01",team="BOS",opponent="NYK",is_home="true",points_for=110,points_against=100))
                w.writerow(dict(game_date="2026-12-02",team="BOS",opponent="MIA",is_home="false",points_for=95,points_against=100))
            with player.open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["game_date","player","team","minutes","points","rebounds","assists"])
                w.writeheader()
                w.writerow(dict(game_date="2026-12-01",player="Test Player",team="BOS",minutes=32,points=20,rebounds=5,assists=6))
            result=build(team,player,out,"2026-12-15")
            self.assertEqual(result["status"],"ready")
            self.assertEqual(result["teams"]["BOS"]["home"]["games"],1)
            self.assertEqual(result["players"]["BOS:test player"]["last_10"]["points"],20)
    def test_future_rows_excluded(self):
        with tempfile.TemporaryDirectory() as d:
            team=Path(d)/"teams.csv"
            with team.open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["game_date","team","opponent","is_home","points_for","points_against"])
                w.writeheader();w.writerow(dict(game_date="2026-12-16",team="BOS",opponent="NYK",is_home="true",points_for=110,points_against=100))
            result=build(team,Path(d)/"none.csv",Path(d)/"out.json","2026-12-15")
            self.assertEqual(result["team_games"],0)
if __name__=="__main__": unittest.main()
