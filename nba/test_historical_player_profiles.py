import tempfile, unittest, json
from pathlib import Path
from nba.historical_edges import attach_player_profiles

class HistoricalPlayerProfileTests(unittest.TestCase):
    def test_profiles_attach_without_changing_probabilities(self):
        payload={"teams":{"BOS":[{"player":"Test Player","projections":{"points":{"mean":20,"over_probability":61.2}}}]}}
        history={"status":"ready","as_of":"2026-12-01","players":{"BOS:test player":{"games":12,"last_10":{"points":22.0}}}}
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"edges.json";p.write_text(json.dumps(history))
            result=attach_player_profiles(payload,p)
        player=result["teams"]["BOS"][0]
        self.assertEqual(player["historical_context"]["last_10"]["points"],22.0)
        self.assertEqual(player["projections"]["points"]["over_probability"],61.2)
        self.assertEqual(result["historical_player_context"]["players_matched"],1)
    def test_missing_file_is_explicit(self):
        payload={"teams":{"BOS":[]}}
        result=attach_player_profiles(payload,"/not/a/real/path/edges.json")
        self.assertEqual(result["historical_player_context"]["status"],"unavailable")
if __name__=="__main__": unittest.main()
