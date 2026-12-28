import json
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from nfl_slate_runner import run_slate


class NFLFullSlateRunnerTests(unittest.TestCase):
    def _mock_command(self, captured):
        def run(args, env=None):
            captured.append(list(args))
            if "matchup_player_pipeline.py" in args:
                output = Path(args[args.index("--output") + 1])
                output.parent.mkdir(parents=True, exist_ok=True)
                confirmation_path = Path(args[args.index("--confirmations") + 1])
                confirmed = 0 if confirmation_path.name.startswith("unconfirmed") else 5
                output.write_text(json.dumps({
                    "eligible_players": 7,
                    "confirmed_players": confirmed,
                    "anytime_touchdown_85_plus": [],
                }), encoding="utf-8")
            elif "nfl_prop_report.py" in args:
                output = Path(args[args.index("--output") + 1])
                output.write_text("report", encoding="utf-8")
            return "ok"

        return run

    def test_per_game_confirmation_and_injury_payload_are_passed_to_both_pipelines(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            confirmations = root / "confirmations"
            impacts = root / "impacts"
            confirmations.mkdir()
            impacts.mkdir()
            confirmation_file = confirmations / "mia-at-buf.json"
            impact_file = impacts / "mia-at-buf.json"
            confirmation_file.write_text("{}", encoding="utf-8")
            impact_file.write_text("{}", encoding="utf-8")
            captured = []

            with (
                patch("nfl_slate_runner.fetch_games", return_value=[("BUF", "MIA")]),
                patch("nfl_slate_runner.run_command", side_effect=self._mock_command(captured)),
            ):
                result = run_slate(
                    date(2026, 12, 27), 100000, root / "output",
                    confirmations, impacts,
                )

            team_args = next(args for args in captured if "main.py" in args)
            prop_args = next(args for args in captured if "matchup_player_pipeline.py" in args)
            self.assertIn(str(confirmation_file), team_args)
            self.assertIn(str(impact_file), team_args)
            self.assertIn(str(confirmation_file), prop_args)
            self.assertEqual(result["games_completed"], 1)
            row = result["results"][0]
            self.assertEqual(row["confirmed_players"], 5)
            self.assertEqual(row["provisional_players"], 2)
            self.assertEqual(
                row["player_projection_readiness"],
                "PARTIALLY_CONFIRMED — REMAINING PLAYERS PROVISIONAL",
            )
            self.assertEqual(row["game_day_confirmation_source"], "official per-game confirmation file")
            self.assertTrue(row["team_score_injury_adjustment_applied"])

    def test_per_game_pregame_qb_context_is_passed_to_team_simulator(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            context_dir = root / "pregame"
            context_dir.mkdir()
            context_file = context_dir / "mia-at-buf.json"
            context_file.write_text(json.dumps({
                "home": "BUF", "away": "MIA",
                "teams": {"BUF": {}, "MIA": {}},
            }), encoding="utf-8")
            captured = []
            with (
                patch("nfl_slate_runner.fetch_games", return_value=[("BUF", "MIA")]),
                patch("nfl_slate_runner.run_command", side_effect=self._mock_command(captured)),
            ):
                result = run_slate(
                    date(2026, 12, 27), 100000, root / "output",
                    pregame_context_dir=context_dir,
                )
            team_args = next(args for args in captured if "main.py" in args)
            self.assertIn("--pregame-report", team_args)
            self.assertEqual(team_args[team_args.index("--pregame-report") + 1], str(context_file))
            prop_args = next(args for args in captured if "matchup_player_pipeline.py" in args)
            self.assertIn("--pregame-report", prop_args)
            self.assertEqual(prop_args[prop_args.index("--pregame-report") + 1], str(context_file))
            self.assertEqual(
                result["results"][0]["pregame_qb_context_status"],
                "supplied for QB availability gate only; no scoring adjustment applied",
            )

    def test_optional_prop_ledger_receives_verified_espn_event_and_kickoff(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            captured = []
            details = [{
                "home":"BUF","away":"MIA","event_id":"401999999",
                "kickoff_utc":"2026-12-27T18:00:00Z",
            }]
            with (
                patch("nfl_slate_runner.fetch_game_details", return_value=details),
                patch("nfl_slate_runner.run_command", side_effect=self._mock_command(captured)),
            ):
                run_slate(
                    date(2026, 12, 27), 100000, root / "output",
                    prop_ledger_path=root / "player-props.csv",
                )
            prop_args = next(args for args in captured if "matchup_player_pipeline.py" in args)
            self.assertIn("--prop-ledger", prop_args)
            self.assertEqual(prop_args[prop_args.index("--event-id") + 1], "401999999")
            self.assertEqual(
                prop_args[prop_args.index("--kickoff-utc") + 1],
                "2026-12-27T18:00:00Z",
            )

    def test_missing_game_confirmation_uses_placeholder_and_stays_provisional(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            captured = []
            with (
                patch("nfl_slate_runner.fetch_games", return_value=[("BUF", "MIA")]),
                patch("nfl_slate_runner.run_command", side_effect=self._mock_command(captured)),
            ):
                result = run_slate(date(2026, 12, 27), 100000, root / "output")

            team_args = next(args for args in captured if "main.py" in args)
            confirmation_path = Path(team_args[team_args.index("--game-day-confirmations") + 1])
            self.assertTrue(confirmation_path.name.startswith("unconfirmed"))
            self.assertEqual(result["results"][0]["game_day_confirmation_source"], "placeholder — provisional only")
            self.assertEqual(
                result["results"][0]["player_projection_readiness"],
                "PROVISIONAL — NO OFFICIALLY CONFIRMED ACTIVE STARTERS",
            )
            self.assertEqual(result["results"][0]["provisional_players"], 7)
            self.assertFalse(result["results"][0]["team_score_injury_adjustment_applied"])


if __name__ == "__main__":
    unittest.main()
