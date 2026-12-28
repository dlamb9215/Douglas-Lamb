# Doug's Elite Game Simulator

Team-level NFL matchup simulator. Player-prop projections are not part of the active game simulator.

## What it produces

- Two-team passing, rushing, and total offense-versus-defense comparison
- Team yardage and matchup-adjusted scoring projections
- Data season, refresh timestamp, and 32-team validation
- Turnover comparison
- Full-game and first-half moneyline, spread, and total probabilities
- Vig-free sportsbook comparison when odds and lines are supplied
- Reproducible Monte Carlo runs (default: 100,000 trials)
- 95% Wilson confidence intervals for simulated event probabilities, showing Monte Carlo sampling uncertainty

## Run one matchup

```bash
python -m unittest -v
python main.py --home BUF --away BAL --trials 100000
```

Team abbreviations must be standard NFL abbreviations. The home team is `--home`; the away team is `--away`.

Optional market inputs:

```bash
python main.py --home BUF --away BAL --spread -3.5 --total 47.5 --home-odds -150 --away-odds 130 --over-odds -110 --under-odds -110 --trials 100000
```

## Run from GitHub

1. Open **Actions** in this repository.
2. Select **Run Doug's Elite Game Simulator**.
3. Select **Run workflow**.
4. Enter the home team, away team, and trial count (use 100000).
5. Open the completed run and download `matchup-simulation-results`.

The workflow runs tests before the simulation and saves the text report as an artifact.

## Data and limitations

- Team statistics are refreshed by the scheduled **Update NFL Statistics** workflow (Tuesday 12:00 UTC) and can also be run manually from Actions.
- The simulator blocks a matchup when required team statistics are missing.
- The current checked-in `nfl_team_stats.json` has 32-team coverage and 7–8 games per team, but its records currently omit `season` and `data_updated_at`. The simulator now prints a freshness warning instead of implying that this file has a verified refresh time. The stats updater must populate those metadata fields before freshness can be certified. Validation rejects invalid team coverage, games played, and scoring averages. Treat this early-season sample cautiously.
- Scoring projections blend team points scored with opponent points allowed, then apply a shrunk offense-versus-defense yardage adjustment and a 1.5-point home-field assumption. This adjustment is transparent but not yet empirically calibrated.
- Rankings are calculated for each available passing, rushing, total-offense, total-defense, and turnover metric. Higher is better for offensive production and takeaways; lower is better for defensive allowances and giveaways.
- The scoring model uses team scoring averages and opponent points allowed, with drive-level Monte Carlo variation. Turnover probabilities are applied to drives, while non-turnover drive scoring is normalized so the observed team scoring averages are not reduced a second time by the same historical turnovers.
- The weekly statistics workflow archives immutable timestamped copies in `data_snapshots/`. These snapshots establish an auditable pregame data history for future out-of-sample backtesting; they do not retroactively create missing historical snapshots.
- Tied regulation outcomes receive a simplified overtime approximation with one possession per team; a tie can remain. This is not a full NFL rules/play-by-play overtime engine.
- The model is an estimate, not a guarantee or a historically proven edge.
- First-half probabilities are approximate splits of full-game scoring.
- The root team simulator remains team-level. Separate `player_prop_simulator.py` and `matchup_player_pipeline.py` modules generate NFL player projections/props, but their workload/rate and dispersion assumptions are not yet fully integrated with team scoring. The NFL full-slate runner currently uses a placeholder game-day confirmation file unless official confirmations are supplied; those outputs are provisional. Final game-day inactives and official starters must be verified before betting.
- The player pool is sourced from nflverse and the pregame gate checks feed age, depth-chart QB1 status, and injury designations. Snap-weighted injury exposure is a sensitivity indicator, not a calibrated point deduction. Depth-chart order is not official game-day confirmation. Weather is context only and does not apply an unvalidated scoring adjustment. Sportsbook lines are manually supplied and timestamp-checked; automatic odds and line movement are not integrated.


## NFL pregame workflow

Run a matchup manually from **Actions → Run Doug's Elite Game Simulator → Run workflow**.
Choose the home and away abbreviations; the default trial count is 100,000. Optional sportsbook inputs are spread, total, home/away American moneyline odds, and over/under American odds.

Each manual run refreshes current-season team statistics and the latest nflverse player, roster, depth-chart, and weekly injury feeds. The pregame check validates data age, reads the current depth-chart QB1, and blocks team probabilities if either team has no active QB1 in the feed. A depth-chart listing is not proof of the official game-day starter.

The workflow's `main.py` team simulation remains team-level; NFL player props are generated by the separate `matchup_player_pipeline.py` path. That player pipeline uses refreshed player data and can accept official game-day confirmations, but it is not yet a fully joint team/player simulation. Team-score injury adjustments, stadium weather adjustments, automatic sportsbook odds, and historical probability calibration are not yet fully integrated. The output labels these limitations and is not a betting-ready recommendation.

Code pushes run validation only; matchup simulations require an explicit manual workflow dispatch.


## Calibrated availability-impact input (experimental integration)

The NBA and NFL team simulators now accept an optional JSON payload of already calibrated player points-above-replacement values. The payload is consumed before Monte Carlo scoring:

```bash
python main.py --home BUF --away MIA --availability-impact-json availability-impact.json
python -m nba.simulator --home BOS --away NYK --game-date 2026-12-27 --auto-injuries --availability-impact-json availability-impact.json
```

