"""End-to-end NFL matchup player-prop analysis pipeline.

Reports are screened to 85%+; anytime-TD estimates are research-only.

Consumes the refreshed nflverse player_pool.json and analyst-supplied prop
lines. It deliberately blocks missing/unverified teams and players. It does
not infer final game-day inactives from a depth chart.
"""
import argparse
import json
import os
from datetime import datetime, timezone, timedelta, date
from zoneinfo import ZoneInfo

from game_day_confirmations import validate_confirmation_file, confirmed_player_copy
from betting_engine.integrations import evaluate_two_way_market
from nfl_player_prop_odds import fetch_nfl_player_prop_lines
from nfl_workload_redistribution import build_vacated_workload_multipliers, apply_workload_multipliers
from nfl_offensive_value import estimate_offensive_epa_above_replacement

from player_prop_simulator import (
    project_from_recent_player_data,
    simulate_player_prop,
)

SUPPORTED_STATS = {
    "QB": ("passing_yards", "completions", "passing_attempts",
           "passing_tds", "interceptions", "rushing_yards", "carries"),
    "RB": ("carries", "rushing_yards", "targets", "receptions",
           "receiving_yards", "rushing_tds"),
    "WR": ("targets", "receptions", "receiving_yards", "receiving_tds"),
    "TE": ("targets", "receptions", "receiving_yards", "receiving_tds"),
}

ANYTIME_TD_TRIALS = 100_000


def simulate_anytime_touchdown(player, trials=ANYTIME_TD_TRIALS, seed=42):
    """Estimate P(player scores at least one rushing/receiving TD).

    Uses recent per-game touchdown rates from the refreshed player pool and a
    Poisson event model. Passing TDs are deliberately excluded because the QB
    does not score those touchdowns. This is a research estimate, not a
    calibrated or sportsbook-priced betting recommendation.
    """
    position = str(player.get("position", "")).upper()
    games = int(player.get("games", 0) or 0)
    if games < 5 or position not in SUPPORTED_STATS:
        return None
    rate_keys = {
        "QB": ("rushing_tds_per_game",),
        "RB": ("rushing_tds_per_game", "receiving_tds_per_game"),
        "WR": ("receiving_tds_per_game",),
        "TE": ("receiving_tds_per_game",),
    }[position]
    rates = []
    for key in rate_keys:
        value = player.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
            rates.append(float(value))
    if not rates:
        return None
    expected_tds = sum(rates)
    if expected_tds <= 0:
        probability = 0.0
    else:
        probability = 1.0 - __import__("math").exp(-expected_tds)
    # Reproducible Bernoulli Monte Carlo around the Poisson at-least-one rate.
    rng = __import__("random").Random(seed)
    hits = sum(1 for _ in range(trials) if rng.random() < probability)
    simulated = hits * 100.0 / trials
    return {
        "player": player.get("name"),
        "team": player.get("team"),
        "position": position,
        "expected_rushing_receiving_tds": round(expected_tds, 4),
        "probability": round(simulated, 2),
        "trials": trials,
        "games_in_sample": games,
        "clears_85_percent": simulated >= 85.0,
        "method": "Poisson at-least-one estimate from recent per-game rushing/receiving TD rates; Monte Carlo sampled 100,000 times.",
        "bet_eligible": False,
    }


def load_player_pool(path="player_pool.json"):
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or not isinstance(data.get("players"), list):
        raise ValueError("Player pool file has an invalid structure.")
    if not data.get("retrieved_at_utc") or not data.get("source"):
        raise ValueError("Player pool is missing source freshness metadata.")
    return data



