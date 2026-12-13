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
        f"Players projected: {report.get('eligible_players', 0)}",
        f"Officially confirmed active starters: {report.get('confirmed_players', 0)}",
        f"Players blocked pending confirmation: {len(report.get('blocked_players') or [])}",
        f"Trials per priced prop: {report.get('trials_per_priced_prop', 'n/a')}",
        "",
    ]
    players = report.get("players") or []

    # Always surface a concise shortlist for both teams. These are projection
    # candidates, not bets: provisional player status and market/calibration
    # gates remain visible and unchanged.
    for team in (away, home):
        candidates = []
        for player in players:
            if player.get("team") != team:
                continue
            for prop in player.get("props") or []:
                sim = prop.get("simulation")
                if not isinstance(sim, dict):
                    continue
                market = prop.get("market_comparison") or {}
                edges = [
                    market.get("over_edge_percentage_points"),
                    market.get("under_edge_percentage_points"),
                ]
                valid_edges = [float(x) for x in edges if isinstance(x, (int, float))]
                if valid_edges:
                    best_edge = max(valid_edges)
                    side = "OVER" if edges[0] is not None and float(edges[0]) >= float(edges[1] or -999) else "UNDER"
                else:
                    best_edge = abs(float(sim.get("projected_mean", 0)) - float(sim.get("line", 0)))
                    side = "OVER" if float(sim.get("projected_mean", 0)) > float(sim.get("line", 0)) else "UNDER"
                candidates.append((best_edge, player, prop, sim, market, side))
        candidates.sort(key=lambda item: item[0], reverse=True)
        lines.append(f"{team} — TOP FOUR PRICED PROP CANDIDATES (NOT BET APPROVALS)")
        if not candidates:
            lines.append("  No priced prop candidates available.")
        for _, player, prop, sim, market, side in candidates[:4]:
            probability = sim.get("over_probability" if side == "OVER" else "under_probability")
            lines.append(
                f"  {player.get('player')} {prop.get('stat', '').upper()} {side} "
                f"{sim.get('line')} | projection {sim.get('projected_mean')} | "
                f"{side} {probability}% | "
                f"{player.get('projection_status', 'STATUS UNVERIFIED')}"
            )
            if market:
                lines.append(
                    f"    {market.get('sportsbook', 'unknown')} quote {market.get('quoted_at_utc', 'unknown')} | "
                    f"edge {market.get('over_edge_percentage_points' if side == 'OVER' else 'under_edge_percentage_points')} pp"
                )
        lines.append("")

    for team in (away, home):
        team_players = [p for p in players if p.get("team") == team]
        lines.append(f"{team} — PLAYER PROJECTIONS")
        if not team_players:
            lines.append("  No projection candidates found for this team.")
        for player in team_players:
            workload = player.get("recent_workload_baseline") or {}
            lines.append(
                f"  {player.get('player', 'Unknown')} ({player.get('position', '?')})"
                f" | {player.get('projection_status', 'PROVISIONAL — STATUS NOT VERIFIED')}"
                f" | sample {player.get('games_in_sample', 'n/a')} games"
                f" | snaps/game {workload.get('snaps_per_game', 'n/a')}"
                f" | targets/game {workload.get('targets_per_game', 'n/a')}"
                f" | carries/game {workload.get('carries_per_game', 'n/a')}"
            )
            props = player.get("props") or []
            if not props:
                lines.append("    No supported recent-stat projection available.")
            for prop in props:
                sim = prop.get("simulation")
                if not isinstance(sim, dict):
                    lines.append(
                        f"    {prop.get('stat', '').upper()}: "
                        f"projected {prop.get('opponent_adjusted_projection')} "
                        f"(No supplied sportsbook line; no O/U probability calculated)"
                    )
                    continue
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
        lines.append("BLOCKED PLAYERS — EXCLUDED FROM PROJECTION CANDIDATE POOL")
        for player in blocked:
            lines.append(f"  {player.get('player', 'Unknown')} ({player.get('team', '?')}): {player.get('reason', 'confirmation missing')}")
        lines.append("")
    warnings = report.get("warnings") or []
    if warnings:
        lines.append("MODEL / DATA LIMITATIONS")
        lines.extend(f"- {warning}" for warning in warnings)
    lines.extend([
        "",
        "IMPORTANT: Projections are shown separately from confirmed active-starter status. O/U probabilities appear only when a current sportsbook line is supplied.",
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