The JSON contract requires `sport`, `source`, timezone-aware `as_of`, and `teams` keyed by the exact home/away abbreviations. Each player row requires `player`, `status`, `projected_workload_share`, `offense_points_above_replacement`, and `defense_points_above_replacement`. QUESTIONABLE/DOUBTFUL rows also require a source-derived `absence_probability` from 0 to 1. Impact values must be calibrated expected points above replacement for the player's full projected game workload; they must not be raw points-per-game averages. Data older than 12 hours, duplicate players, mismatched teams, or implausible values are rejected. Do not combine this input with manual NBA injury-point overrides.

This is an integration contract, not an automatic player-impact estimator. When no valid payload is supplied, the simulator explicitly reports that team-score injury adjustment was not applied. Never create impact values by guessing from injury status or depth-chart rank.

## Validation status and safeguards

- Monte Carlo event probabilities now include two-sided 95% Wilson intervals. These quantify simulation sampling error only; they do not measure model misspecification or guarantee predictive accuracy.
- The player-feed normalizer maps nflverse's legacy `LA` code to the simulator's canonical `LAR` code for Rams player and injury lookups.
- A run must not be described as betting-ready solely because the simulation completed. Current official starters/inactives, verified team-stat freshness, current sportsbook prices, weather treatment, and out-of-sample calibration are separate readiness gates.
- Do not issue player props from this team-level simulator. Its active output is team-level only.


## Automated validation workflow

The **NFL Simulator Validation and 100K Smoke Run** workflow runs the unit-test suite and a reproducible 100,000-trial pregame-gated smoke matchup (default: Atlanta home vs Cincinnati away) after relevant pushes to `main`. It can also be started manually from GitHub Actions with home team, away team, and trial-count inputs. Successful or partial reports are uploaded as the `nfl-simulator-validation-and-results` artifact.

### NBA teammate-absence usage scenario (research-only)

The NBA confirmed-lineup player-prop pipeline now computes an optional, conservative vacated-usage scenario from the recent verified game logs of officially OUT players and the game-specific projected minutes of confirmed available teammates. It applies a capped multiplier (default maximum 1.20) only to points, threes, assists, and turnovers. The output labels this as **EXPERIMENTAL_RESEARCH_SCENARIO_NOT_CALIBRATED** and records the source and applied multipliers.

This is a player-prop workload scenario, not a calibrated points-above-replacement estimate. It does not adjust team score projections, does not infer defensive value, and does not unlock BET eligibility. Missing usage evidence means no multiplier is applied. The scenario must be validated on chronological holdouts before any use as a betting edge.

### NFL teammate-absence workload scenario (research-only)

The NFL player-prop pipeline now estimates a conservative vacated-volume scenario from recent nflverse per-game targets and carries for players officially marked OUT. It redistributes a shrunk, capped share only to teammates whose game-day active-starter confirmation passed. Each teammate's allocation is weighted by recent offensive snap share (with observed target/carry volume as fallback), so the adjustment is player-specific rather than an identical blanket boost. Target-linked stats (targets, receptions, receiving yards and receiving TDs) and carry-linked stats (carries, rushing yards and rushing TDs) are scaled separately. The applied factors are included in the matchup report.

This is an experimental workload scenario, not a calibrated EPA/points-above-replacement estimate. It does not alter team scoring, does not promote provisional players to confirmed status, and does not unlock BET eligibility. Missing workload evidence results in no adjustment. Validate on chronological player-prop holdouts before relying on it.

### Player-prop forecast ledger

Both the NBA and NFL player-prop CLIs can optionally append sportsbook-lined projections to an immutable-by-forecast-ID CSV ledger. Supply `--prop-ledger`, `--event-id`, and a verified timezone-aware `--kickoff-utc` together. Forecasts issued at or after kickoff are rejected; repeat writes are deduplicated. Settlements are separate and one-way, and pushes are excluded from binary over/under calibration. The ledger supports chronological event-level holdout evaluation through `betting_engine.player_prop_ledger.evaluate_ledger`.

Example:

```bash
python matchup_player_pipeline.py --home BUF --away MIA --confirmations game-day-confirmations.json --prop-ledger player-props.csv --event-id BUF-MIA-2026W17 --kickoff-utc 2026-12-27T18:00:00Z
python -m nba.player_props --home BOS --away NYK --date 2026-12-27 --lineups-json confirmed-lineups.json --prop-ledger player-props.csv --event-id BOS-NYK-2026-12-27 --kickoff-utc 2026-12-27T19:30:00Z
```

The ledger records forecasts; it does not automatically settle player results, measure closing-line value, calculate realized betting ROI, or certify calibration. The current pipeline intentionally records `bet_eligible=false` until independent historical review approves a market-specific model.

### NFL offensive EPA-above-replacement context (research-only)

The refreshed nflverse player pool now retains passing, rushing and receiving EPA fields and counts source observations by field. The NFL player-prop report includes a position-specific offensive EPA-per-snap estimate, a 25th-percentile replacement baseline, empirical-Bayes shrinkage toward the positional median, and an expected-snap adjustment. QB, RB, WR and TE use different EPA components. Estimates are withheld when the position-relevant EPA evidence or minimum peer sample is missing.

These values are **research-only**: EPA attribution is context-dependent, defensive player value is not estimated, and the estimates are not calibrated team points above replacement. They are not passed into team scoring, the availability-impact contract, or BET eligibility.

The NFL full-slate GitHub Actions workflow also exposes an optional **archive_prop_forecasts** input. When enabled, the runner uses ESPN's event ID and kickoff timestamp to write priced player-prop forecasts to `nfl-slate-results/player-prop-forecasts.csv`, which is included in the uploaded slate artifact. Forecasts without a verified event ID/kickoff or with post-kickoff timestamps are not archived.