def load_prop_lines(path, max_age_hours=6, now=None):
    """Load priced prop lines only when their source and quote time are supplied."""
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict) or not isinstance(data.get("props"), dict):
        raise ValueError("Player prop line file must contain source, checked_at_utc and a props object.")
    source = data.get("source")
    checked = data.get("checked_at_utc")
    if not source or not checked:
        raise ValueError("Player prop line file requires source and checked_at_utc.")
    try:
        timestamp = datetime.fromisoformat(str(checked).replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Player prop checked_at_utc must be ISO-8601.") from exc
    if timestamp.tzinfo is None:
        raise ValueError("Player prop checked_at_utc must include a timezone.")
    now = now or datetime.now(timezone.utc)
    age = now - timestamp.astimezone(timezone.utc)
    if age < timedelta(minutes=-5) or age > timedelta(hours=max_age_hours):
        raise ValueError(f"Player prop line snapshot is future-dated or older than {max_age_hours} hours.")
    return data["props"], {"source": str(source), "checked_at_utc": timestamp.astimezone(timezone.utc).isoformat()}



def apply_opponent_adjustment(projection, player, home, away, team_records, shrink=0.35):
    """Apply a conservative opponent-allowed yardage adjustment to recent baselines."""
    if not team_records:
        projection["opponent_adjustment"] = {"applied": False, "reason": "Team defense dataset not supplied."}
        return projection
    records = {row.get("team"): row for row in team_records if isinstance(row, dict)}
    opponent = away if player.get("team") == home else home
    defense = records.get(opponent, {}).get("defense", {})
    league_values = {}
    for category in ("passing", "rushing"):
        values = [
            row.get("defense", {}).get(category, {}).get("yards_per_game")
            for row in records.values()
        ]
        values = [float(value) for value in values if isinstance(value, (int, float)) and value > 0]
        league_values[category] = sum(values) / len(values) if values else None
    factors = {}
    for category in ("passing", "rushing"):
        allowed = defense.get(category, {}).get("yards_per_game")
        average = league_values.get(category)
        if not isinstance(allowed, (int, float)) or not average:
            continue
        raw_ratio = float(allowed) / average
        factor = max(0.85, min(1.15, 1.0 + shrink * (raw_ratio - 1.0)))
        factors[category] = round(factor, 4)
    stats = projection.get("projected_stats", {})
    applied = {}
    qb_formula = None
    if player.get("position") == "QB":
        opponent_pass = defense.get("passing", {})
        allowed_yards = opponent_pass.get("yards_per_game")
        allowed_completions = opponent_pass.get("completions_per_game")
        player_completions = stats.get("completions")
        if (isinstance(allowed_yards, (int, float))
                and isinstance(allowed_completions, (int, float))
                and allowed_completions > 0
                and isinstance(player_completions, (int, float))):
            opponent_yards_per_completion = float(allowed_yards) / float(allowed_completions)
            qb_formula = float(player_completions) * opponent_yards_per_completion
            recent_baseline = stats.get("passing_yards", qb_formula)
            stats["passing_yards"] = round(0.5 * float(recent_baseline) + 0.5 * qb_formula, 2)
            applied["passing_yards_completion_formula"] = 0.5
        category_map = {"rushing_yards": "rushing"}
    elif player.get("position") == "RB":
        category_map = {"rushing_yards": "rushing", "receiving_yards": "passing"}
    else:
        category_map = {"receiving_yards": "passing"}
    for stat, category in category_map.items():
        factor = factors.get(category)
        if factor is None or stat not in stats:
            continue
        stats[stat] = round(float(stats[stat]) * factor, 2)
        sd_key = stat + "_stddev"
        if sd_key in stats:
            stats[sd_key] = round(float(stats[sd_key]) * factor, 2)
        applied[stat] = factor
    projection["opponent_adjustment"] = {
        "applied": bool(applied), "opponent": opponent,
        "factors": applied,
        "qb_completions_times_opponent_yards_per_completion": round(qb_formula, 2) if qb_formula is not None else None,
        "method": "QB passing yards blend 50% recent baseline with 50% completions x opponent yards/completion; other yardage uses 35% shrink toward league-average opponent yards allowed, capped at +/-15%. Provisional, not historically calibrated."
    }
    return projection


def analyze_matchup(home, away, player_pool, prop_lines=None,
                    trials=100000, seed=42, confirmations=None,
                    team_records=None, quote_metadata=None):
    home, away = home.upper(), away.upper()
    if home == away:
        raise ValueError("Home and away teams must be different.")
    if trials < 1:
        raise ValueError("trials must be positive.")
    prop_lines = prop_lines or {}
    confirmations = confirmations or {}
    eligible = []
    blocked = []
    warnings = []
    for player in player_pool["players"]:
        if player.get("team") not in {home, away}:
            continue
        if player.get("position") not in SUPPORTED_STATS:
            continue
        confirmed = confirmed_player_copy(player, confirmations)
        if confirmed is not None:
            confirmed["officially_confirmed_starter"] = True
            confirmed["projection_status"] = "OFFICIALLY CONFIRMED ACTIVE STARTER"
            eligible.append(confirmed)
            continue

        # Keep projections available before official inactives are published.
        # Only use active-roster players in the top two depth-chart slots;
        # never turn these provisional projections into bet-eligible picks.
        roster_status = str(player.get("roster_status", "")).casefold()
        injury_status = str(player.get("injury_status", player.get("status", "unknown"))).casefold()
        try:
            depth_order = int(player.get("depth_order", 99))
        except (TypeError, ValueError):
            depth_order = 99
        roster_active = roster_status in {"act", "active", "1"}
        not_ruled_out = injury_status not in {"out", "inactive", "ir", "injured reserve", "suspended"}
        if roster_active and depth_order <= 2 and not_ruled_out:
            candidate = dict(player)
            candidate["officially_confirmed_starter"] = False
            candidate["projection_only"] = True
            if injury_status in {"questionable", "doubtful"}:
                candidate["projection_status"] = f"PROVISIONAL — {injury_status.upper()} — NOT CONFIRMED ACTIVE"
            else:
                candidate["projection_status"] = "PROVISIONAL — TOP-TWO DEPTH CHART — NOT CONFIRMED ACTIVE"
            eligible.append(candidate)
        else:
            blocked.append({
                "player": player.get("name"),
                "team": player.get("team"),
                "reason": "Not in the top two depth-chart slots on an active roster, ruled out, or roster status unavailable.",
            })

    reports = []
    shared_prop_decisions = []
    retrieved = player_pool.get("retrieved_at_utc", "")
    try:
        pool_stamp = datetime.fromisoformat(str(retrieved).replace("Z", "+00:00"))
        pool_age = datetime.now(timezone.utc) - pool_stamp.astimezone(timezone.utc)
        player_data_ready = bool(pool_stamp.tzinfo and timedelta(minutes=-5) <= pool_age <= timedelta(hours=36))
    except (TypeError, ValueError):
        player_data_ready = False
    projection_failures = []
    offensive_value_context = estimate_offensive_epa_above_replacement(
        player_pool["players"]
    )
    workload_multipliers = (
        build_vacated_workload_multipliers(player_pool["players"], eligible)
        if player_data_ready else {}
    )
    if not player_data_ready:
        warnings.append(
            "Skipped teammate-absence workload scenario: player-pool timestamp is stale or invalid."
        )
    for index, player in enumerate(eligible):
        try:
            projection = project_from_recent_player_data(player)
        except (TypeError, ValueError, KeyError) as exc:
            # A newly promoted/active player may have no current-season game
            # history. Exclude only that player's prop projection; keep the
            # rest of the matchup report and simulations running.
            reason = (
                "No usable recent player-game history; excluded from props "
                f"without blocking the matchup report ({type(exc).__name__}: {exc})."
            )
            projection_failures.append({
                "player": player.get("name"),
                "team": player.get("team"),
                "reason": reason,
            })
            continue
        if player.get("officially_confirmed_starter") is True:
            multiplier = workload_multipliers.get(
                f"{str(player.get('team', '')).upper()}:{str(player.get('name', '')).strip().casefold()}"
            )
            if multiplier:
                projection = apply_workload_multipliers(projection, multiplier)
        projection = apply_opponent_adjustment(
            projection, player, home, away, team_records
        )
        props = []
        for stat in SUPPORTED_STATS[player["position"]]:
            mean = projection["projected_stats"].get(stat)
            if mean is None:
                continue
            line_key = f"{player['team']}:{player['name']}:{stat}"
            line_input = prop_lines.get(line_key)
            item = {"stat": stat, "opponent_adjusted_projection": mean}
            if line_input is not None:
                if isinstance(line_input, dict):
                    line = float(line_input["line"])
                    over_odds = line_input.get("over_odds")
                    under_odds = line_input.get("under_odds")
                else:
                    line = float(line_input)
                    over_odds = under_odds = None
                simulation = simulate_player_prop(
                    projection, stat, line,
                    trials=trials, seed=seed + index,
                    standard_deviation=projection["projected_stats"].get(stat + "_stddev"),
                )
                item["simulation"] = simulation
                quote = quote_metadata or {}
                item["market"] = {
                    "over_odds": over_odds if over_odds is not None else "",
                    "under_odds": under_odds if under_odds is not None else "",
                    "book": (line_input.get("source") if isinstance(line_input, dict) else None)
                            or quote.get("source", ""),
                    "quoted_at": (line_input.get("quoted_at_utc") if isinstance(line_input, dict) else None)
                                 or quote.get("checked_at_utc", ""),
                }
                if over_odds is not None and under_odds is not None:
                    quote = quote_metadata or {}
                    line_quote_source = line_input.get("source") if isinstance(line_input, dict) else None
                    line_quote_time = line_input.get("quoted_at_utc") if isinstance(line_input, dict) else None
                    decision = evaluate_two_way_market(
                        sport="NFL", event=f"{away} at {home}",
                        market=f"player_prop:{stat}", line=line,
                        selection_a=f"{player['name']} {stat} OVER",
                        probability_a=simulation["over_probability"] / 100,
                        odds_a=over_odds,
                        selection_b=f"{player['name']} {stat} UNDER",
                        probability_b=simulation["under_probability"] / 100,
                        odds_b=under_odds,
                        push_probability=simulation["push_probability"] / 100,
                        sportsbook=line_quote_source or quote.get("source", ""),
                        quoted_at=line_quote_time or quote.get("checked_at_utc", ""),
                        data_ready=player_data_ready,
                        availability_confirmed=bool(player.get("officially_confirmed_starter")),
                        calibration_ready=False,
                        notes=("Official active-starter confirmation is present; dispersion and edge calibration remain provisional." if player.get("officially_confirmed_starter") else "Projection-only candidate: official active status and starting role are not confirmed; bet eligibility is blocked."),
                    )
                    item["shared_betting_decision"] = decision
                    shared_prop_decisions.append(decision)
                    def implied(odds):
                        odds = float(odds)
                        if odds == 0:
                            raise ValueError("American odds cannot be zero.")
                        return 100.0 / (odds + 100.0) if odds > 0 else -odds / (-odds + 100.0)
                    over_raw, under_raw = implied(over_odds), implied(under_odds)
                    total_raw = over_raw + under_raw
                    over_fair, under_fair = over_raw / total_raw, under_raw / total_raw
                    def ev_per_100(probability, push_probability, odds):
                        profit = float(odds) if float(odds) > 0 else 10000.0 / -float(odds)
                        loss_probability = max(0.0, 1.0 - probability - push_probability)
                        return round(probability * profit - loss_probability * 100.0, 2)
                    decision_total = simulation["over_probability"] + simulation["under_probability"]
                    over_decision = simulation["over_probability"] / decision_total if decision_total else 0.0
                    under_decision = simulation["under_probability"] / decision_total if decision_total else 0.0
                    push_probability = simulation["push_probability"] / 100.0
                    item["market_comparison"] = {
                        "sportsbook": line_quote_source or quote.get("source", ""),
                        "quoted_at_utc": line_quote_time or quote.get("checked_at_utc", ""),
                        "over_odds": over_odds, "under_odds": under_odds,
                        "vig_free_over_probability": round(over_fair * 100, 2),
                        "vig_free_under_probability": round(under_fair * 100, 2),
                        "over_edge_percentage_points": round(over_decision * 100 - over_fair * 100, 2),
                        "under_edge_percentage_points": round(under_decision * 100 - under_fair * 100, 2),
                        "over_expected_value_per_100": ev_per_100(simulation["over_probability"] / 100, push_probability, over_odds),
                        "under_expected_value_per_100": ev_per_100(simulation["under_probability"] / 100, push_probability, under_odds),
                    }
            props.append(item)
        reports.append({
            "player": player["name"],
            "team": player["team"],
            "position": player["position"],
            "officially_confirmed_starter": bool(player.get("officially_confirmed_starter")),
            "projection_status": player.get("projection_status", "PROVISIONAL — STATUS NOT VERIFIED"),
            "games_in_sample": player.get("games"),
            "snap_count_per_game": player.get("offense_snaps_per_game"),
            "snap_percentage": player.get("offense_snap_pct_avg"),
            "recent_workload_baseline": {
                "snaps_per_game": player.get("offense_snaps_per_game"),
                "snap_share_pct": player.get("offense_snap_pct_avg"),
                "targets_per_game": player.get("targets_per_game"),
                "carries_per_game": player.get("carries_per_game"),
                "routes_per_game": None,
                "red_zone_opportunities_per_game": None,
                "unavailable_metrics_note": "Route participation and red-zone opportunity data are not included in the current player feed.",
            },
            "props": props,
            "anytime_touchdown": simulate_anytime_touchdown(player, trials=ANYTIME_TD_TRIALS, seed=seed + index),
            "data_note": projection["data_note"],
            "opponent_adjustment": projection.get("opponent_adjustment", {"applied": False}),
            "teammate_absence_workload_scenario": projection.get(
                "teammate_absence_workload_scenario",
                {"applied": False, "status": "NO_ADJUSTMENT"},
            ),
            "offensive_epa_value_context": offensive_value_context["players"].get(
                f"{str(player.get('team', '')).upper()}:{str(player.get('name', '')).strip().casefold()}",
                {"status": "UNAVAILABLE_OR_INSUFFICIENT_EPA_DATA"},
            ),
        })

    return {
        "matchup": {"home": home, "away": away},
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "player_data_source": player_pool.get("source"),
        "player_data_retrieved_at_utc": player_pool.get("retrieved_at_utc"),
        "sample_season": player_pool.get("season"),
        "sample_weeks": player_pool.get("last_n_weeks"),
        "trials_per_priced_prop": trials,
        "eligible_players": len(reports),
        "confirmed_players": sum(1 for item in reports if item.get("officially_confirmed_starter")),
        "blocked_players": blocked + projection_failures,
        "projection_failures": projection_failures,
        "teammate_absence_workload_scenarios": {
            name: value for name, value in workload_multipliers.items()
        },
        "offensive_epa_value_context": offensive_value_context,
        "players": reports,
        "anytime_touchdown_85_plus": [
            item["anytime_touchdown"] for item in reports
            if isinstance(item.get("anytime_touchdown"), dict)
            and item["anytime_touchdown"].get("probability", 0) >= 85.0
        ],
        "anytime_touchdown_method": "Research-only Poisson estimate from recent rushing/receiving TD rates; not calibrated and not sportsbook priced.",
        "minimum_display_probability": 85.0,
        "shared_betting_engine": {
            "status": "PASS_ALL_MARKETS" if not any(
                side.get("decision") == "BET"
                for market in shared_prop_decisions
                for side in market.get("selections", [])
            ) else "BET_CANDIDATE",
            "markets": shared_prop_decisions,
            "calibration_ready": False,
            "note": "All priced player props are evaluated by the shared engine. Calibration remains blocked until a time-ordered, out-of-sample player-prop ledger is validated.",
        },
        "warnings": warnings + [
            "Projections include officially confirmed starters plus active-roster players in the top two depth-chart slots; provisional players are labeled and are not bet-eligible.",
            "Only fresh official game-day confirmations can clear the active-starter betting gate; depth-chart projections alone do not.",
            "Recent per-game production is opponent-adjusted with a capped, shrunk defense factor; this adjustment is provisional.",
            "A prop probability is only produced when a sportsbook line is supplied; vig-free edge and EV require both sides of the price.",
            "Officially OUT teammate target/carry volume may produce a role-weighted, capped research scenario for confirmed starters; it remains uncalibrated and is not a team-score impact.",
            "Position-specific offensive EPA-above-replacement context is shown only when nflverse EPA and snap evidence are present; it is research-only and never changes team scoring or betting eligibility.",
            "Count props use Poisson/negative-binomial distributions and yardage props use moment-matched lognormal distributions; fallback dispersion remains provisional pending historical calibration.",
            (f"{len(projection_failures)} player(s) were skipped individually because recent game history was unavailable; remaining players continued normally." if projection_failures else "No player projection was skipped for missing recent game history."),
        ],
    }


def summarize_pregame_qb_context(pregame_context, home, away):
    """Validate and retain matchup-specific QB availability context without score adjustments."""
    home, away = str(home).upper(), str(away).upper()
    if not isinstance(pregame_context, dict):
        raise ValueError("Pregame QB context must be a JSON object.")
    if pregame_context.get("home") != home or pregame_context.get("away") != away:
        raise ValueError("Pregame QB context matchup does not match the requested matchup.")
    teams = pregame_context.get("teams")
    if not isinstance(teams, dict) or any(not isinstance(teams.get(team), dict) for team in (home, away)):
        raise ValueError("Pregame QB context must contain records for both matchup teams.")
    return {
        "status": "availability context only; no player or scoring adjustment applied",
        "team_simulation_ready": bool(pregame_context.get("team_simulation_ready", False)),
        "teams": {
            team: {
                "projected_qb1": teams[team].get("projected_qb1"),
                "projected_qb1_available_in_feed": bool(teams[team].get("projected_qb1_available_in_feed", False)),
                "official_starting_quarterback_confirmed": bool(teams[team].get("official_starting_quarterback_confirmed", False)),
                "quarterback_confirmation_source": teams[team].get("quarterback_confirmation_source"),
            }
            for team in (home, away)
        },
    }


def main():
    parser = argparse.ArgumentParser(description="Doug's Elite Game Simulator player-prop pipeline")
    parser.add_argument("--home", required=True)
    parser.add_argument("--away", required=True)
    parser.add_argument("--pool", default="player_pool.json")
    parser.add_argument("--lines", help="JSON file mapping TEAM:Player:stat to line")
    parser.add_argument("--trials", type=int, default=100000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--confirmations", required=True,
                        help="Fresh JSON file with official game-day active/starter confirmations")
    parser.add_argument("--pregame-report", default="", help="Optional fresh per-game QB and injury context JSON")
    parser.add_argument("--game-date", default="", help="Matchup date YYYY-MM-DD; defaults to the current America/New_York date")
    parser.add_argument("--team-stats", default="nfl_team_stats.json",
                        help="Current nflverse team defense JSON for opponent adjustment")
    parser.add_argument("--output", default="matchup-player-report.json")
    parser.add_argument("--prop-ledger", default="", help="Optional append-only player-prop forecast CSV ledger")
    parser.add_argument("--event-id", default="", help="Verified unique game/event identifier; required with --prop-ledger")
    parser.add_argument("--kickoff-utc", default="", help="Verified timezone-aware kickoff timestamp; required with --prop-ledger")
    args = parser.parse_args()
    if args.prop_ledger and (not args.event_id or not args.kickoff_utc):
        parser.error("--prop-ledger requires both --event-id and --kickoff-utc")
    pool = load_player_pool(args.pool)
    lines = {}
    line_metadata = None
    if args.lines:
        lines, line_metadata = load_prop_lines(args.lines)
    auto_odds_warning = None
    api_key = os.getenv("ODDS_API_KEY", "").strip()
    if api_key:
        try:
            auto_lines, auto_metadata = fetch_nfl_player_prop_lines(
                args.home, args.away,
                date.fromisoformat(args.game_date) if args.game_date else datetime.now(ZoneInfo("America/New_York")).date(),
                api_key, pool,
                bookmaker=os.getenv("NFL_PROP_BOOKMAKER", "draftkings"),
            )
            for key, quote in auto_lines.items():
                lines.setdefault(key, quote)
            if line_metadata is None:
                line_metadata = auto_metadata
        except (RuntimeError, ValueError) as exc:
            auto_odds_warning = f"Automatic NFL player-prop odds unavailable: {exc}"
    else:
        auto_odds_warning = "ODDS_API_KEY is not configured; automatic NFL player-prop lines were not retrieved."
    with open(args.confirmations, "r", encoding="utf-8") as handle:
        confirmation_data = json.load(handle)
    confirmations = validate_confirmation_file(confirmation_data)
    with open(args.team_stats, "r", encoding="utf-8") as handle:
        team_records = json.load(handle)
    report = analyze_matchup(
        args.home, args.away, pool, lines, args.trials, args.seed,
        confirmations, team_records, line_metadata,
    )
    report["sportsbook_prop_lines"] = line_metadata or {"provided": bool(lines)}
    if args.pregame_report:
        with open(args.pregame_report, "r", encoding="utf-8") as handle:
            pregame_context = json.load(handle)
        try:
            report["pregame_qb_context"] = summarize_pregame_qb_context(
                pregame_context, args.home, args.away
            )
        except ValueError as exc:
            parser.error(str(exc))
    if auto_odds_warning:
        report.setdefault("warnings", []).append(auto_odds_warning)
    if args.prop_ledger:
        from betting_engine.player_prop_ledger import append_report_forecasts
        try:
            report["player_prop_ledger"] = append_report_forecasts(
                report, "NFL", event_id=args.event_id,
                kickoff_utc=args.kickoff_utc, path=args.prop_ledger,
            )
        except (OSError, ValueError) as exc:
            report["player_prop_ledger"] = {"status": "rejected", "error": str(exc)}
            report.setdefault("warnings", []).append(
                f"Player-prop ledger write rejected; simulation report retained: {exc}"
            )
    with open(args.output, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
    print(f"Matchup: {args.away.upper()} at {args.home.upper()}")
    print(f"Players projected: {report['eligible_players']}")
    print(f"Players blocked pending confirmation: {len(report['blocked_players'])}")
    print(f"Trials per priced prop: {args.trials:,}")
    print(f"Report saved: {args.output}")
    for warning in report["warnings"]:
        print("WARNING:", warning)


if __name__ == "__main__":
    main()
