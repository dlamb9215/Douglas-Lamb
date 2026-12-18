import csv
import tempfile
import unittest
from pathlib import Path
from nba.prop_correlations import build_correlations


class PropCorrelationTests(unittest.TestCase):
    def test_uses_only_shared_dates_and_reports_sample_count(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["game_date", "player", "team", "points", "rebounds", "assists"])
                writer.writeheader()
                for day in range(1, 11):
                    writer.writerow({"game_date": f"2026-11-{day:02d}", "player": "Alpha One", "team": "BOS",
                                     "points": day, "rebounds": 4, "assists": 2})
                    writer.writerow({"game_date": f"2026-11-{day:02d}", "player": "Beta Two", "team": "BOS",
                                     "points": day * 2, "rebounds": 3, "assists": 5})
            payload = {"teams": {"BOS": [
                {"player": "Alpha One", "projections": {"points": {"mean": 20}}},
                {"player": "Beta Two", "projections": {"points": {"mean": 30}}},
            ]}}
            result = build_correlations(payload, path, min_shared_games=8)
        alpha = next(x for x in result["candidates"] if x["player"] == "Alpha One")
        self.assertEqual(alpha["status"], "available")
        self.assertEqual(alpha["partners"][0]["shared_games"], 10)
        self.assertAlmostEqual(alpha["partners"][0]["pearson_r"], 1.0)
        self.assertEqual(result["status"], "research_only")

    def test_does_not_guess_when_sample_is_too_small(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["game_date", "player", "team", "points"])
                writer.writeheader()
                for day in range(1, 5):
                    writer.writerow({"game_date": f"2026-11-{day:02d}", "player": "Alpha One", "team": "BOS", "points": day})
                    writer.writerow({"game_date": f"2026-11-{day:02d}", "player": "Beta Two", "team": "BOS", "points": day + 1})
            payload = {"teams": {"BOS": [
                {"player": "Alpha One", "projections": {"points": {"mean": 20}}},
                {"player": "Beta Two", "projections": {"points": {"mean": 30}}},
            ]}}
            result = build_correlations(payload, path, min_shared_games=8)
        self.assertEqual(result["candidates"][0]["status"], "insufficient_shared_games_or_variation")

    def test_excludes_opposing_team_players(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=["game_date", "player", "team", "points"])
                writer.writeheader()
                for day in range(1, 10):
                    for name, team in [("Alpha One", "BOS"), ("Beta Two", "ATL")]:
                        writer.writerow({"game_date": f"2026-11-{day:02d}", "player": name, "team": team, "points": day})
            payload = {"teams": {"BOS": [
                {"player": "Alpha One", "projections": {"points": {"mean": 20}}},
                {"player": "Beta Two", "projections": {"points": {"mean": 30}}},
            ]}}
            result = build_correlations(payload, path, min_shared_games=8)
        self.assertEqual(result["candidates"][0]["partners"], [])


if __name__ == "__main__":
    unittest.main()
