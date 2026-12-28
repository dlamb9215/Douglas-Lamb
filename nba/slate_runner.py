"""Run and publish every NBA game on a selected ESPN scoreboard date.

Each game is isolated in its own output directory. A failure for one matchup
is recorded and does not prevent the remaining slate from running. Results
remain simulation/research outputs; no bet eligibility is inferred.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from nba.schedule import fetch_scoreboard, _event_row
from nba.data_hub import build_report
from nba.simulator import main as simulator_main
from nba.player_props import main as player_props_main


def _invoke(main_fn, argv: list[str]) -> tuple[int, str, str]:
    old_argv = sys.argv
    out, err = io.StringIO(), io.StringIO()
    try:
        sys.argv = [old_argv[0], *argv]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                main_fn()
            except SystemExit as exc:
                code = int(exc.code or 0) if isinstance(exc.code, int) or exc.code is None else 1
                if code:
                    return code, out.getvalue(), err.getvalue()
    except Exception as exc:
        return 1, out.getvalue(), err.getvalue() + f"\n{type(exc).__name__}: {exc}"
    finally:
        sys.argv = old_argv
    return 0, out.getvalue(), err.getvalue()


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2, default=str) + "\n", encoding="utf-8")


def _game_result(home: str, away: str, payload: dict[str, Any]) -> dict[str, Any]:
    result = payload.get("result") or {}
    first = result.get("first_half") or {}
    return {
        "home": home, "away": away,
        "home_score": result.get("home_points"),
        "away_score": result.get("away_points"),
        "projected_total": result.get("total_points"),
        "projected_margin_home": result.get("home_margin"),
        "trials": result.get("trials"),
        "home_win_pct": result.get("home_win"),
        "away_win_pct": result.get("away_win"),
        "home_cover_pct": result.get("home_cover"),
        "away_cover_pct": result.get("away_cover"),
        "over_pct": result.get("over"),
        "under_pct": result.get("under"),
        "spread_line": payload.get("spread_line"),
        "total_line": payload.get("total_line"),
        "first_half_home": first.get("home_avg"),
        "first_half_away": first.get("away_avg"),
        "first_half_total": first.get("total_avg"),
        "first_half_home_win_pct": first.get("home_win"),
        "first_half_away_win_pct": first.get("away_win"),
        "data_ready": payload.get("data_ready"),
        "availability_confirmed": payload.get("availability_confirmed"),
        "calibration_ready": payload.get("calibration_ready"),
        "historical_context": payload.get("historical_context"),
        "team_comparison": payload.get("team_comparison"),
        "home_travel_miles": payload.get("home_travel_miles"),
        "away_travel_miles": payload.get("away_travel_miles"),
    }


def _rank_research_props(
    teams: dict[str, list[dict[str, Any]]],
    limit_per_team: int = 4,
    now: datetime | None = None,
) -> tuple[dict[str, list[dict[str, Any]]], dict[str, list[dict[str, Any]]]]:
    """Rank only fresh, two-sided sportsbook markets; never rank synthetic lines.

    Model-reference thresholds remain visible in the player report, but they
    cannot enter the top-prop or 85% lists. A market must have both prices and
    a timezone-aware quote timestamp no more than 12 hours old.
    """
    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        raise ValueError("ranking clock must be timezone-aware")
    ranked: dict[str, list[dict[str, Any]]] = {}
    qualified: dict[str, list[dict[str, Any]]] = {}
    for team, players in teams.items():
        candidates: list[dict[str, Any]] = []
        for player in players if isinstance(players, list) else []:
            if not isinstance(player, dict):
                continue
            for stat, projection in (player.get("projections") or {}).items():
                if not isinstance(projection, dict):
                    continue
                if projection.get("probability_line_type") != "sportsbook":
                    continue
                try:
                    line = float(projection.get("line"))
                    over_p = float(projection.get("over_probability"))
                    under_p = float(projection.get("under_probability"))
                except (TypeError, ValueError):
                    continue
                if line < 0 or not (0 <= over_p <= 100 and 0 <= under_p <= 100):
                    continue
                market = projection.get("market")
                if not isinstance(market, dict):
                    continue
                try:
                    over_odds = float(market.get("over_odds"))
                    under_odds = float(market.get("under_odds"))
                    if not (-10000 <= over_odds <= 10000 and over_odds != 0
                            and -10000 <= under_odds <= 10000 and under_odds != 0):
                        continue
                    quote_text = str(market.get("quoted_at") or "").strip()
                    quote_time = datetime.fromisoformat(quote_text.replace("Z", "+00:00"))
                    if quote_time.tzinfo is None:
                        continue
                    quote_age_hours = (
                        current_time.astimezone(timezone.utc) - quote_time.astimezone(timezone.utc)
                    ).total_seconds() / 3600
                    if quote_age_hours < -0.083333 or quote_age_hours > 12:
                        continue
                except (TypeError, ValueError, OverflowError):
                    continue
                book = str(market.get("book") or "").strip()
                source = str(market.get("source") or "").strip()
                if not book or not source:
                    continue
                side, probability, odds = (
                    ("OVER", over_p, over_odds) if over_p >= under_p
                    else ("UNDER", under_p, under_odds)
                )
                if probability <= 0 or probability >= 100:
                    continue
                candidates.append({
                    "team": team,
                    "player": player.get("player"),
                    "stat": str(stat).upper(),
                    "side": side,
                    "line": line,
                    "line_type": "sportsbook",
                    "model_probability": probability,
                    "projected_value": projection.get("mean"),
                    "odds": odds,
                    "book": book,
                    "market_source": source,
                    "quoted_at": quote_time.isoformat(),
                    "quote_age_hours": round(max(0.0, quote_age_hours), 2),
                    "projected_minutes": player.get("projected_minutes"),
                    "availability": player.get("availability", "unconfirmed"),
                    "bet_eligible": False,
                    "clears_85_percent": probability >= 85.0,
                })
        candidates.sort(key=lambda row: (
            row["model_probability"] >= 85.0,
            row["model_probability"],
            row["projected_minutes"] or 0,
        ), reverse=True)
        limit = max(0, int(limit_per_team))
        ranked[team] = candidates[:limit]
        qualified[team] = [
            row for row in candidates if row["model_probability"] >= 85.0
        ][:limit]
    return ranked, qualified

def _player_prop_args(home: str, away: str, game_date: date, prop_trials: int,
                      output_dir: Path, confirmed_lineup_file: Path | None = None) -> list[str]:
    args = [
        "--home", home, "--away", away, "--date", game_date.isoformat(),
        "--season", "2027", "--trials", str(prop_trials),
        "--output", str(output_dir / "nba-player-projections.json"),
        "--summary-output", str(output_dir / "nba-player-projections.txt"),
    ]
    if confirmed_lineup_file is not None and confirmed_lineup_file.is_file():
        args.extend(["--lineups-json", str(confirmed_lineup_file)])
    else:
        args.append("--provisional")
    return args


def run_slate(game_date: date, output_dir: Path, trials: int = 1_000_000,
              max_trials: int = 5_000_000, prop_trials: int = 100_000,
              expected_games: int = 0,
              confirmed_lineups_dir: Path | None = None,
              availability_impacts_dir: Path | None = None) -> dict[str, Any]:
    events = fetch_scoreboard(game_date)
    games = [row for event in events if (row := _event_row(event, game_date))]
    if not games:
        raise RuntimeError(f"ESPN scoreboard returned no NBA games for {game_date}; refusing to publish an empty slate.")
    if expected_games > 0 and len(games) != expected_games:
        raise RuntimeError(
            f"ESPN scoreboard returned {len(games)} games for {game_date}; "
            f"expected {expected_games}. Refusing to silently publish an incomplete slate."
        )
    output_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []
    for index, game in enumerate(games, 1):
        home = game["home"]["abbreviation"]
        away = game["away"]["abbreviation"]
        slug = f"{index:02d}-{away.lower()}-at-{home.lower()}"
        folder = output_dir / slug
        folder.mkdir(parents=True, exist_ok=True)
        print(f"[{index}/{len(games)}] {away} at {home}", flush=True)
        try:
            readiness = build_report(home, away, game_date, season=2027)
            _write_json(folder / "nba-data-readiness.json", readiness)

            sim_args = [
                "--home", home, "--away", away, "--game-date", game_date.isoformat(),
                "--trials", str(trials), "--max-trials", str(max_trials),
                "--auto-injuries", "--espn-bet-odds",
                "--json-output", str(folder / "nba-simulation-results.json"),
            ]
            availability_impact_file = (
                availability_impacts_dir / f"{away.lower()}-at-{home.lower()}.json"
                if availability_impacts_dir is not None else None
            )
            if availability_impact_file is not None and availability_impact_file.is_file():
                sim_args.extend(["--availability-impact-json", str(availability_impact_file)])
            code, sim_text, sim_err = _invoke(simulator_main, sim_args)
            (folder / "nba-simulation-results.txt").write_text(
                sim_text + ("\nSIMULATOR STDERR\n" + sim_err if sim_err else ""),
                encoding="utf-8",
            )
            if code:
                raise RuntimeError(f"team simulation failed (exit {code}): {sim_err[-1200:]}")
            sim_path = folder / "nba-simulation-results.json"
            if not sim_path.is_file():
                raise RuntimeError("simulator completed without producing its JSON result")
            sim_payload = json.loads(sim_path.read_text(encoding="utf-8"))
            if (sim_payload.get("home_team"), sim_payload.get("away_team")) != (home, away):
                raise RuntimeError(
                    "matchup identity mismatch: expected "
                    f"{away} at {home}, got {sim_payload.get('away_team')} at {sim_payload.get('home_team')}"
                )

            confirmed_lineup_file = (
                confirmed_lineups_dir / f"{away.lower()}-at-{home.lower()}.json"
                if confirmed_lineups_dir is not None else None
            )
            prop_args = _player_prop_args(
                home, away, game_date, prop_trials, folder, confirmed_lineup_file
            )
            prop_code, prop_text, prop_err = _invoke(player_props_main, prop_args)
            if prop_code:
                (folder / "player-prop-error.txt").write_text(prop_err, encoding="utf-8")
            prop_path = folder / "nba-player-projections.json"
            if not prop_path.is_file():
                _write_json(prop_path, {
                    "home": home, "away": away, "game_date": game_date.isoformat(),
                    "bet_eligible": False, "teams": {home: [], away: []},
                    "warnings": [f"Player projection step failed: {prop_err[-1200:]}"],
                })
            if not (folder / "nba-player-projections.txt").is_file():
                (folder / "nba-player-projections.txt").write_text(
                    "PLAYER PROJECTIONS UNAVAILABLE\n" + prop_err, encoding="utf-8"
                )
            try:
                prop_payload = json.loads(prop_path.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                prop_payload = {}
            projection_teams = prop_payload.get("teams") or {}
            prop_projection_count = sum(
                1 for team_players in projection_teams.values()
                if isinstance(team_players, list)
                for player in team_players
                if isinstance(player, dict) and isinstance(player.get("projections"), dict)
                and player.get("projections")
            )
            prop_pipeline_ok = prop_code == 0 and prop_projection_count > 0
            prop_error_message = None
            if not prop_pipeline_ok:
                warnings = prop_payload.get("warnings") or []
                prop_error_message = (
                    prop_err[-1200:] if prop_code
                    else "; ".join(str(value) for value in warnings[:4])
                    or "Player-prop command returned no usable player projection records."
                )
                (folder / "player-prop-error.txt").write_text(prop_error_message, encoding="utf-8")
            _ranked_props, qualified_props = _rank_research_props(
                {team: projection_teams.get(team, []) for team in (away, home)},
                limit_per_team=4,
            )
            # User-facing reports are a strict 85% screen: never leak lower
            # probability candidates into the displayed top-prop section.
            top_props = qualified_props
            protected_watchlists = prop_payload.get("protected_props_by_team") or {}
            protected_props = {
                team: (protected_watchlists.get(team) or [])[:3]
                for team in (away, home)
            }
            listed_out = prop_payload.get("listed_out_by_team") or {}
            excluded_players = prop_payload.get("excluded_players_by_team") or {}
            projected_lineup_method = prop_payload.get("projected_lineup_method") or (
                "Automatic recent game-log starter-frequency and rotation-minutes estimate"
            )
            scenario_inputs = {
                "injury": {
                    "listed_out_by_team": listed_out,
                    "excluded_unavailable_by_team": excluded_players,
                    "impact_applied_to_team_score": False,
                    "note": "Unavailable players are excluded from player props and shown explicitly. No unvalidated player-to-team point penalty is invented."
                },
                "matchup": {
                    "team_context": (sim_payload.get("team_comparison") or {}),
                    "four_factors_and_shot_profile_in_baseline": True,
                    "role_rate_scenarios": {
                        team: [
                            {"player": player.get("player"), "stat_rate_multipliers": player.get("stat_rate_multipliers")}
                            for player in (projection_teams.get(team) or [])
                            if player.get("stat_rate_multipliers")
                        ] for team in (away, home)
                    },
                    "note": "Baseline includes team pace, efficiency, Four Factors and shot-profile matchup. Player role-rate changes are applied only when explicitly supplied in projected-lineup entries."
                }
            }

            item = _game_result(home, away, sim_payload)
            item.update({
                "top_props_by_team": top_props,
                "qualified_85_plus_props_by_team": qualified_props,
                "protected_props_by_team": protected_props,
                "listed_out_by_team": listed_out,
                "excluded_players_by_team": excluded_players,
                "projected_lineup_method": projected_lineup_method,
                "scenario_inputs": scenario_inputs,
                "status": "completed",
                "readiness": readiness.get("overall_status"),
                "readiness_warnings": readiness.get("warnings", []),
                "player_props_status": "generated" if prop_pipeline_ok else "failed",
                "player_projection_count": prop_projection_count,
                "player_props_error": prop_error_message,
                "result_file": f"{slug}/nba-simulation-results.json",
                "props_file": f"{slug}/nba-player-projections.json",
            })
            results.append(item)
            print(
                f"  SCORE: {home} {item.get('home_score')} - {away} {item.get('away_score')} | "
                f"WIN: {home} {item.get('home_win_pct')}% / {away} {item.get('away_win_pct')}%",
                flush=True,
            )
        except Exception as exc:
            failures.append({"matchup": f"{away} at {home}", "error": f"{type(exc).__name__}: {exc}"})
            results.append({
                "home": home, "away": away, "status": "failed",
                "error": f"{type(exc).__name__}: {exc}",
            })
            print(f"  FAILED: {exc}", flush=True)

    payload = {
        "date": game_date.isoformat(),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "schedule_source": "ESPN public NBA scoreboard",
        "expected_games": expected_games if expected_games > 0 else len(games),
        "games_found": len(games),
        "games_completed": sum(row.get("status") == "completed" for row in results),
        "games_failed": len(failures),
        "player_props_failed": sum(row.get("player_props_status") == "failed" for row in results),
        "baseline_trials_per_game": trials,
        "maximum_trials_for_close_games": max_trials,
        "player_prop_trials_per_player": prop_trials,
        "minimum_player_prop_probability": 85.0,
        "maximum_qualifying_props_per_team_per_game": 4,
        "bet_eligible": False,
        "results": results,
        "failures": failures,
        "important_note": "Model outputs are not guarantees. Player props remain research-only unless official injuries, confirmed starters/minutes, current two-sided markets and calibration gates all pass.",
    }
    _write_json(output_dir / "nba-slate-results.json", payload)
    lines = [
        f"# Doug's Elite NBA Simulator — Full Slate ({game_date.isoformat()})",
        "",
        f"**Games found:** {len(games)} | **Completed:** {payload['games_completed']} | **Game failures:** {payload['games_failed']} | **Player-prop pipeline failures:** {payload['player_props_failed']}",
        f"**Trials:** {trials:,} baseline per game; up to {max_trials:,} for close games | **Player props:** {prop_trials:,} trials per player",
        "**Player props:** up to four candidates per team are shown only when a fresh (12-hour) two-sided sportsbook quote exists. Synthetic model-reference lines and stale/one-sided markets are excluded from ranked props. The 85% screen is research-only and is not a calibrated betting edge.",
        "",
        "| Away | Home | Projected score (home–away) | Total | Home win | Away win | Home cover | Over | Props |",
        "|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for row in results:
        if row.get("status") != "completed":
            lines.append(f"| {row.get('away')} | {row.get('home')} | FAILED | — | — | — | — | — | unavailable |")
            continue
        def fmt(value, suffix=""):
            return f"{value:.1f}{suffix}" if isinstance(value, (int, float)) else "n/a"
        score = f"{row.get('home_score'):.1f}–{row.get('away_score'):.1f}" if isinstance(row.get('home_score'), (int,float)) and isinstance(row.get('away_score'), (int,float)) else "n/a"
        lines.append(
            f"| {row['away']} | {row['home']} | {score} | {fmt(row.get('projected_total'))} | "
            f"{fmt(row.get('home_win_pct'), '%')} | {fmt(row.get('away_win_pct'), '%')} | "
            f"{fmt(row.get('home_cover_pct'), '%')} | {fmt(row.get('over_pct'), '%')} | {row.get('player_props_status')} |"
        )
    lines.extend(["", "## Game-by-game detail", ""])
    for row in results:
        lines.extend([
            f"### {row.get('away')} at {row.get('home')}",
            f"- Status: {row.get('status')}",
        ])
        if row.get("status") == "completed":
            lines.append(f"- Projected lineup method: {row.get('projected_lineup_method')}")
            lines.append("- Listed OUT / excluded players:")
            out_map = row.get("listed_out_by_team") or {}
            excluded_map = row.get("excluded_players_by_team") or {}
            for team in (row.get("away"), row.get("home")):
                out_names = [f"{p.get('player')} ({p.get('status')})" for p in out_map.get(team, [])]
                if not out_names:
                    out_names = [f"{p.get('player')} ({p.get('status')})" for p in excluded_map.get(team, []) if str(p.get("status", "")).casefold() == "out"]
                lines.append(f"  - {team}: {', '.join(out_names) if out_names else 'No verified OUT designation captured'}")
            lines.append("- Scenario notes: injury-listed players are excluded from props; team point impact is not guessed. Team matchup baseline uses pace, efficiency, Four Factors and shot profile; explicit player role multipliers are applied only when supplied.")
        if row.get("status") == "completed":
            lines.extend([
                f"- Projected score: {row.get('home')} {row.get('home_score')} — {row.get('away')} {row.get('away_score')}",
                f"- Projected total: {row.get('projected_total')} | home margin: {row.get('projected_margin_home')}",
                f"- Moneyline probability: {row.get('home')} {row.get('home_win_pct')}% | {row.get('away')} {row.get('away_win_pct')}%",
                f"- Spread/total probabilities: home cover {row.get('home_cover_pct')}% | over {row.get('over_pct')}% | under {row.get('under_pct')}%",
                f"- First half: {row.get('home')} {row.get('first_half_home')} — {row.get('away')} {row.get('first_half_away')} (total {row.get('first_half_total')})",
                f"- First-half win probability: {row.get('home')} {row.get('first_half_home_win_pct')}% | {row.get('away')} {row.get('first_half_away_win_pct')}%",
                f"- Readiness: {row.get('readiness')} | player props: {row.get('player_props_status')} | bet eligible: no",
                f"- Historical features: {(row.get('historical_context') or {}).get('status', 'unavailable')} | teams adjusted: {((row.get('historical_context') or {}).get('applied_features') or {}).get('teams_adjusted', 0)} | venue adjusted: {((row.get('historical_context') or {}).get('applied_features') or {}).get('venue_adjusted', 0)}",
                f"- Team comparison: home pace/off/def {((row.get('team_comparison') or {}).get('home') or {}).get('pace', 'n/a')}/{((row.get('team_comparison') or {}).get('home') or {}).get('off_rating', 'n/a')}/{((row.get('team_comparison') or {}).get('home') or {}).get('def_rating', 'n/a')} | away {((row.get('team_comparison') or {}).get('away') or {}).get('pace', 'n/a')}/{((row.get('team_comparison') or {}).get('away') or {}).get('off_rating', 'n/a')}/{((row.get('team_comparison') or {}).get('away') or {}).get('def_rating', 'n/a')}",
                f"- Four Factors (eFG/TOV/ORB/FT rate): home {((row.get('team_comparison') or {}).get('home') or {}).get('efg_pct', 'n/a')}/{((row.get('team_comparison') or {}).get('home') or {}).get('tov_pct', 'n/a')}/{((row.get('team_comparison') or {}).get('home') or {}).get('orb_pct', 'n/a')}/{((row.get('team_comparison') or {}).get('home') or {}).get('ft_rate', 'n/a')} | away {((row.get('team_comparison') or {}).get('away') or {}).get('efg_pct', 'n/a')}/{((row.get('team_comparison') or {}).get('away') or {}).get('tov_pct', 'n/a')}/{((row.get('team_comparison') or {}).get('away') or {}).get('orb_pct', 'n/a')}/{((row.get('team_comparison') or {}).get('away') or {}).get('ft_rate', 'n/a')}",
                f"- Approximate travel: home {row.get('home_travel_miles', 'n/a')} mi | away {row.get('away_travel_miles', 'n/a')} mi",
                f"- Player report: `{row.get('props_file')}`",
                f"- Full simulation: `{row.get('result_file')}`",
            ])
            for team in (row.get("away"), row.get("home")):
                candidates = row.get("top_props_by_team", {}).get(team, [])
                lines.append(f"**{team} — top player-prop candidates (research only; not bet eligible):**")
                if not candidates:
                    lines.append("- No usable player projections were available from the current roster/game-log feeds.")
                for prop in candidates:
                    probability = prop.get("model_probability")
                    probability_text = f"{probability:.1f}%" if isinstance(probability, (int, float)) else "n/a"
                    line_value = prop.get("line")
                    line_text = f"{line_value:g}" if isinstance(line_value, (int, float)) else "n/a"
                    market_type = prop.get("line_type", "unverified line")
                    odds = prop.get("odds")
                    odds_text = f"{odds:+g}" if isinstance(odds, (int, float)) else "odds unavailable"
                    lines.append(
                        f"- {prop.get('player')} — {prop.get('stat')} {prop.get('side')} {line_text} "
                        f"| {probability_text} | projected {prop.get('projected_value', 'n/a')} "
                        f"| {market_type} | {odds_text} | {'85%+ screen' if prop.get('clears_85_percent') else 'below 85% screen'}"
                    )
                protected = row.get("protected_props_by_team", {}).get(team, [])
                if protected:
                    lines.append(f"**{team} — protected-role shortlist (research only):**")
                    for prop in protected:
                        probability = prop.get("model_probability")
                        probability_text = f"{probability:.1f}%" if isinstance(probability, (int, float)) else "n/a"
                        lines.append(
                            f"- {prop.get('player')} — {prop.get('stat')} {prop.get('side')} {prop.get('line')} "
                            f"| {probability_text} | {prop.get('book') or 'book unavailable'}"
                        )
            for warning in row.get("readiness_warnings", [])[:8]:
                lines.append(f"- Data warning: {warning}")
        else:
            lines.append(f"- Error: {row.get('error')}")
        lines.append("")
    lines.extend([
        "## Interpretation and safety gates",
        "- Probabilities are model estimates, not guarantees or proof of profitability.",
        "- A PASS is appropriate when current two-sided odds or required lineup/injury data are missing.",
        "- Player reports are research-only; do not treat unknown availability as active.",
        "- Use each game's linked JSON and player report in the uploaded artifact for detailed projections.",
    ])
    summary = "\n".join(lines) + "\n"
    (output_dir / "nba-slate-summary.md").write_text(summary, encoding="utf-8")
    github_summary = os.getenv("GITHUB_STEP_SUMMARY")
    if github_summary:
        with open(github_summary, "a", encoding="utf-8") as handle:
            handle.write(summary)
    return payload


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulate the full NBA slate from ESPN's verified scoreboard")
    parser.add_argument("--date", required=True, help="ESPN league schedule date YYYY-MM-DD")
    parser.add_argument("--output-dir", default="nba-slate-results")
    parser.add_argument("--trials", type=int, default=1_000_000)
    parser.add_argument("--max-trials", type=int, default=5_000_000)
    parser.add_argument("--prop-trials", type=int, default=100_000)
    parser.add_argument("--expected-games", type=int, default=0, help="Optional exact game count; 0 discovers the full scheduled slate.")
    parser.add_argument(
        "--confirmed-lineups-dir", default="",
        help="Optional directory containing official confirmed lineup JSON files named AWAY-at-HOME.json; games without a file remain provisional.",
    )
    parser.add_argument(
        "--availability-impacts-dir", default="",
        help="Optional directory containing fresh calibrated player impact JSON files named AWAY-at-HOME.json; missing files are explicitly not adjusted.",
    )
    args = parser.parse_args()
    if args.trials < 1 or args.max_trials < args.trials or args.prop_trials < 1 or args.expected_games < 0:
        parser.error("Trial counts are invalid.")
    result = run_slate(
        date.fromisoformat(args.date), Path(args.output_dir),
        args.trials, args.max_trials, args.prop_trials, args.expected_games,
        Path(args.confirmed_lineups_dir) if args.confirmed_lineups_dir else None,
        Path(args.availability_impacts_dir) if args.availability_impacts_dir else None,
    )
    print(json.dumps({
        "date": result["date"], "games_found": result["games_found"],
        "games_completed": result["games_completed"], "games_failed": result["games_failed"],
        "output": str(Path(args.output_dir) / "nba-slate-summary.md"),
    }, indent=2))
    if result["games_failed"] or result["player_props_failed"]:
        print("QUALITY GATE FAILED: one or more matchup simulations or player-prop pipelines did not complete.", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
