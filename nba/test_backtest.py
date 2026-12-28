import csv
import tempfile
import unittest
from pathlib import Path

from nba.backtest import evaluate


class TestBacktest(unittest.TestCase):
    def test_rejects_invalid_probability(self):
        rows = [{
            "projected_home": 110, "projected_away": 105,
            "actual_home": 112, "actual_away": 104,
            "home_win_probability": 120,
        }]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "bad.csv"
            with path.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            with self.assertRaises(ValueError):
                evaluate(path)

    def test_ledger_backtest_excludes_pending_and_postgame_rows(self):
        rows = [
            {
                "forecast_id": "pre", "projected_home": 110, "projected_away": 105,
                "actual_home": 112, "actual_away": 104, "home_win_probability": 65,
                "forecasted_at": "2026-11-12T18:00:00Z", "game_start_time": "2026-11-12T23:00:00Z",
                "spread_line": -3.5, "total_line": 215.5, "home_cover_probability": 60,
                "over_probability": 55,
            },
            {
                "forecast_id": "post", "projected_home": 100, "projected_away": 105,
                "actual_home": 98, "actual_away": 104, "home_win_probability": 40,
                "forecasted_at": "2026-11-12T23:30:00Z", "game_start_time": "2026-11-12T23:00:00Z",
            },
            {
                "forecast_id": "pending", "projected_home": 100, "projected_away": 105,
                "actual_home": "", "actual_away": "", "home_win_probability": 40,
            },
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            result = evaluate(path)
        self.assertEqual(result["games"], 1)
        self.assertEqual(result["pending_rows_excluded"], 1)
        self.assertEqual(result["postgame_forecasts_excluded"], 1)
        self.assertFalse(result["calibration_ready"])

    def test_pending_only_ledger_returns_not_ready_report(self):
        rows=[{"forecast_id":"pending","projected_home":110,"projected_away":105,
               "actual_home":"","actual_away":"","home_win_probability":60}]
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"pending.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
                writer.writeheader();writer.writerows(rows)
            result=evaluate(path)
        self.assertEqual(result["status"],"no_settled_rows")
        self.assertEqual(result["pending_rows_excluded"],1)
        self.assertFalse(result["calibration_ready"])

    def test_rejects_duplicate_forecast_ids(self):
        row = {
            "forecast_id": "same", "projected_home": 110, "projected_away": 105,
            "actual_home": 112, "actual_away": 104,
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ledger.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=row.keys())
                writer.writeheader()
                writer.writerow(row)
                writer.writerow(row)
            with self.assertRaisesRegex(ValueError, "Duplicate forecast_id"):
                evaluate(path)

    def test_metrics_on_small_fixture(self):
        rows = [
            {
                "projected_home": 110,
                "projected_away": 105,
                "actual_home": 112,
                "actual_away": 104,
                "spread": -3.5,
                "total": 215.5,
                "home_cover_probability": 60,
                "over_probability": 55,
                "home_win_probability": 65,
            },
            {
                "projected_home": 100,
                "projected_away": 108,
                "actual_home": 98,
                "actual_away": 110,
                "spread": 2.5,
                "total": 210.5,
                "home_cover_probability": 45,
                "over_probability": 48,
                "home_win_probability": 40,
            },
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "games.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            result = evaluate(path)

        self.assertEqual(result["games"], 2)
        self.assertEqual(result["moneyline_games"], 2)
        self.assertGreaterEqual(result["total_points_mae"], 0)
        self.assertIn("moneyline_brier", result)
        self.assertIn("spread_brier", result)
        self.assertIn("total_calibration", result)


    def test_chronological_holdout_keeps_all_rows_for_an_event_together(self):
        rows=[]
        for day in range(1,11):
            rows.append({
                "forecast_id":f"game-{day}","event_id":f"event-{day}",
                "projected_home":110,"projected_away":105,
                "actual_home":112,"actual_away":104,
                "home_win_probability":65,"spread":-3.5,"total":215.5,
                "home_cover_probability":60,"over_probability":55,
                "availability_confirmed":"true","data_ready":"true",
                "forecasted_at":f"2026-11-{day:02d}T10:00:00Z",
                "game_start_time":f"2026-11-{day:02d}T23:00:00Z",
            })
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"games.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
                writer.writeheader(); writer.writerows(rows)
            result=evaluate(path)
        holdout=result["chronological_holdout"]
        self.assertTrue(holdout["available"])
        self.assertEqual(holdout["development_games"],7)
        self.assertEqual(holdout["holdout_games"],3)
        self.assertEqual(holdout["markets"]["moneyline"]["bets"],3)
        self.assertFalse(holdout["sample_sufficient_for_review"])


    def test_compares_model_with_timestamp_verified_no_vig_market(self):
        row = {
            "forecast_id": "market-1",
            "availability_confirmed": "true", "data_ready": "true",
            "projected_home": 112, "projected_away": 104,
            "actual_home": 112, "actual_away": 104,
            "home_win_probability": 70,
            "spread": -3.5, "home_cover_probability": 70,
            "total": 210.5, "over_probability": 70,
            "home_ml_odds": -150, "away_ml_odds": 130,
            "home_spread_odds": -110, "away_spread_odds": -110,
            "over_odds": -110, "under_odds": -110,
            "forecasted_at": "2026-11-12T18:00:00Z",
            "game_start_time": "2026-11-12T23:00:00Z",
            "moneyline_quote_at": "2026-11-12T17:55:00Z",
            "spread_quote_at": "2026-11-12T17:55:00Z",
            "total_quote_at": "2026-11-12T17:55:00Z",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "market.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=row.keys())
                writer.writeheader()
                writer.writerow(row)
            result = evaluate(path)
        market = result["market_benchmarks"]["moneyline"]
        self.assertEqual(market["quotes"], 1)
        self.assertIsNotNone(market["market_brier"])
        self.assertLess(market["model_minus_market_brier"], 0)
        self.assertEqual(result["market_benchmarks"]["spread"]["quotes"], 1)
        self.assertEqual(result["market_benchmarks"]["total"]["quotes"], 1)

    def test_ignores_market_quote_after_forecast_or_older_than_six_hours(self):
        base = {
            "projected_home": 110, "projected_away": 105,
            "actual_home": 112, "actual_away": 104,
            "home_win_probability": 65,
            "home_ml_odds": -150, "away_ml_odds": 130,
            "forecasted_at": "2026-11-12T18:00:00Z",
            "game_start_time": "2026-11-12T23:00:00Z",
        }
        for quote_at in ("2026-11-12T18:01:00Z", "2026-11-12T11:00:00Z"):
            row = dict(base, moneyline_quote_at=quote_at)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "market.csv"
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=row.keys())
                    writer.writeheader()
                    writer.writerow(row)
                result = evaluate(path)
            self.assertEqual(result["market_benchmarks"]["moneyline"]["quotes"], 0)


    def test_rejects_non_finite_scores_and_market_values(self):
        base = {
            "forecast_id": "finite-check", "projected_home": 110,
            "projected_away": 105, "actual_home": 112, "actual_away": 104,
        }
        for field, value in (("projected_home", "nan"), ("actual_away", "inf"),
                             ("home_ml_odds", "-inf")):
            row = dict(base, **{field: value})
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "non-finite.csv"
                with path.open("w", newline="", encoding="utf-8") as handle:
                    writer = csv.DictWriter(handle, fieldnames=row.keys())
                    writer.writeheader()
                    writer.writerow(row)
                if field == "home_ml_odds":
                    result = evaluate(path)
                    self.assertEqual(result["market_benchmarks"]["moneyline"]["quotes"], 0)
                else:
                    with self.assertRaisesRegex(ValueError, "must be finite"):
                        evaluate(path)


    def test_market_benchmarks_exclude_unconfirmed_availability(self):
        row = {
            "forecast_id": "unconfirmed-market", "projected_home": 110,
            "projected_away": 105, "actual_home": 112, "actual_away": 104,
            "home_win_probability": 65, "home_ml_odds": -150, "away_ml_odds": 130,
            "forecasted_at": "2026-11-12T18:00:00Z",
            "game_start_time": "2026-11-12T23:00:00Z",
            "moneyline_quote_at": "2026-11-12T17:55:00Z",
            "availability_confirmed": "false", "data_ready": "true",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "unconfirmed.csv"
            with path.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=row.keys())
                writer.writeheader()
                writer.writerow(row)
            result = evaluate(path)
        self.assertEqual(result["market_benchmarks"]["moneyline"]["quotes"], 0)
        self.assertEqual(result["calibration_sample_counts"]["moneyline"], 0)
        self.assertFalse(result["calibration_ready"])

if __name__ == "__main__":
    unittest.main()
