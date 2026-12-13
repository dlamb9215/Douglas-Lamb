"""Readable NFL player-prop report for GitHub Actions summaries.

Only reports probabilities that were actually simulated against supplied lines.
Unpriced projections are displayed as projections, never presented as O/U picks.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def render_report(report: dict) -> str:
    matchup = report.get("matchup") or {}
    home, away = matchup.get("home", "???"), matchup.get("away", "???")
    lines = [
        "DOUG'S ELITE NFL PLAYER PROP REPORT",
        f"Matchup: {away} at {home}",
        f"Generated: {report.get('generated_at_utc', 'unknown')}",
        f"Players with confirmed active-starter status: {report.get('eligible_players', 0)}",
        f"Players blocked pending confirmation: {len(report.get('blocked_players') or [])}",
        f"Trials per priced prop: {report.get('trials_per_priced_prop', 'n/a')}",
        "",
    ]
    players = report.get("players") or []
    for team in (away, home):
        team_players = [p for p in players if p.get("team") == team]
        lines.append(f"{team} — CONFIRMED PLAYER PROJECTIONS")
        if not team_players:
            lines.append("  No players cleared the official active-starter confirmation gate.")
        for player in team_players:
            workload = player.get("recent_workload_baseline") or {}
            lines.append(
                f"  {player.get('player', 'Unknown')} ({player.get('position', '?')})"
                f" | sample {player.get('games_in_sample', 'n/a')} games"
                f" | snaps/game {workload.get('snaps_per_game', 'n/a')}"
                f" | targets/game {workload.get('targets_per_game', 'n/a')}"
                f" | carries/game {workload.get('carries_per_game', 'n/a')}"
            )
            props = player.get("props") or []
            priced = [p for p in props if isinstance(p.get("simulation"), dict)]
            if not priced:
                lines.append("    No supplied sportsbook line was available for a probability calculation.")
            for prop in priced:
                sim = prop["simulation"]
                market = prop.get("market_comparison") or {}
                line = sim.get("line")
                lines.append(
                    f"    {prop.get('stat', '').upper()} line {line}: "
                    f"projection {sim.get('projected_mean')} | "
                    f"OVER {sim.get('over_probability')}% | "
                    f"UNDER {sim.get('under_probability')}% | "
                    f"PUSH {sim.get('push_probability')}%"
                )
                if market:
                    lines.append(
                        f"      Book: {market.get('sportsbook') or 'unknown'} | quote: {market.get('quoted_at_utc') or 'unknown'} | "
                        f"No-vig market: O {market.get('vig_free_over_probability')}% / "
                        f"U {market.get('vig_free_under_probability')}% | "
                        f"edge O {market.get('over_edge_percentage_points')} pp / "
                        f"U {market.get('under_edge_percentage_points')} pp | "
                        f"EV per $100: O ${market.get('over_expected_value_per_100')} / "
                        f"U ${market.get('under_expected_value_per_100')}"
                    )
        lines.append("")
    blocked = report.get("blocked_players") or []
    if blocked:
        lines.append("BLOCKED PLAYERS — NOT CONFIRMED ACTIVE STARTERS")
        for player in blocked:
            lines.append(f"  {player.get('player', 'Unknown')} ({player.get('team', '?')}): {player.get('reason', 'confirmation missing')}")
        lines.append("")
    warnings = report.get("warnings") or []
    if warnings:
        lines.append("MODEL / DATA LIMITATIONS")
        lines.extend(f"- {warning}" for warning in warnings)
    lines.extend([
        "",
        "IMPORTANT: A projection is not a sportsbook line. O/U probabilities appear only for a supplied line.",
        "Player-prop dispersion and edge calibration are not certified; do not interpret candidates as guaranteed outcomes.",
    ])
    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Render the NFL player-prop JSON as a readable report.")
    parser.add_argument("--input", default="matchup-player-report.json")
    parser.add_argument("--output", default="matchup-player-report.txt")
    args = parser.parse_args()
    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise SystemExit("Player-prop report must be a JSON object.")
    rendered = render_report(payload)
    Path(args.output).write_text(rendered, encoding="utf-8")
    print(rendered)


if __name__ == "__main__":
    main()
