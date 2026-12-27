import csv, json, tempfile, unittest
from pathlib import Path
from unittest.mock import patch
from nba.historical_import import import_logs, _fetch_venue_map, _venue_rows_for_day

class HistoricalImportTests(unittest.TestCase):
    def test_import_normalizes_player_and_team_games_without_home_guess(self):
        readme="[NBA game log](csv/NBA_players_game_log_2025-26_as_of_2026-12-15.csv)"
        rows=[
          "Date,Player,ID,Team,Opp,Pos,Season,Points,Rebounds,Assists,Minutes",
          "2026-01-01,Player A,1,BOS,NYK,PG,2025-26,20,5,6,30",
          "2026-01-01,Player B,2,BOS,NYK,SG,2025-26,10,2,3,20",
          "2026-01-01,Player C,3,NYK,BOS,PG,2025-26,15,4,4,30",
          "2026-01-02,Player D,4,GSW,NOP,PG,2025-26,12,3,5,25",
          "2026-01-02,Player E,5,NOP,GSW,C,2025-26,8,7,1,22",
          "2026-01-02,DNP Player,6,GSW,NOP,PG,2025-26,0,0,0,0",
        ]
        csv_text="\n".join(rows)+"\n"
        def fake_get(url):
            if url.endswith("/NBA/README.md"): return readme.encode()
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
    def test_derives_advanced_box_score_metrics_when_source_has_fields(self):
        readme="[NBA game log](csv/NBA_players_game_log_2025-26_as_of_2026-12-15.csv)"
        header="Date,Player,ID,Team,Opp,Pos,Season,Points,Rebounds,Assists,Minutes,FGM,FGA,3PM,3PA,FTA,Off Reb,Def Reb,Turnovers,Steals,Blocks,Personal Fouls"
        rows=[
          header,
          "2026-01-01,Player A,1,BOS,NYK,PG,2025-26,29,10,6,30,10,20,4,10,5,2,8,3,2,1,3",
          "2026-01-01,Player B,2,NYK,BOS,PG,2025-26,25,10,4,30,9,20,3,8,4,3,7,2,1,2,4",
        ]
        csv_text="\n".join(rows)+"\n"
        def fake_get(url):
            if url.endswith("/NBA/README.md"): return readme.encode()
            return csv_text.encode()
        with tempfile.TemporaryDirectory() as d, patch("nba.historical_import._get",side_effect=fake_get):
            import_logs(d,"2026-12-15",min_player_games=2,min_team_games=2)
            with (Path(d)/"historical_team_games.csv").open() as handle:
                teams=list(csv.DictReader(handle))
            with (Path(d)/"historical_player_games.csv").open() as handle:
                players=list(csv.DictReader(handle))
            player=next(row for row in players if row["player"]=="Player A")
            self.assertEqual(float(player["steals"]),2.0)
            self.assertEqual(float(player["blocks"]),1.0)
        bos=next(row for row in teams if row["team"]=="BOS")
        self.assertAlmostEqual(float(bos["possessions_est"]),23.2,places=2)
        self.assertAlmostEqual(float(bos["pace_est"]),(23.2+20.76)/2,places=2)
        self.assertAlmostEqual(float(bos["off_rating"]),125.0,places=1)
        self.assertAlmostEqual(float(bos["efg_pct"]),.6,places=2)
        self.assertAlmostEqual(float(bos["orb_pct"]),2/9,places=2)

    def test_venue_map_requires_completed_non_neutral_espn_event(self):
        from datetime import date
        events=[{"id":"game-1"},{"id":"game-2"}]
        parsed=[
          {"completed":True,"neutral_site":False,"home":{"abbreviation":"BOS"},"away":{"abbreviation":"NYK"}},
          {"completed":True,"neutral_site":True,"home":{"abbreviation":"GS"},"away":{"abbreviation":"NO"}},
        ]
        def fake_event_row(event, day):
            return parsed[0] if event["id"] == "game-1" else parsed[1]
        venue=_venue_rows_for_day(date(2026,12,1),events,fake_event_row)
        self.assertEqual(venue[("2026-12-01","BOS","NY")]["BOS"],"true")
        self.assertEqual(venue[("2026-12-01","BOS","NY")]["NY"],"false")
        self.assertNotIn(("2026-12-01","GS","NO"),venue)

    def test_get_retries_transient_503_then_succeeds(self):
        import io
        import urllib.error
        from unittest.mock import call
        from nba.historical_import import _get
        response = io.BytesIO(b"recovered")
        failure = urllib.error.HTTPError("https://example.test/data", 503, "busy", {}, None)
        with patch("nba.historical_import.urllib.request.urlopen", side_effect=[failure, response]), \
             patch("nba.historical_import.time.sleep") as sleep:
            self.assertEqual(_get("https://example.test/data", retries=3), b"recovered")
        sleep.assert_called_once_with(1)

    def test_future_rows_excluded(self):
        readme="[NBA game log](csv/NBA_players_game_log_2025-26_as_of_2026-12-15.csv)"
        rows=["Date,Player,ID,Team,Opp,Pos,Season,Points,Rebounds,Assists,Minutes"]
        for i in range(1100):
            rows.append(f"2026-12-16,P{i},{i},BOS,NYK,PG,2025-26,1,1,1,1")
            rows.append(f"2026-12-16,Q{i},{i+2000},NYK,BOS,PG,2025-26,1,1,1,1")
        def fake_get(url):
            if url.endswith("/NBA/README.md"): return readme.encode()
            return ("\n".join(rows)+"\n").encode()
        with tempfile.TemporaryDirectory() as d, patch("nba.historical_import._get",side_effect=fake_get):
            with self.assertRaises(RuntimeError):
                import_logs(d,"2026-12-15",min_player_games=1,min_team_games=1)
            self.assertFalse((Path(d)/"historical_player_games.csv").exists())
if __name__=="__main__": unittest.main()
