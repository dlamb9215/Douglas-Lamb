import csv, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from nba.historical_import import import_logs

class HistoricalImportTests(unittest.TestCase):
    def test_import_normalizes_player_and_team_games_without_home_guess(self):
        listing=[{"name":"NBA_players_game_log_2025-26_as_of_2026-12-15.csv","download_url":"https://example.test/log.csv"}]
        rows=[
          "Date,Player,ID,Team,Opp,Pos,Season,Points,Rebounds,Assists,Minutes",
          "2026-01-01,Player A,1,BOS,NYK,PG,2025-26,20,5,6,30",
          "2026-01-01,Player B,2,BOS,NYK,SG,2025-26,10,2,3,20",
          "2026-01-01,Player C,3,NYK,BOS,PG,2025-26,15,4,4,30",
          "2026-01-02,Player D,4,GSW,NOP,PG,2025-26,12,3,5,25",
          "2026-01-02,Player E,5,NOP,GSW,C,2025-26,8,7,1,22",
          "2026-01-02,DNP Player,6,GSW,NOP,PG,2025-26,0,0,0,0",
        ]
        csv_text="\\n".join(rows)+"\\n"
        def fake_get(url):
            if url.endswith("/contents/NBA/csv"): return json.dumps(listing).encode()
            return csv_text.encode()
        with tempfile.TemporaryDirectory() as d, patch("nba.historical_import._get",side_effect=fake_get):
            result=import_logs(d,"2026-12-15",min_player_games=2,min_team_games=2)
            with (Path(d)/"historical_player_games.csv").open() as handle:
                players=list(csv.DictReader(handle))
            with (Path(d)/"historical_team_games.csv").open() as handle:
                teams=list(csv.DictReader(handle))
            self.assertEqual(result["player_games"],5)
            self.assertEqual(len(players),5)
            self.assertEqual(len(teams),4)
            bos=next(x for x in teams if x["team"]=="BOS")
            self.assertEqual(float(bos["points_for"]),30)
            self.assertEqual(float(bos["points_against"]),15)
            self.assertEqual(bos["is_home"],"")
            self.assertIn("GS",{x["team"] for x in teams})
    def test_future_rows_excluded(self):
        listing=[{"name":"NBA_players_game_log_2025-26_as_of_2026-12-15.csv","download_url":"https://example.test/log.csv"}]
        rows=["Date,Player,ID,Team,Opp,Pos,Season,Points,Rebounds,Assists,Minutes"]
        for i in range(1100):
            rows.append(f"2026-12-16,P{i},{i},BOS,NYK,PG,2025-26,1,1,1,1")
            rows.append(f"2026-12-16,Q{i},{i+2000},NYK,BOS,PG,2025-26,1,1,1,1")
        def fake_get(url):
            if url.endswith("/contents/NBA/csv"): return json.dumps(listing).encode()
            return ("\\n".join(rows)+"\\n").encode()
        with tempfile.TemporaryDirectory() as d, patch("nba.historical_import._get",side_effect=fake_get):
            with self.assertRaises(RuntimeError):
                import_logs(d,"2026-12-15",min_player_games=1,min_team_games=1)
            self.assertFalse((Path(d)/"historical_player_games.csv").exists())
if __name__=="__main__": unittest.main()
