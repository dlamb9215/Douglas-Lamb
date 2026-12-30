import unittest

from nba.injuries import parse_report_text, latest_report_url
from datetime import date
from unittest.mock import patch

class TestNBAOfficialInjuries(unittest.TestCase):
    def test_parses_official_pdf_table_rows_and_empty_injury_team(self):
        from nba.injuries import parse_report_tables
        tables = [[
            ["Date", "Time", "Matchup", "Team", "Player", "Status", "Reason"],
            ["11/19/2026", "08:00 (ET)", "NYK@MIN", "Minnesota Timberwolves", "Clark, Jaylen", "Out", "Hamstring"],
            ["11/19/2026", "08:00 (ET)", "NYK@MIN", "Minnesota Timberwolves", "DiVincenzo, Donte", "Out", "Achilles"],
            ["11/19/2026", "08:00 (ET)", "NYK@MIN", "Minnesota Timberwolves", "Edwards, Anthony", "Out", "Knee"],
            ["", "", "", "", "Kuminga, Jonathan", "Questionable", "Shoulder"],
        ]]
        result = parse_report_tables(tables, {"NYK", "MIN"}, date(2026, 11, 19))
        self.assertTrue(result["target_game_found"])
        self.assertEqual(result["team_submission"], {"NY": "SUBMITTED", "MIN": "SUBMITTED"})
        self.assertEqual(
            {(row["team"], row["player"], row["status"]) for row in result["players"]},
            {("MIN", "Jaylen Clark", "Out"), ("MIN", "Donte DiVincenzo", "Out"),
             ("MIN", "Anthony Edwards", "Out"), ("MIN", "Jonathan Kuminga", "Questionable")}
        )

    def test_parses_matchup_table_without_repeated_game_date_column(self):
        from nba.injuries import parse_report_tables
        # The official report's later pages use a Game Time column and omit
        # Game Date; rowspan blanks must retain the exact matchup/team context.
        tables = [[
            ["Game Time (ET)", "Matchup", "Team", "Player", "Status", "Injury/Illness"],
            ["", "NYK@CHA", "New York Knicks", "Anunoby, OG", "Doubtful", "Hamstring"],
            ["", "", "", "Clarkson, Jordan", "Out", "Foot"],
            ["", "", "Charlotte Hornets", "Knueppel, Kon", "Out", "Hamstring"],
            ["", "", "", "McNeeley, Liam", "Out", "G League"],
        ]]
        result = parse_report_tables(tables, {"NYK", "CHA"}, date(2026, 12, 10))
        self.assertTrue(result["target_game_found"])
        self.assertTrue(result["explicit_team_rows_verified"])
        self.assertEqual(result["team_submission"], {"NY": "SUBMITTED", "CHA": "SUBMITTED"})
        self.assertEqual(
            {(row["team"], row["player"], row["status"]) for row in result["players"]},
            {("NY", "OG Anunoby", "Doubtful"), ("NY", "Jordan Clarkson", "Out"),
             ("CHA", "Kon Knueppel", "Out"), ("CHA", "Liam McNeeley", "Out")}
        )

    def test_official_table_unsubmitted_marker_is_not_promoted(self):
        from nba.injuries import parse_report_tables
        tables = [[
            ["Date", "Time", "Matchup", "Team", "Player", "Status", "Reason"],
            ["11/19/2026", "08:00 (ET)", "NYK@MIN", "Minnesota Timberwolves", "Clark, Jaylen", "Out", "Hamstring"],
            ["11/19/2026", "08:00 (ET)", "NYK@MIN", "New York Knicks", "—", "—", "NOT YET SUBMITTED"],
        ]]
        result = parse_report_tables(tables, {"NYK", "MIN"}, date(2026, 11, 19))
        self.assertEqual(result["team_submission"]["NY"], "NOT YET SUBMITTED")
        self.assertEqual(result["team_submission"]["MIN"], "SUBMITTED")

    def test_parses_official_report_player_statuses_and_teams(self):
        sample = """Injury Report: 11/07/26 11:15 PM
Page 1 of 8
11/07/2026 05:00 (ET) DEN@IND Denver Nuggets DeRozan, DeMar Available Injury/Illness - Low Back Spasms
Strawther, Julian Out Injury/Illness - Left Knee Sprain
Indiana Pacers Furphy, Johnny Out Injury/Illness - Right ACL Repair
11/08/2026 08:00 (ET) NYK@CLE New York Knicks Hart, Josh Out Injury/Illness - Right Ankle Soreness
Cleveland Cavaliers Allen, Jarrett Out Injury/Illness - Right Knee Contusion
"""
        result = parse_report_text(sample, {"DEN", "IND"})
        self.assertEqual(len(result["players"]), 3)
        self.assertEqual(result["players"][0]["player"], "DeMar DeRozan")
        self.assertEqual(result["players"][0]["team"], "DEN")
        self.assertEqual(result["players"][0]["status"], "Available")
        self.assertEqual(result["team_submission"]["DEN"], "SUBMITTED")
        self.assertEqual(result["team_submission"]["IND"], "SUBMITTED")
        self.assertEqual(result["players"][1]["status"], "Out")
        self.assertEqual({row["team"] for row in result["players"]}, {"DEN", "IND"})

    def test_filters_injuries_to_exact_game_date_and_matchup(self):
        sample = """Injury Report: 11/18/26 06:45 PM
11/18/2026 07:00 (ET) HOU@IND Houston Rockets Capela, Clint Out Injury/Illness - Right Ankle Sprain
Indiana Pacers Haliburton, Tyrese Out Injury/Illness - Left Hamstring Strain
11/18/2026 08:00 (ET) MEM@CLE Memphis Grizzlies Jackson, GG Out Injury/Illness - Left Foot Fracture
Cleveland Cavaliers Mobley, Evan Out Injury/Illness - Left Great Toe Sprain
11/18/2026 08:00 (ET) GSW@DAL Golden State Warriors Butler III, Jimmy Out Injury/Illness - Right ACL Repair
Dallas Mavericks Lively II, Dereck Out Injury/Illness - Right Foot Surgery
11/19/2026 08:00 (ET) GSW@MEM Golden State Warriors NOT YET SUBMITTED
Memphis Grizzlies NOT YET SUBMITTED
"""
        result = parse_report_text(
            sample, {"GS", "MEM"}, date(2026, 11, 19)
        )
        self.assertEqual(result["players"], [])
        self.assertEqual(result["team_submission"], {
            "GS": "NOT YET SUBMITTED", "MEM": "NOT YET SUBMITTED"
        })

    def test_recovers_second_team_submission_marker_after_interleaved_game_header(self):
        sample = """11/19/2026 08:00 (ET) GSW@MEM Golden State Warriors NOT YET SUBMITTED
11/19/2026 08:00 (ET) LAC@SAS LA Clippers Beal, Bradley Out
Memphis Grizzlies NOT YET SUBMITTED
"""
        result = parse_report_text(sample, {"GS", "MEM"}, date(2026, 11, 19))
        self.assertEqual(result["team_submission"], {
            "GS": "NOT YET SUBMITTED", "MEM": "NOT YET SUBMITTED"
        })
        self.assertEqual(result["players"], [])

    def test_explicit_unsubmitted_markers_override_interleaved_pdf_rows(self):
        sample = """11/19/2026 08:00 (ET) GSW@MEM Golden State Warriors
NOT YET SUBMITTED
Memphis Grizzlies
NOT YET SUBMITTED
11/19/2026 08:00 (ET) LAC@SAS LA Clippers Beal, Bradley Out
11/19/2026 08:00 (ET) NYK@MIN Minnesota Timberwolves
Clark, Jaylen Out
DiVincenzo, Donte Out
Edwards, Anthony Out
"""
        result = parse_report_text(sample, {"GS", "MEM"}, date(2026, 11, 19))
        self.assertEqual(result["team_submission"], {
            "GS": "NOT YET SUBMITTED", "MEM": "NOT YET SUBMITTED"
        })
        self.assertEqual(result["players"], [])

    def test_exact_matchup_injury_rows_are_kept(self):
        sample = """11/18/2026 08:00 (ET) GSW@DAL Golden State Warriors Butler III, Jimmy Out Injury/Illness - Right ACL Repair
Dallas Mavericks Lively II, Dereck Out Injury/Illness - Right Foot Surgery
11/19/2026 08:00 (ET) GSW@MEM Golden State Warriors Curry, Stephen Out Injury/Illness - Right Oblique Tear
Memphis Grizzlies Morant, Ja Out Injury/Illness - Left Hamstring Strain
"""
        result = parse_report_text(sample, {"GS", "MEM"}, date(2026, 11, 19))
        self.assertEqual(
            {(row["team"], row["player"]) for row in result["players"]},
            {("GS", "Stephen Curry"), ("MEM", "Ja Morant")}
        )

    def test_flags_team_not_yet_submitted(self):
        result = parse_report_text("Brooklyn Nets NOT YET SUBMITTED", {"BKN"})
        self.assertEqual(result["team_submission"]["BKN"], "NOT YET SUBMITTED")

    def test_selects_latest_report_not_after_game_date(self):
        html = """<a href="https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-11-07_10_45PM.pdf">old</a>
        <a href="https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-11-08_08_00AM.pdf">new</a>"""
        with patch("nba.injuries._get", return_value=html.encode()):
            url = latest_report_url(date(2026, 11, 8), 2027)
        self.assertIn("2026-11-08_08_00AM", url)

    def test_rejects_stale_report(self):
        html = """<a href="https://ak-static.cms.nba.com/referee/injury/Injury-Report_2026-11-05_10_45PM.pdf">old</a>"""
        with patch("nba.injuries._get", return_value=html.encode()):
            with self.assertRaisesRegex(RuntimeError, "No NBA official injury-report PDF"):
                latest_report_url(date(2026, 11, 8), 2027)

    def test_prefers_layout_extraction_when_plain_text_misses_team_headings(self):
        from nba.injuries import fetch_official_injuries
        class FakePage:
            def extract_text(self, extraction_mode=None):
                if extraction_mode == "layout":
                    return "11/12/2026 08:00 (ET) PHI@TOR Philadelphia 76ers\nEmbiid, Joel Available\nToronto Raptors\nBarnes, Scottie Out"
                return "garbled columns"
        class FakeReader:
            def __init__(self, stream):
                self.pages = [FakePage()]
        with (
            patch("nba.injuries.latest_report_url", return_value="https://example.test/report.pdf"),
            patch("nba.injuries._get", return_value=b"%PDF-test"),
            patch("nba.injuries.PdfReader", FakeReader),
        ):
            result = fetch_official_injuries(date(2026, 11, 12), "PHI", "TOR", 2027)
        self.assertEqual(result["source"], "NBA official injury report")
        self.assertEqual(result["pdf_text_extraction"], "text_extractor_consensus_failed")
        self.assertEqual(result["team_submission"], {"PHI": "SUBMITTED", "TOR": "SUBMITTED"})
        self.assertEqual(result["player_statuses"], [])
        self.assertFalse(result["player_statuses_verified"])
        self.assertTrue(any("could not be verified" in warning for warning in result["warnings"]))

    def test_drops_player_rows_for_teams_not_submitted_for_target_game(self):
        from nba.injuries import fetch_official_injuries
        class FakePage:
            def extract_text(self, extraction_mode=None):
                return "target game report"
        class FakeReader:
            def __init__(self, stream):
                self.pages = [FakePage()]
        parsed = {
            "players": [
                {"team": "GS", "player": "Austin Reaves", "status": "Out", "reason": ""},
                {"team": "MEM", "player": "Ja Morant", "status": "Out", "reason": ""},
            ],
            "team_submission": {
                "GS": "NOT YET SUBMITTED",
                "MEM": "SUBMITTED",
            },
        }
        with (
            patch("nba.injuries.latest_report_url", return_value="https://example.test/report.pdf"),
            patch("nba.injuries._get", return_value=b"%PDF-test"),
            patch("nba.injuries.PdfReader", FakeReader),
            patch("nba.injuries.parse_report_text", return_value=parsed),
        ):
            result = fetch_official_injuries(date(2026, 11, 19), "GSW", "MEM", 2027)
        self.assertEqual(result["player_statuses"], [])
        self.assertFalse(result["player_statuses_verified"])
        self.assertEqual(result["team_submission"]["GS"], "NOT YET SUBMITTED")

    def test_complete_structured_table_is_not_overridden_by_interleaved_text(self):
        import sys
        from types import SimpleNamespace
        from nba.injuries import fetch_official_injuries

        table = [
            ["Date", "Time", "Matchup", "Team", "Player", "Status", "Reason"],
            ["12/07/2026", "07:00 (ET)", "MIA@IND", "Indiana Pacers", "—", "—", ""],
            ["", "", "", "Miami Heat", "—", "—", ""],
        ]

        class FakePage:
            def extract_tables(self, table_settings=None):
                return [table]

        class FakeDocument:
            pages = [FakePage()]
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        fake_pdfplumber = SimpleNamespace(open=lambda stream: FakeDocument())
        with (
            patch("nba.injuries.latest_report_url", return_value="https://example.test/report.pdf"),
            patch("nba.injuries._get", return_value=b"%PDF-test"),
            patch.dict(sys.modules, {"pdfplumber": fake_pdfplumber}),
            patch("nba.injuries.parse_report_text") as text_parser,
        ):
            result = fetch_official_injuries(date(2026, 12, 7), "IND", "MIA", 2027)

        self.assertEqual(result["source"], "NBA official injury report")
        self.assertEqual(result["player_statuses"], [])
        self.assertTrue(result["player_statuses_verified"])
        self.assertEqual(result["team_submission"], {"IND": "SUBMITTED", "MIA": "SUBMITTED"})
        self.assertTrue(result["player_statuses_verified"])
        text_parser.assert_not_called()

    def test_ambiguous_structured_target_table_never_falls_back_to_interleaved_text(self):
        import sys
        from types import SimpleNamespace
        from nba.injuries import fetch_official_injuries

        # The PDF table extraction sees the exact date and matchup, but not
        # enough row structure to safely associate players with teams.
        ambiguous_table = [
            ["Report Date", "Matchup", "Text"],
            ["12/07/2026", "MIA@IND", "interleaved player columns"],
        ]

        class FakePage:
            def extract_tables(self, table_settings=None):
                return [ambiguous_table]

        class FakeDocument:
            pages = [FakePage()]
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False

        fake_pdfplumber = SimpleNamespace(open=lambda stream: FakeDocument())
        with (
            patch("nba.injuries.latest_report_url", return_value="https://example.test/report.pdf"),
            patch("nba.injuries._get", return_value=b"%PDF-test"),
            patch.dict(sys.modules, {"pdfplumber": fake_pdfplumber}),
            patch("nba.injuries.parse_report_text") as text_parser,
        ):
            result = fetch_official_injuries(date(2026, 12, 7), "IND", "MIA", 2027)

        self.assertEqual(result["pdf_text_extraction"], "text_extractor_consensus_failed")
        self.assertEqual(result["player_statuses"], [])
        self.assertFalse(result["player_statuses_verified"])
        self.assertTrue(any("could not be verified" in warning for warning in result["warnings"]))
        text_parser.assert_not_called()

    def test_recovers_team_heading_from_merged_colspan_cell_on_following_page(self):
        from nba.injuries import parse_report_tables
        tables = [
            [
                ["Game Date", "Game Time", "Matchup", "Team", "Player Name", "Current Status", "Reason"],
                ["12/14/2026", "07:00 (ET)", "TOR@CHA", "Toronto Raptors", "Barrett, RJ", "Out", "Hamstring"],
            ],
            [
                ["Time (ET)", "Matchup", "Team", "Player", "Status", "Reason"],
                ["—", "—", "—", "Charlotte Hornets", "", ""],
                ["", "", "", "Knueppel, Kon", "Out", "Hamstring"],
            ],
        ]
        result = parse_report_tables(tables, {"TOR", "CHA"}, date(2026, 12, 14))
        self.assertTrue(result["target_game_found"])
        self.assertTrue(result["explicit_team_rows_verified"])
        self.assertEqual(result["team_submission"], {"TOR": "SUBMITTED", "CHA": "SUBMITTED"})
        self.assertEqual(
            {(row["team"], row["player"], row["status"]) for row in result["players"]},
            {("TOR", "RJ Barrett", "Out"), ("CHA", "Kon Knueppel", "Out")},
        )

    def test_structured_injury_table_requires_explicit_rows_for_both_teams(self):
        from nba.injuries import parse_report_tables
        tables = [[
            ["Date", "Matchup", "Team", "Player", "Status", "Reason"],
            ["12/08/2026", "BOS@ATL", "Boston Celtics", "Example, Boston", "Out", "Ankle"],
        ]]
        result = parse_report_tables(tables, {"BOS", "ATL"}, date(2026, 12, 8))
        self.assertTrue(result["target_game_found"])
        self.assertFalse(result["explicit_team_rows_verified"])

    def test_uses_labeled_espn_fallback_when_official_site_is_blocked(self):
        import json
        payload = {"injuries": [{
            "team": {"abbreviation": "LAL"},
            "athlete": {"displayName": "Example Player"},
            "injury": {"status": "Out", "details": "ankle"}
        }]}
        with (
            patch("nba.injuries.latest_report_url", side_effect=RuntimeError("HTTP 403")),
            patch("nba.injuries._get", return_value=json.dumps(payload).encode()),
        ):
            from nba.injuries import fetch_official_injuries
            result = fetch_official_injuries(date(2026, 11, 9), "ATL", "LAL", 2027)
        self.assertIn("third-party fallback", result["source"])
        self.assertEqual(result["player_statuses"][0]["status"], "Out")
        self.assertEqual(result["player_statuses"][0]["team"], "LAL")
        self.assertFalse(result["player_statuses_verified"])
        self.assertTrue(any("Official NBA injury source unavailable" in w for w in result["warnings"]))

    def test_espn_fallback_parses_team_grouped_injury_feed(self):
        import json
        from nba.injuries import _espn_injury_fallback
        payload = {"injuries": [
            {"team": {"abbreviation": "SAS"}, "injuries": [
                {"athlete": {"displayName": "De'Aaron Fox"}, "status": "Out",
                 "details": "Ankle"},
                {"athlete": {"displayName": "Keldon Johnson"}, "status": {"name": "Out"}},
                {"athlete": {"displayName": "Victor Wembanyama"}, "status": "Available"},
            ]},
            {"team": {"abbreviation": "CHA"}, "injuries": [
                {"athlete": {"displayName": "Coby White"}, "status": "Out"},
                {"athlete": {"displayName": "LaMelo Ball"}, "status": "Questionable"},
            ]},
            {"team": {"abbreviation": "BOS"}, "injuries": [
                {"athlete": {"displayName": "Jayson Tatum"}, "status": "Out"},
            ]},
        ]}
        with patch("nba.injuries._get", return_value=json.dumps(payload).encode()):
            result = _espn_injury_fallback(date(2026, 12, 31), {"SA", "CHA"})
        actual = {(row["team"], row["player"], row["status"]) for row in result["player_statuses"]}
        self.assertEqual(actual, {
            ("SA", "De'Aaron Fox", "Out"),
            ("SA", "Keldon Johnson", "Out"),
            ("SA", "Victor Wembanyama", "Available"),
            ("CHA", "Coby White", "Out"),
            ("CHA", "LaMelo Ball", "Questionable"),
        })
        self.assertFalse(result["player_statuses_verified"])

    def test_espn_fallback_parses_flat_player_rows_and_deduplicates(self):
        import json
        from nba.injuries import _espn_injury_fallback
        payload = {"injuries": [
            {"team": {"abbreviation": "SAS"},
             "athlete": {"displayName": "Example Player"},
             "injury": {"status": "Out", "details": "ankle"}},
            {"team": {"abbreviation": "SAS"},
             "athlete": {"displayName": "Example Player"},
             "status": "Out"},
        ]}
        with patch("nba.injuries._get", return_value=json.dumps(payload).encode()):
            result = _espn_injury_fallback(date(2026, 12, 31), {"SA"})
        self.assertEqual(len(result["player_statuses"]), 1)
        self.assertEqual(result["player_statuses"][0]["status"], "Out")

    def test_espn_fallback_does_not_treat_unknown_status_as_available(self):
        import json
        from nba.injuries import _espn_injury_fallback
        payload = {"injuries": [{
            "team": {"abbreviation": "ATL"},
            "athlete": {"displayName": "Example Player"},
            "injury": {"status": "Limited"}
        }]}
        with patch("nba.injuries._get", return_value=json.dumps(payload).encode()):
            result = _espn_injury_fallback(date(2026, 11, 9), {"ATL"})
        self.assertEqual(result["player_statuses"][0]["status"], "Limited")

    def test_structured_target_hint_normalizes_whitespace_and_detects_matchup(self):
        from nba.injuries import _tables_contain_target_game
        tables = [[
            ["Report Date", "Matchup", "Other"],
            ["12/08/2026", "BOS @ ATL", "columns extracted separately"],
        ]]
        self.assertTrue(
            _tables_contain_target_game(tables, {"BOS", "ATL"}, date(2026, 12, 8))
        )

    def test_explicit_team_cell_alias_is_resolved_and_unknown_team_is_not_inherited(self):
        from nba.injuries import parse_report_tables
        tables = [[
            ["Date", "Matchup", "Team", "Player", "Status", "Reason"],
            ["12/08/2026", "BOS@ATL", "Boston Celtics", "Example, Boston", "Out", "Ankle"],
            ["", "", "ATL", "Example, Atlanta", "Questionable", "Knee"],
            ["", "", "UNKNOWN TEAM", "Example, Misassigned", "Out", "Shoulder"],
            ["", "", "Atlanta Hawks", "Example, Atlanta Two", "Probable", "Rest"],
        ]]
        result = parse_report_tables(tables, {"ATL", "BOS"}, date(2026, 12, 8))
        self.assertEqual(
            {(row["team"], row["player"]) for row in result["players"]},
            {("BOS", "Boston Example"), ("ATL", "Atlanta Example"),
             ("ATL", "Atlanta Two Example")},
        )
        self.assertNotIn("Misassigned Example", {row["player"] for row in result["players"]})


    def test_parses_split_header_and_merged_team_cells_for_both_matchup_teams(self):
        from nba.injuries import parse_report_tables
        tables = [[
            ["Game Date", "Game Time", "Matchup", "Team", "Player", "Current", ""],
            ["", "", "", "", "", "Status", "Injury/Illness"],
            ["12/14/2026", "07:00 PM (ET)", "BKN@DET", "", "Detroit Pistons", "", ""],
            ["", "", "", "", "Cunningham, Cade", "Out", "Ankle"],
            ["", "", "", "", "Duren, Jalen", "Doubtful", "Knee"],
            ["", "", "", "", "Brooklyn Nets", "", ""],
            ["", "", "", "", "Thomas, Cam", "Questionable", "Hamstring"],
        ]]
        result = parse_report_tables(tables, {"BKN", "DET"}, date(2026, 12, 14))
        self.assertTrue(result["target_game_found"])
        self.assertTrue(result["explicit_team_rows_verified"])
        self.assertEqual(result["team_submission"], {"DET": "SUBMITTED", "BKN": "SUBMITTED"})
        self.assertEqual(
            {(row["team"], row["player"], row["status"]) for row in result["players"]},
            {("DET", "Cade Cunningham", "Out"),
             ("DET", "Jalen Duren", "Doubtful"),
             ("BKN", "Cam Thomas", "Questionable")},
        )

    def test_unknown_team_cell_does_not_inherit_prior_team_after_split_header(self):
        from nba.injuries import parse_report_tables
        tables = [[
            ["Date", "Matchup", "Team", "Player", "Status", "Reason"],
            ["12/14/2026", "BKN@DET", "Detroit Pistons", "Cunningham, Cade", "Out", "Ankle"],
            ["", "", "UNRECOGNIZED TEAM", "Wrong, Player", "Out", "Knee"],
        ]]
        result = parse_report_tables(tables, {"BKN", "DET"}, date(2026, 12, 14))
        self.assertEqual(
            [(row["team"], row["player"]) for row in result["players"]],
            [("DET", "Cade Cunningham")],
        )


    def test_accepts_independent_text_extractor_consensus_for_exact_matchup(self):
        from nba.injuries import _verified_text_consensus
        sample = """12/14/2026 07:00 (ET) BKN@DET
Brooklyn Nets Thomas, Cam Out Hamstring
Detroit Pistons Cunningham, Cade Out Ankle
"""
        parsed = parse_report_text(sample, {"BKN", "DET"}, date(2026, 12, 14))
        result = _verified_text_consensus(
            [("pypdf_layout", sample, parsed), ("pdfplumber_layout", sample, parsed)],
            {"BKN", "DET"},
        )
        self.assertIsNotNone(result)
        self.assertTrue(result["explicit_team_rows_verified"])
        self.assertEqual(set(result["text_extractor_consensus"]), {"pypdf", "pdfplumber"})
        self.assertEqual(
            {(row["team"], row["player"], row["status"]) for row in result["players"]},
            {("BKN", "Cam Thomas", "Out"), ("DET", "Cade Cunningham", "Out")},
        )

    def test_rejects_text_extractors_when_player_team_rows_disagree(self):
        from nba.injuries import _verified_text_consensus
        first = """12/14/2026 07:00 (ET) BKN@DET
Brooklyn Nets Thomas, Cam Out Hamstring
Detroit Pistons Cunningham, Cade Out Ankle
"""
        second = """12/14/2026 07:00 (ET) BKN@DET
Brooklyn Nets Thomas, Cam Out Hamstring
Detroit Pistons Cunningham, Cade Questionable Ankle
"""
        one = parse_report_text(first, {"BKN", "DET"}, date(2026, 12, 14))
        two = parse_report_text(second, {"BKN", "DET"}, date(2026, 12, 14))
        result = _verified_text_consensus(
            [("pypdf_layout", first, one), ("pdfplumber_layout", second, two)],
            {"BKN", "DET"},
        )
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
