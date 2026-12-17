import unittest
import json
import tempfile
from datetime import date
from pathlib import Path
from nba.simulator import TeamStats, matchup_projection, simulate, implied_probability, no_vig_probabilities, expected_value_per_100, _decision, quarantine_untrusted_injury_rows, _optional_matchup_odds, team_comparison

def team(code, **updates):
    d={"name":code,"games_played":10,"pace":99,"off_rating":115,"def_rating":112,
       "efg_pct":.54,"tov_pct":.135,"orb_pct":.265,"ft_rate":.25,
       "opp_efg_pct":.54,"opp_tov_pct":.135,"opp_orb_pct":.265,"opp_ft_rate":.25}
    d.update(updates)
    return TeamStats.from_dict(code,d)

class TestNBAEngine(unittest.TestCase):
    def test_missing_odds_event_does_not_abort_matchup(self):
        from unittest.mock import patch
        with patch("nba.odds.matchup_odds", side_effect=RuntimeError("event not posted")):
            result = _optional_matchup_odds("San Antonio Spurs", "LA Clippers")
        self.assertEqual(result["status"], "unavailable")
        self.assertIn("event not posted", result["error"])
        self.assertIn("simulation-only", result["warning"])

    def test_recent_historical_features_are_blended_only_with_minimum_sample(self):
        from nba.simulator import load_team_stats
        with tempfile.TemporaryDirectory() as folder:
            base={"name":"Team","games_played":20,"pace":99,"off_rating":115,"def_rating":112,
                  "efg_pct":.54,"tov_pct":.135,"orb_pct":.265,"ft_rate":.25,
                  "opp_efg_pct":.54,"opp_tov_pct":.135,"opp_orb_pct":.265,"opp_ft_rate":.25}
            teams={"BOS":dict(base)}
            for i in range(29):
                teams[f"X{i:02d}"]=dict(base)
            data_path=Path(folder)/"team_stats.json"
            history_path=Path(folder)/"historical_edges.json"
            data_path.write_text(json.dumps({"teams":teams}),encoding="utf-8")
            history_path.write_text(json.dumps({
                "status":"ready","as_of":date.today().isoformat(),
                "teams":{"BOS":{
                    "last_20":{"advanced_metric_games":10,"pace_est":101,
                        "off_rating":120,"def_rating":110,"efg_pct":.64,"score_sd":14,
                        "three_pa_rate":.48,"fg3_pct":.37,"opp_three_pa_rate":.42,"opp_fg3_pct":.35},
                    "home":{"advanced_metric_games":10,"off_rating":125,"def_rating":105},
                    "away":{"advanced_metric_games":10,"off_rating":108,"def_rating":118}
                }}
            }),encoding="utf-8")
            loaded,meta=load_team_stats(data_path,history_path)
        self.assertEqual(meta["historical_features"]["status"],"applied")
        self.assertEqual(meta["historical_features"]["teams_adjusted"],1)
        self.assertAlmostEqual(loaded["BOS"].recent_pace,101)
        self.assertAlmostEqual(loaded["BOS"].efg_pct,.55)
        self.assertAlmostEqual(loaded["BOS"].three_pa_rate,.48)
        self.assertAlmostEqual(loaded["BOS"].fg3_pct,.37)
        self.assertAlmostEqual(loaded["BOS"].score_sd,12.75)
        self.assertAlmostEqual(loaded["BOS"].home_off_rating,116.333333,places=5)
        self.assertAlmostEqual(loaded["BOS"].road_def_rating,112.8,places=5)
        self.assertEqual(meta["historical_features"]["venue_adjusted"],1)

    def test_team_comparison_reports_source_backed_metrics_and_units(self):
        comparison=team_comparison(team("BOS",efg_pct=.56),team("NYK",efg_pct=.52))
        self.assertEqual(comparison["home"]["abbreviation"],"BOS")
        self.assertAlmostEqual(comparison["home"]["efg_pct"],56.0)
        self.assertAlmostEqual(comparison["away"]["efg_pct"],52.0)
        self.assertEqual(comparison["units"]["ratings"],"points per 100 possessions")
        self.assertIn("not a ranking",comparison["note"])

    def test_projection(self):
        r=matchup_projection(team("BOS"),team("NYK"))
        self.assertGreater(r["home_points"],0)
        self.assertGreater(r["total_points"],r["home_points"])

    def test_neutral_site_removes_home_court_advantage(self):
        home, away = team("BOS"), team("NYK")
        regular = matchup_projection(home, away)
        neutral = matchup_projection(home, away, neutral_site=True)
        self.assertAlmostEqual(regular["home_court_points"], 1.35)
        self.assertEqual(neutral["home_court_points"], 0.0)
        self.assertAlmostEqual(regular["home_margin"] - neutral["home_margin"], 1.35 * regular["pace"] / 100, places=6)
    def test_market_probabilities(self):
        r=simulate(team("BOS"),team("NYK"),25000,7,-2.5,220.5)
        for k in ("home_cover","away_cover","over","under"):
            self.assertGreaterEqual(r[k],0); self.assertLessEqual(r[k],100)
        self.assertAlmostEqual(r["home_cover"]+r["away_cover"]+r["spread_push"],100,places=6)
        self.assertAlmostEqual(r["over"]+r["under"]+r["total_push"],100,places=6)
        self.assertIn("home_win",r)
        self.assertIn("away_win",r)
        self.assertAlmostEqual(r["home_win"]+r["away_win"],100,places=6)
        self.assertEqual(r["win_tie"],0)
        self.assertEqual(len(r["home_win_ci"]),2)
        self.assertLessEqual(r["home_win_ci"][0],r["home_win"])
        self.assertGreaterEqual(r["home_win_ci"][1],r["home_win"])
    def test_seed_reproducible(self):
        self.assertEqual(simulate(team("BOS"),team("NYK"),5000,123),simulate(team("BOS"),team("NYK"),5000,123))
    def test_different_seed(self):
        self.assertNotEqual(simulate(team("BOS"),team("NYK"),5000,123),simulate(team("BOS"),team("NYK"),5000,456))
    def test_invalid_pace(self):
        with self.assertRaises(ValueError): team("BAD",pace=150)
    def test_percent_normalization(self):
        self.assertAlmostEqual(team("BOS",efg_pct=54).efg_pct,.54)
    def test_first_half_outputs(self):
        r=simulate(team("BOS"),team("NYK"),10000,1,spread=-2.5,total=220.5)
        self.assertGreater(r["first_half"]["home_avg"],0)
        self.assertIn("home_cover",r["first_half"])
        self.assertIn("over",r["first_half"])
        self.assertIn("home_win",r["first_half"])
        self.assertIn("away_win",r["first_half"])
        self.assertIn("tie",r["first_half"])
        self.assertEqual(len(r["first_half"]["home_win_ci"]),2)
        self.assertEqual(len(r["first_half"]["away_win_ci"]),2)
        self.assertAlmostEqual(r["first_half"]["home_win"]+r["first_half"]["away_win"]+r["first_half"]["tie"],100,places=6)
        self.assertAlmostEqual(r["first_half"]["home_cover"]+r["first_half"]["away_cover"]+r["first_half"]["spread_push"],100,places=6)
        self.assertAlmostEqual(r["first_half"]["over"]+r["first_half"]["under"]+r["first_half"]["total_push"],100,places=6)
        self.assertEqual(len(r["home_cover_ci"]),2)
        self.assertLess(r["home_cover_ci"][0],r["home_cover_ci"][1])
    def test_odds_conversion(self):
        self.assertAlmostEqual(implied_probability(-110),110/210)
        self.assertAlmostEqual(implied_probability(150),.4)
        with self.assertRaises(ValueError): implied_probability(0)
    def test_zero_trials(self):
        with self.assertRaises(ValueError): simulate(team("BOS"),team("NYK"),0)
    def test_rest_travel_and_injury_inputs_change_projection(self):
        h,w=team("BOS"),team("NYK")
        base=matchup_projection(h,w)
        changed=matchup_projection(h,w,home_rest=0,away_rest=3,home_travel=2000,home_injury_points=-4)
        self.assertLess(changed["home_points"],base["home_points"])
        self.assertGreater(changed["away_points"],base["away_points"])
    def test_recent_pace_uses_season_baseline_when_one_team_has_no_recent_sample(self):
        h=team("BOS",recent_pace=105)
        w=team("NYK",recent_pace=None)
        result=matchup_projection(h,w)
        expected=.8*99+.2*((105+99)/2)
        self.assertAlmostEqual(result["pace"],expected)

    def test_recent_form_and_venue_features_are_supported(self):
        h=team("BOS",recent_off_rating=120,home_off_rating=119)
        w=team("NYK",recent_off_rating=110,road_def_rating=115)
        r=matchup_projection(h,w)
        self.assertGreater(r["home_points"],0)
    def test_three_point_shot_profile_is_used_conservatively(self):
        h=team("BOS",three_pa_rate=.50,fg3_pct=.40)
        w=team("NYK",opp_three_pa_rate=.44,opp_fg3_pct=.39)
        baseline=matchup_projection(team("BOS"),team("NYK"))
        adjusted=matchup_projection(h,w)
        self.assertGreater(adjusted["home_points"],baseline["home_points"])
        self.assertLess(adjusted["home_points"]-baseline["home_points"],2.0)
    def test_no_vig_market_probabilities(self):
        r=no_vig_probabilities(-110,-110)
        self.assertAlmostEqual(r["home"],.5)
        self.assertAlmostEqual(r["away"],.5)
        self.assertGreater(r["market_hold"],0)

    def test_expected_value_per_100(self):
        self.assertAlmostEqual(expected_value_per_100(.5,-100),0)
        self.assertAlmostEqual(expected_value_per_100(.45,-110,.10),-4.090909,places=2)
        self.assertAlmostEqual(expected_value_per_100(.5,-110,.05),0.454545,places=2)
        with self.assertRaises(ValueError): expected_value_per_100(.8,-110,.3)
        self.assertAlmostEqual(expected_value_per_100(.5,100),0)
        with self.assertRaises(ValueError): expected_value_per_100(1.1,-110)
        with self.assertRaises(ValueError): expected_value_per_100(.5,0)
    def test_decision_requires_probability_and_line_edge(self):
        self.assertEqual(_decision(58,2),"LEAN")
        self.assertEqual(_decision(54,4),"PASS")
        self.assertEqual(_decision(60,.5),"PASS")

    def test_quarantines_players_assigned_to_the_wrong_team(self):
        from unittest.mock import patch
        context = {
            "player_statuses": [
                {"team": "MIN", "player": "Joan Beringer", "status": "Available"},
                {"team": "MIN", "player": "Jayden Quaintance", "status": "Out"},
            ],
            "team_submission": {"MIN": "SUBMITTED", "NY": "SUBMITTED"},
            "report_url": "https://example.test/report.pdf",
            "warnings": [],
        }
        validation = {
            "status": "failed",
            "mismatches": [{"team": "MIN", "player": "Jayden Quaintance"}],
        }
        with patch("nba.data_hub.validate_injury_roster_consistency", return_value=validation):
            result = quarantine_untrusted_injury_rows(context, "MIN", "NYK")
        self.assertEqual([row["player"] for row in result["player_statuses"]], ["Joan Beringer"])
        self.assertEqual([row["player"] for row in result["untrusted_player_statuses"]], ["Jayden Quaintance"])
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["roster_validation"]["status"], "failed")


if __name__ == "__main__":
    unittest.main()
