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
                w=csv.DictWriter(f,fieldnames=["game_date","player","team","minutes","points","rebounds","assists","steals","blocks","turnovers","three_pm"])
                w.writeheader()
                w.writerow(dict(game_date="2026-12-01",player="Test Player",team="BOS",minutes=32,points=20,rebounds=5,assists=6,steals=3,blocks=2,turnovers=1,three_pm=4))
            result=build(team,player,out,"2026-12-15")
            self.assertEqual(result["status"],"ready")
            self.assertEqual(result["teams"]["BOS"]["home"]["games"],1)
            self.assertEqual(result["players"]["BOS:test player"]["last_10"]["points"],20)
            self.assertEqual(result["players"]["BOS:test player"]["last_10"]["steals"],3)
            self.assertEqual(result["players"]["BOS:test player"]["last_20"]["blocks"],2)
            self.assertEqual(result["players"]["BOS:test player"]["last_10_per36"]["steals"],3.375)
            self.assertEqual(result["players"]["BOS:test player"]["last_20_per36"]["blocks"],2.25)
    def test_recent_box_score_metrics_and_score_variance_are_summarized(self):
        with tempfile.TemporaryDirectory() as d:
            team=Path(d)/"teams.csv"
            fields=["game_date","team","opponent","is_home","points_for","points_against",
                    "pace_est","off_rating","def_rating","efg_pct","tov_pct","orb_pct","ft_rate",
                    "three_pa_rate","fg3_pct","opp_efg_pct","opp_tov_pct","opp_orb_pct","opp_ft_rate",
                    "opp_three_pa_rate","opp_fg3_pct"]
            with team.open("w",newline="") as handle:
                writer=csv.DictWriter(handle,fieldnames=fields);writer.writeheader()
                for i in range(10):
                    writer.writerow({"game_date":f"2026-12-{i+1:02d}","team":"BOS","opponent":"NYK",
                        "is_home":"","points_for":100+i,"points_against":99,
                        "pace_est":98+i/10,"off_rating":110+i/10,"def_rating":108,
                        "efg_pct":.55,"tov_pct":.13,"orb_pct":.26,"ft_rate":.24,
                        "three_pa_rate":.4,"fg3_pct":.37,"opp_efg_pct":.54,
                        "opp_tov_pct":.14,"opp_orb_pct":.25,"opp_ft_rate":.23,
                        "opp_three_pa_rate":.39,"opp_fg3_pct":.36})
            result=build(team,Path(d)/"none.csv",Path(d)/"out.json","2026-12-15")
        recent=result["teams"]["BOS"]["last_20"]
        self.assertEqual(recent["advanced_metric_games"],10)
        self.assertAlmostEqual(recent["pace_est"],98.45)
        self.assertIsNotNone(recent["score_sd"])
        self.assertAlmostEqual(recent["efg_pct"],.55)

    def test_future_rows_excluded(self):
        with tempfile.TemporaryDirectory() as d:
            team=Path(d)/"teams.csv"
            with team.open("w",newline="") as f:
                w=csv.DictWriter(f,fieldnames=["game_date","team","opponent","is_home","points_for","points_against"])
                w.writeheader();w.writerow(dict(game_date="2026-12-16",team="BOS",opponent="NYK",is_home="true",points_for=110,points_against=100))
            result=build(team,Path(d)/"none.csv",Path(d)/"out.json","2026-12-15")
            self.assertEqual(result["team_games"],0)
if __name__=="__main__": unittest.main()
