"""Run every NFL matchup on an ESPN scoreboard date and publish per-game reports.

Player props and anytime-TD estimates remain research-only unless official
game-day confirmations, current markets and historical calibration gates pass.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone
from pathlib import Path

SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"


def _fetch_scoreboard_events(game_date: date) -> list[dict]:
    query = urllib.parse.urlencode({"dates": game_date.strftime("%Y%m%d")})
    request = urllib.request.Request(
        f"{SCOREBOARD}?{query}",
        headers={"Accept": "application/json", "User-Agent": "DougEliteSimulator/1.0"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        payload = json.loads(response.read().decode("utf-8"))
    games = []
    for event in payload.get("events", []):
        competitions = event.get("competitions") or []
        if not competitions:
            continue
        competitors = competitions[0].get("competitors") or []
        teams = {
            item.get("homeAway"): (item.get("team") or {}).get("abbreviation")
            for item in competitors
        }
        home, away = teams.get("home"), teams.get("away")
        if home and away:
            games.append({
                "home": str(home).upper(), "away": str(away).upper(),
                "event_id": str(event.get("id") or ""),
                "kickoff_utc": str(event.get("date") or ""),
            })
    if not games:
        raise RuntimeError(f"ESPN returned no NFL games for {game_date}; refusing to publish an empty slate.")
    return games


def fetch_game_details(game_date: date) -> list[dict]:
    """Return ESPN matchup identity and kickoff timestamps for audit ledgers."""
    return _fetch_scoreboard_events(game_date)


def fetch_games(game_date: date) -> list[tuple[str, str]]:
    """Compatibility matchup list used by existing callers."""
    return [(game["home"], game["away"]) for game in _fetch_scoreboard_events(game_date)]


def run_command(args: list[str], env: dict[str, str] | None = None) -> str:
    result = subprocess.run(args, text=True, capture_output=True, env=env, check=False)
    output = (result.stdout or "") + (("\n" + result.stderr) if result.stderr else "")
    if result.returncode:
        raise RuntimeError(f"Command failed ({result.returncode}): {' '.join(args)}\n{output[-3000:]}")
    return output


def run_slate(game_date: date, trials: int, output_dir: Path,
              confirmations_dir: Path | None = None,
              availability_impacts_dir: Path | None = None,
              prop_ledger_path: Path | None = None,
              pregame_context_dir: Path | None = None) -> dict:
    if prop_ledger_path is not None:
        games = fetch_game_details(game_date)
    else:
        games = [
            {"home": home, "away": away, "event_id": "", "kickoff_utc": ""}
            for home, away in fetch_games(game_date)
        ]
    output_dir.mkdir(parents=True, exist_ok=True)
    confirmation_path = output_dir / "unconfirmed-game-day.json"
    confirmation_path.write_text(json.dumps({
        "source": "No official game-day confirmation payload supplied; projection-only placeholder.",
        "source_url": "",
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "all_inactives_reviewed": False,
        "players": [],
    }, indent=2), encoding="utf-8")

    results = []
    for index, game in enumerate(games, 1):
        home, away = game["home"], game["away"]
        folder = output_dir / f"{index:02d}-{away.lower()}-at-{home.lower()}"
        folder.mkdir(parents=True, exist_ok=True)
        row = {"home": home, "away": away, "status": "failed"}
        try:
            game_confirmation_path = (
                confirmations_dir / f"{away.lower()}-at-{home.lower()}.json"
                if confirmations_dir is not None else None
            )
            if game_confirmation_path is None or not game_confirmation_path.is_file():
                game_confirmation_path = confirmation_path
            team_args = [
                sys.executable, "main.py", "--home", home, "--away", away,
                "--trials", str(trials),
                "--game-day-confirmations", str(game_confirmation_path),
            ]
            pregame_context_path = (
                pregame_context_dir / f"{away.lower()}-at-{home.lower()}.json"
                if pregame_context_dir is not None else None
            )
            if pregame_context_path is not None and pregame_context_path.is_file():
                team_args.extend(["--pregame-report", str(pregame_context_path)])
            availability_impact_path = (
                availability_impacts_dir / f"{away.lower()}-at-{home.lower()}.json"
                if availability_impacts_dir is not None else None
            )
            if availability_impact_path is not None and availability_impact_path.is_file():
                team_args.extend(["--availability-impact-json", str(availability_impact_path)])
            team_output = run_command(team_args)
            (folder / "team-simulation.txt").write_text(team_output, encoding="utf-8")
            report_path = folder / "player-props.json"
            prop_args = [
                sys.executable, "matchup_player_pipeline.py",
                "--home", home, "--away", away,
                "--pool", "player_pool.json",
                "--confirmations", str(game_confirmation_path),
                "--team-stats", "nfl_team_stats.json",
                "--trials", str(trials),
                "--game-date", game_date.isoformat(),
                "--output", str(report_path),
            ]
            if pregame_context_path is not None and pregame_context_path.is_file():
                prop_args.extend(["--pregame-report", str(pregame_context_path)])
            if prop_ledger_path is not None and game.get("event_id") and game.get("kickoff_utc"):
                prop_args.extend([
                    "--prop-ledger", str(prop_ledger_path),
                    "--event-id", str(game["event_id"]),
                    "--kickoff-utc", str(game["kickoff_utc"]),
                ])
            prop_output = run_command(prop_args)
            (folder / "player-prop-status.txt").write_text(prop_output, encoding="utf-8")
            readable = run_command([
                sys.executable, "nfl_prop_report.py",
                "--input", str(report_path),
                "--output", str(folder / "player-props-85-plus.txt"),
            ])
            (folder / "player-props-85-plus.txt").write_text(readable, encoding="utf-8")
            report = json.loads(report_path.read_text(encoding="utf-8"))
            projected_players = int(report.get("eligible_players", 0) or 0)
            confirmed_players = int(report.get("confirmed_players", 0) or 0)
            official_confirmation_file = game_confirmation_path != confirmation_path
            row.update({
                "status": "completed",
                "projected_players": projected_players,
                "confirmed_players": confirmed_players,
                "provisional_players": max(0, projected_players - confirmed_players),
                "player_projection_readiness": (
                    "PARTIALLY_CONFIRMED — REMAINING PLAYERS PROVISIONAL"
                    if official_confirmation_file and confirmed_players > 0 and confirmed_players < projected_players
                    else "OFFICIAL STARTERS CONFIRMED"
                    if official_confirmation_file and confirmed_players > 0
                    else "PROVISIONAL — NO OFFICIALLY CONFIRMED ACTIVE STARTERS"
                ),
                "game_day_confirmation_source": (
                    "official per-game confirmation file" if official_confirmation_file
                    else "placeholder — provisional only"
                ),
                "pregame_qb_context_status": (
                    "supplied for QB availability gate only; no scoring adjustment applied"
                    if pregame_context_path is not None and pregame_context_path.is_file()
                    else "not supplied — QB availability gate unavailable"
                ),
                "team_score_injury_adjustment_applied": availability_impact_path is not None and availability_impact_path.is_file(),
                "qualifying_anytime_touchdowns": report.get("anytime_touchdown_85_plus", []),
                "player_prop_ledger": report.get("player_prop_ledger"),
                "prop_ledger_status": (
                    "rejected: " + str(report["player_prop_ledger"].get("error", "validation failed"))
                    if report.get("player_prop_ledger", {}).get("status") == "rejected" else
                    "recorded" if report.get("player_prop_ledger", {}).get("records_considered", 0) > 0 else
                    "no sportsbook-lined props to archive" if report.get("player_prop_ledger") else
                    "skipped — missing ESPN event ID or kickoff" if prop_ledger_path is not None else
                    "disabled"
                ),
                "report": str(report_path.relative_to(output_dir)),
            })
        except Exception as exc:
            row["error"] = f"{type(exc).__name__}: {exc}"
        results.append(row)
        print(f"{away} at {home}: {row['status']}", flush=True)

    payload = {
        "date": game_date.isoformat(),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "schedule_source": "ESPN public NFL scoreboard",
        "games_found": len(games),
        "games_completed": sum(item["status"] == "completed" for item in results),
        "games_failed": sum(item["status"] != "completed" for item in results),
        "games_with_official_confirmation_files": sum(
            item.get("game_day_confirmation_source") == "official per-game confirmation file"
            for item in results
        ),
        "games_without_official_confirmation_files": sum(
            item.get("game_day_confirmation_source") != "official per-game confirmation file"
            for item in results
        ),
        "games_with_zero_confirmed_active_starters": sum(
            item.get("confirmed_players", 0) == 0 for item in results
            if item.get("status") == "completed"
        ),
        "trials_per_game_and_priced_prop": trials,
        "minimum_display_probability": 85.0,
        "results": results,
        "important_note": (
            "NFL player projections are provisional until official game-day active/inactive "
            "confirmations are supplied. Anytime-TD estimates use recent rushing/receiving "
            "touchdown rates and are not calibrated or sportsbook-priced."
        ),
    }
    (output_dir / "nfl-slate-results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    summary = [
        f"# Doug's Elite NFL Simulator — {game_date.isoformat()}",
        f"Games found: {payload['games_found']} | Completed: {payload['games_completed']} | Failed: {payload['games_failed']}",
        f"Official confirmation files: {payload['games_with_official_confirmation_files']} | Missing: {payload['games_without_official_confirmation_files']} | Zero confirmed starters: {payload['games_with_zero_confirmed_active_starters']}",
        f"Trials: {trials:,} | Display threshold: 85%+ only",
        "Completed simulation status does not mean player availability is confirmed or props are bet-eligible.",
        "",
    ]
    for item in results:
        summary.extend([f"## {item['away']} at {item['home']}", f"Status: {item['status']}"])
        if item["status"] == "completed":
            td = item.get("qualifying_anytime_touchdowns") or []
            summary.append("Anytime TD 85%+: " + (
                ", ".join(f"{p.get('player')} ({p.get('probability')}%)" for p in td)
                if td else "None qualified"
            ))
            summary.append(
                f"Player readiness: {item.get('player_projection_readiness', 'PROVISIONAL — STATUS NOT VERIFIED')} "
                f"| officially confirmed: {item.get('confirmed_players', 0)} "
                f"| provisional: {item.get('provisional_players', item.get('projected_players', 0))}"
            )
            summary.append(f"Game-day source: {item.get('game_day_confirmation_source', 'unverified')}")
            summary.append(f"Pregame QB context: {item.get('pregame_qb_context_status', 'not supplied')}")
            summary.append(f"Player report: {item['report']}")
            summary.append(f"Player-prop ledger: {item.get('prop_ledger_status', 'disabled')}")
        else:
            summary.append(f"Error: {item.get('error', 'unknown')}")
        summary.append("")
    (output_dir / "nfl-slate-summary.md").write_text("\n".join(summary), encoding="utf-8")
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Run every NFL game on an ESPN scoreboard date.")
    parser.add_argument("--date", required=True, help="NFL schedule date YYYY-MM-DD")
    parser.add_argument("--trials", type=int, default=100000)
    parser.add_argument("--output-dir", default="nfl-slate-results")
    parser.add_argument("--confirmations-dir", default="", help="Optional directory of official per-game confirmation JSON files named AWAY-at-HOME.json")
    parser.add_argument("--availability-impacts-dir", default="", help="Optional directory of calibrated player-impact JSON files named AWAY-at-HOME.json")
    parser.add_argument("--prop-ledger", default="", help="Optional shared player-prop forecast CSV ledger")
    parser.add_argument("--pregame-context-dir", default="", help="Optional directory of validated per-game QB context JSON files named AWAY-at-HOME.json")
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("--trials must be positive")
    payload = run_slate(
        date.fromisoformat(args.date), args.trials, Path(args.output_dir),
        Path(args.confirmations_dir) if args.confirmations_dir else None,
        Path(args.availability_impacts_dir) if args.availability_impacts_dir else None,
        Path(args.prop_ledger) if args.prop_ledger else None,
        Path(args.pregame_context_dir) if args.pregame_context_dir else None,
    )
    print(json.dumps({
        "date": payload["date"],
        "games_found": payload["games_found"],
        "games_completed": payload["games_completed"],
        "games_failed": payload["games_failed"],
    }, indent=2))
    if payload["games_failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
