import csv
import tempfile
import unittest
from pathlib import Path
from nba.player_props_backtest import evaluate

class TestPlayerPropBacktest(unittest.TestCase):
    def test_metrics_and_push_exclusion(self):
        rows = [
            {"player":"A","stat":"points","projection":24,"actual":27,"line":24.5,"over_probability":60},
            {"player":"B","stat":"points","projection":20,"actual":18,"line":21.5,"over_probability":40},
            {"player":"C","stat":"points","projection":22,"actual":22,"line":22,"over_probability":50},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"props.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
                writer.writeheader(); writer.writerows(rows)
            report=evaluate(path)
        self.assertEqual(report["raw_rows"],3)
        self.assertEqual(report["total_rows"],2)
        self.assertEqual(report["push_rows_excluded"],1)
        self.assertEqual(report["by_stat"]["points"]["bets"],2)
        self.assertIn("over_brier",report["by_stat"]["points"])

    def test_excludes_postgame_forecasts_and_reports_sample_gate(self):
        rows=[
            {"forecast_id":"pre","player":"A","stat":"points","projection":24,"actual":27,"line":24.5,
             "over_probability":60,"forecasted_at":"2026-11-12T18:00:00Z","game_start_time":"2026-11-12T23:00:00Z"},
            {"forecast_id":"late","player":"B","stat":"points","projection":20,"actual":18,"line":21.5,
             "over_probability":40,"forecasted_at":"2026-11-12T23:30:00Z","game_start_time":"2026-11-12T23:00:00Z"},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"props.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
                writer.writeheader(); writer.writerows(rows)
            report=evaluate(path)
        self.assertEqual(report["raw_rows"],2)
        self.assertEqual(report["total_rows"],1)
        self.assertEqual(report["postgame_rows_excluded"],1)
        self.assertFalse(report["calibration_ready"])
        self.assertFalse(report["by_stat"]["points"]["sample_sufficient_for_review"])

    def test_normalizes_timezones_before_chronological_event_split(self):
        rows=[]
        for day in range(1,11):
            local_start=f"2026-11-{day:02d}T18:00:00-05:00"
            utc_start=f"2026-11-{day:02d}T23:00:00Z"
            rows.extend([
                {"forecast_id":f"{day}-A","event_id":f"game-{day}","player":"A","stat":"points",
                 "projection":20,"actual":22,"line":21.5,"over_probability":60,
                 "forecasted_at":f"2026-11-{day:02d}T10:00:00-05:00","game_start_time":local_start},
                {"forecast_id":f"{day}-B","event_id":f"game-{day}","player":"B","stat":"points",
                 "projection":20,"actual":18,"line":21.5,"over_probability":40,
                 "forecasted_at":f"2026-11-{day:02d}T15:00:00Z","game_start_time":utc_start},
            ])
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"offsets.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
                writer.writeheader(); writer.writerows(rows)
            report=evaluate(path)
        holdout=report["by_stat"]["points"]["chronological_holdout"]
        self.assertTrue(holdout["available"])
        self.assertEqual(holdout["development_events"],7)
        self.assertEqual(holdout["holdout_events"],3)
        self.assertEqual(holdout["bets"],6)

    def test_rejects_duplicate_forecast_ids(self):
        row={"forecast_id":"same","player":"A","stat":"points","projection":24,"actual":27,"line":24.5,"over_probability":60}
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"duplicate.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=row.keys())
                writer.writeheader(); writer.writerow(row); writer.writerow(row)
            with self.assertRaisesRegex(ValueError,"Duplicate forecast_id"):
                evaluate(path)

    def test_skips_unsettled_ledger_rows_and_accepts_all_prop_types(self):
        rows=[
            {"forecast_id":"settled","player":"A","stat":"threes","projection":3,"actual":4,
             "line":2.5,"over_probability":60},
            {"forecast_id":"pending","player":"B","stat":"blocks_steals","projection":2,"actual":"",
             "line":1.5,"over_probability":55},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"ledger.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
                writer.writeheader(); writer.writerows(rows)
            report=evaluate(path)
        self.assertEqual(report["raw_rows"],2)
        self.assertEqual(report["pending_rows_excluded"],1)
        self.assertEqual(report["total_rows"],1)
        self.assertIn("threes",report["by_stat"])

    def test_pending_only_ledger_returns_clear_not_ready_report(self):
        row={"player":"A","stat":"points","projection":20,"actual":"","line":19.5,"over_probability":60}
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"pending.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=row.keys())
                writer.writeheader(); writer.writerow(row)
            report=evaluate(path)
        self.assertEqual(report["status"],"no_settled_nonpush_rows")
        self.assertEqual(report["raw_rows"],1)
        self.assertEqual(report["total_rows"],0)
        self.assertEqual(report["pending_rows_excluded"],1)
        self.assertFalse(report["calibration_ready"])


    def test_excludes_ineligible_rows_from_betting_calibration(self):
        rows = [
            {"player":"Eligible","stat":"points","projection":20,"actual":22,"line":21.5,
             "over_probability":60,"bet_eligible":"true"},
            {"player":"Research only","stat":"points","projection":20,"actual":18,"line":19.5,
             "over_probability":55,"bet_eligible":"false"},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"eligibility.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
                writer.writeheader(); writer.writerows(rows)
            report=evaluate(path)
        self.assertEqual(report["raw_rows"],2)
        self.assertEqual(report["total_rows"],1)
        self.assertEqual(report["ineligible_rows_excluded"],1)
        self.assertEqual(report["by_stat"]["points"]["bets"],1)

    def test_backtest_accepts_every_settled_ledger_market(self):
        stats = ["turnovers","points_rebounds","points_assists","rebounds_assists"]
        rows = [
            {"player":"A","stat":stat,"projection":10,"actual":11,"line":10.5,
             "over_probability":60,"bet_eligible":"true"}
            for stat in stats
        ]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"markets.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
                writer.writeheader(); writer.writerows(rows)
            report=evaluate(path)
        self.assertEqual(set(report["by_stat"]),set(stats))

    def test_rejects_bad_probability(self):
        rows=[{"player":"A","stat":"points","projection":24,"actual":27,"line":24.5,"over_probability":120}]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"bad.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
                writer.writeheader(); writer.writerows(rows)
            with self.assertRaises(ValueError): evaluate(path)

    def test_chronological_holdout_keeps_events_out_of_sample(self):
        rows=[]
        for day in range(1,11):
            for player in ("A","B"):
                rows.append({
                    "forecast_id":f"{day}-{player}","event_id":f"game-{day}",
                    "player":player,"stat":"points","projection":20,"actual":22,
                    "line":21.5,"over_probability":60,
                    "forecasted_at":f"2026-11-{day:02d}T10:00:00Z",
                    "game_start_time":f"2026-11-{day:02d}T23:00:00Z"
                })
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"props.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
                writer.writeheader(); writer.writerows(rows)
            report=evaluate(path)
        holdout=report["by_stat"]["points"]["chronological_holdout"]
        self.assertTrue(holdout["available"])
        self.assertEqual(holdout["development_events"],7)
        self.assertEqual(holdout["holdout_events"],3)
        self.assertEqual(holdout["bets"],6)
        self.assertFalse(holdout["sample_sufficient_for_review"])


    def test_compares_player_prop_probability_to_point_in_time_no_vig_market(self):
        rows = [
            {"forecast_id":"a","player":"A","stat":"points","projection":25,"actual":28,"line":24.5,
             "over_probability":65,"bet_eligible":"true",
             "forecasted_at":"2026-11-12T18:00:00Z","game_start_time":"2026-11-12T23:00:00Z",
             "over_odds":"-110","under_odds":"-110","quote_at":"2026-11-12T17:00:00Z"},
            {"forecast_id":"b","player":"B","stat":"points","projection":18,"actual":16,"line":19.5,
             "over_probability":40,"bet_eligible":"true",
             "forecasted_at":"2026-11-13T18:00:00Z","game_start_time":"2026-11-13T23:00:00Z",
             "over_odds":"-120","under_odds":"+100","quote_at":"2026-11-13T17:00:00Z"},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"market.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
                writer.writeheader(); writer.writerows(rows)
            report=evaluate(path)
        benchmark=report["by_stat"]["points"]["versus_no_vig_market"]
        self.assertEqual(benchmark["bets"],2)
        self.assertIsNotNone(benchmark["model_minus_market_brier"])
        self.assertIsNotNone(benchmark["model_minus_market_log_loss"])

    def test_ignores_future_and_stale_player_prop_market_quotes(self):
        rows = [
            {"player":"A","stat":"points","projection":20,"actual":22,"line":21.5,
             "over_probability":60,"bet_eligible":"true",
             "forecasted_at":"2026-11-12T18:00:00Z","game_start_time":"2026-11-12T23:00:00Z",
             "over_odds":"-110","under_odds":"-110","quote_at":"2026-11-12T18:01:00Z"},
            {"player":"B","stat":"points","projection":20,"actual":18,"line":19.5,
             "over_probability":40,"bet_eligible":"true",
             "forecasted_at":"2026-11-13T18:00:00Z","game_start_time":"2026-11-13T23:00:00Z",
             "over_odds":"-110","under_odds":"-110","quote_at":"2026-11-13T11:00:00Z"},
        ]
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"stale.csv"
            with path.open("w",newline="",encoding="utf-8") as handle:
                writer=csv.DictWriter(handle,fieldnames=rows[0].keys())
                writer.writeheader(); writer.writerows(rows)
            report=evaluate(path)
        benchmark=report["by_stat"]["points"]["versus_no_vig_market"]
        self.assertEqual(benchmark["bets"],0)
        self.assertEqual(report["invalid_or_unusable_market_quotes"],2)

if __name__=="__main__": unittest.main()
