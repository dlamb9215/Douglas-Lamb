import unittest
from datetime import date
from unittest.mock import patch

from nba.schedule import normalize_team, _event_row, build_context, _haversine_miles, ARENA_COORDS

class TestNBASchedule(unittest.TestCase):
    def test_standard_abbreviation_aliases(self):
        self.assertEqual(normalize_team("GSW"), "GS")
        self.assertEqual(normalize_team("NYK"), "NY")
        self.assertEqual(normalize_team("BOS"), "BOS")

    def test_parses_event_and_final_status(self):
        event = {
            "id": "123",
            "date": "2026-11-07T22:00Z",
            "competitions": [{
                "date": "2026-11-07T22:00Z",
                "status": {"type": {"state": "post", "completed": True}},
                "venue": {"fullName": "Example Arena", "address": {"city": "Boston"}},
                "competitors": [
                    {"homeAway": "home", "score": "110", "team": {"abbreviation": "BOS", "displayName": "Boston Celtics"}},
                    {"homeAway": "away", "score": "105", "team": {"abbreviation": "NYK", "displayName": "New York Knicks"}},
                ],
            }],
        }
        row = _event_row(event)
        self.assertEqual(row["event_id"], "123")
        self.assertTrue(row["completed"])
        self.assertEqual(row["home"]["score"], 110.0)
        self.assertEqual(row["venue_city"], "Boston")

    def test_context_calculates_rest_and_approximate_arena_travel(self):
        def row(day, home, away, completed=True):
            return {
                "event_id": day + home, "date": day, "start_time": day + "T23:00:00+00:00",
                "home": {"abbreviation": home}, "away": {"abbreviation": away},
                "completed": completed, "status": "post" if completed else "pre",
                "venue": None, "venue_city": None,
            }
        dates = {
            date(2026, 11, 5): [row("2026-11-05", "BOS", "MIA")],
            date(2026, 11, 6): [row("2026-11-06", "NY", "ATL")],
            date(2026, 11, 7): [row("2026-11-07", "LAL", "PHX")],
            date(2026, 11, 8): [row("2026-11-08", "BOS", "NY", False)],
        }
        with patch("nba.schedule.fetch_scoreboard", side_effect=lambda d: dates.get(d, [])):
            with patch("nba.schedule._event_row", side_effect=lambda event, scoreboard_day=None: event):
                with patch("nba.schedule.time.sleep"):
                    result = build_context("BOS", "NYK", date(2026, 11, 8), lookback_days=3)
        self.assertEqual(result["home_rest_days"], 2)
        self.assertEqual(result["away_rest_days"], 1)
        self.assertEqual(result["home_travel_miles"],0.0)
        self.assertGreater(result["away_travel_miles"],150)
        self.assertLess(result["away_travel_miles"],250)
        self.assertTrue(result["warnings"])

    def test_haversine_arena_distance_is_in_miles(self):
        distance=_haversine_miles(ARENA_COORDS["NY"],ARENA_COORDS["BKN"])
        self.assertGreater(distance,4)
        self.assertLess(distance,6)

    def test_monthly_scoreboard_fallback_finds_event_missing_from_daily_feed(self):
        target_day = date(2026, 11, 8)
        event = {
            "id": "fallback-123",
            # 00:30 UTC on Nov 9 is still Nov 8 in the NBA's Eastern schedule day.
            "date": "2026-11-09T00:30:00Z",
            "competitions": [{
                "date": "2026-11-09T00:30:00Z",
                "status": {"type": {"state": "pre", "completed": False}},
                "competitors": [
                    {"homeAway": "home", "team": {"abbreviation": "BOS", "displayName": "Boston Celtics"}},
                    {"homeAway": "away", "team": {"abbreviation": "NYK", "displayName": "New York Knicks"}},
                ],
            }],
        }
        with patch("nba.schedule.fetch_scoreboard", return_value=[]):
            with patch("nba.schedule.fetch_scoreboard_month", return_value=[event]):
                with patch("nba.schedule.time.sleep"):
                    result = build_context("BOS", "NYK", target_day, lookback_days=1)
        self.assertEqual(result["event"]["event_id"], "fallback-123")
        self.assertEqual(result["event"]["date"], target_day.isoformat())

    def test_rejects_missing_or_ambiguous_matchup(self):
        with patch("nba.schedule.fetch_scoreboard", return_value=[]):
            with patch("nba.schedule.fetch_scoreboard_month", return_value=[]):
                with patch("nba.schedule._event_row", return_value=None):
                    with patch("nba.schedule.time.sleep"):
                        with self.assertRaisesRegex(ValueError, "found 0"):
                            build_context("BOS", "NYK", date(2026, 11, 8), lookback_days=1)

if __name__ == "__main__":
    unittest.main()
