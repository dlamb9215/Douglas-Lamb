"""Readable NFL player-prop report for GitHub Actions summaries.

User-facing output is intentionally restricted to the 85%+ threshold.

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
                over_probability = float(sim.get("over_probability", 0) or 0)
                under_probability = float(sim.get("under_probability", 0) or 0)
                side = "OVER" if over_probability >= under_probability else "UNDER"
                probability = max(over_probability, under_probability)
                if probability < 85.0:
                    continue
                best_edge = max(valid_edges) if valid_edges else probability
                candidates.append((best_edge, player, prop, sim, market, side))
        candidates.sort(key=lambda item: item[0], reverse=True)
        lines.append(f"{team} — PLAYER PROPS AT 85%+ ONLY (RESEARCH ESTIMATES)")
        if not candidates:
            lines.append("  No player props reached the 85% threshold.")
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

    td_qualified = report.get("anytime_touchdown_85_plus") or []
    lines.append("ANYTIME TOUCHDOWN SCORERS — 85%+ ONLY")
    if td_qualified:
        for item in td_qualified:
            lines.append(
                f"  {item.get('player')} ({item.get('team')}) — "
                f"{item.get('probability')}% | {item.get('expected_rushing_receiving_tds')} expected TDs"
            )
    else:
        lines.append("  No player reached the 85% anytime-touchdown threshold.")
    lines.append("  Method: recent rushing/receiving TD-rate Poisson estimate; research-only, not calibrated or sportsbook priced.")
    lines.append("")

    for team in (away, home):
        team_players = [p for p in players if p.get("team") == team]
        lines.append(f"{team} — QUALIFYING PLAYER PROPS (85%+ ONLY)")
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
            value_context = player.get("offensive_epa_value_context") or {}
            if value_context.get("status") == "RESEARCH_ONLY_NOT_CALIBRATED":
                lines.append(
                    f"    Research EPA context: {value_context.get('offensive_epa_above_replacement')} EPA above positional replacement "
                    f"across {value_context.get('projected_snaps')} snaps; NOT calibrated and not a team-score adjustment."
                )
            else:
                lines.append("    Research EPA context: unavailable (position-relevant EPA/snap sample or peer baseline missing).")
            workload_scenario = player.get("teammate_absence_workload_scenario") or {}
            if workload_scenario.get("applied"):
                lines.append(
                    f"    Experimental teammate-absence workload: targets x{workload_scenario.get('target_multiplier')} / "
                    f"carries x{workload_scenario.get('carry_multiplier')} ({workload_scenario.get('role_weight_source', 'role share')}); "
                    "not calibrated."
                )
            props = player.get("props") or []
            qualifying_props = []
            for prop in props:
                sim = prop.get("simulation")
                if not isinstance(sim, dict):
                    continue
                if max(float(sim.get("over_probability", 0) or 0),
                       float(sim.get("under_probability", 0) or 0)) >= 85.0:
                    qualifying_props.append(prop)
            if not qualifying_props:
                lines.append("    No priced prop reached 85%.")
            for prop in qualifying_props:
                sim = prop.get("simulation")
                if not isinstance(sim, dict):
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
        "IMPORTANT: Only O/U props with a simulated side probability of at least 85% are displayed. Anytime TD estimates are research-only and not calibrated or sportsbook priced.",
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
