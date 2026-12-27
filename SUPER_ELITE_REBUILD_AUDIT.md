# Doug's Elite Game Simulator — Super-Elite Rebuild

Branch: `integration/super-elite-rebuild-20261227`

## Audit findings (2026-12-27)

### NBA

- A dedicated player-prop engine exists in `nba/player_props.py`; the full-slate runner invokes it separately from the team simulator.
- Official NBA injury reports are fetched before the team simulation and roster-cross-checked.
- Confirmed lineup validation requires five confirmed available starters per team for bet-eligible player props; projected lineup support is research-only.
- The team simulator does not translate official injury rows into `home_points` / `away_points`; only manually supplied injury-point values affect team scoring.
- Player props and team scoring therefore use separate availability/impact pathways and are not yet one coherent game model.

### NFL

- The root `main.py` remains a team-level simulator, while separate `player_prop_simulator.py` and `matchup_player_pipeline.py` modules generate player projections and props.
- The NFL player-prop pipeline uses recent nflverse player data, opponent adjustments, and game-day confirmations when supplied. Its volume and efficiency projections still have provisional assumptions and need better workload estimation.
- The NFL prop distribution engine has now been upgraded from one normal approximation to Poisson / negative-binomial count distributions and moment-matched lognormal yardage distributions. Empirical player-game dispersion is used when available; fallback dispersion remains provisional.
- The full-slate runner now accepts per-game official confirmation files and calibrated availability-impact files. If no confirmation file is supplied, it still writes a placeholder and labels those player projections provisional.
- Weekly player/depth/injury context is available, but snap-weighted injury exposure is explicitly a sensitivity indicator, not a calibrated point deduction.
- The team scoring baseline is a transparent blend of team points-for and opponent points-allowed, plus a shrunk yardage adjustment and home-field adjustment; it is not empirically calibrated.
- NFL player props and team scoring are separate and do not share one availability/workload simulation. The current drive simulation is a possession-level approximation, not a play-by-play engine.

### Shared betting controls

- `betting_engine/decision.py` already blocks a BET when data readiness, confirmed availability, out-of-sample calibration, edge, expected value, or quote freshness requirements fail.
- Monte Carlo confidence intervals quantify sampling error, not model accuracy.
- The NFL forecast ledger records forecasts and descriptive Brier metrics, but does not self-certify calibration.

## First implementation slice

Added `betting_engine/availability_impact.py` and tests, connected optional payload consumption to both `nba/simulator.py` and NFL `main.py`, wired per-game payloads through the NBA and NFL slate workflows, and improved the NFL player-prop distribution layer. The shared contract translates *already calibrated* player points-above-replacement into team-score deltas. It:
- requires fresh, timestamped, matchup-specific inputs;
- requires explicit absence probability for questionable/doubtful players;
- treats OUT/INACTIVE as absent and AVAILABLE/PROBABLE as available;
- accounts for both offensive value lost and defensive value lost;
- rejects duplicate players, invalid workload shares, stale feeds, and implausible impact values;
- emits an auditable per-player breakdown.

**Important limitation:** this first slice does not fabricate player impact values and is not yet wired into either simulator's live feed. The next implementation step is to build the sport-specific replacement-value estimators, integrate this contract before Monte Carlo scoring, and connect NFL player-prop projections. Until those steps and historical holdout tests pass, team and player selections remain research-only / PASS where the existing readiness gates require it.

## Eighth implementation slice — evidence-based NBA per-stat baseline selection

The completed NBA historical workflow (run 52189708294) imported 66,691 player-game rows and 6,190 team-game rows, then ran a chronological walk-forward evaluation through 2026-12-26. The descriptive team-score MAE was 9.660 versus a 10.278 league-average baseline across 6,034 team-score forecasts; margin MAE was 11.773 across 3,017 forecasts. Player rolling-last-10 MAE beat the prior-season-to-date baseline for minutes (5.153 vs 5.735), points (4.708 vs 4.848), rebounds (1.946 vs 1.964), assists (1.374 vs 1.394), and blocks (0.515 vs 0.517), but did not beat it for steals (0.736 vs 0.727), turnovers (0.921 vs 0.915), or made threes (0.911 vs 0.910). This evidence is descriptive and does not contain sportsbook prices, prop hit rates, CLV, or ROI.

The backtest now emits a per-stat recommended historical baseline and its selected MAE: rolling last-10 only when it beats the season-to-date baseline on the chronological sample; otherwise the season-to-date baseline is retained. Tests cover this selection rule. This is a backtest diagnostic, not yet a live projection change: the live NBA player-prop engine still requires dedicated chronological tests of its minutes, rate-shrinkage, and distribution assumptions before any per-stat switch is promoted into production projections.

## Seventh implementation slice — NFL QB context propagation and integrity

The NFL full-slate runner now passes the exact per-game pregame QB context file to both the team simulator and player-prop pipeline. The player-prop report records each team's projected QB1, feed availability, official-starter confirmation, and confirmation source as metadata only. It does not apply an unvalidated QB scoring or player-rate adjustment. The prop pipeline rejects mismatched or incomplete QB context rather than silently publishing partial team metadata. Runner and pipeline tests cover context propagation, matchup integrity, and the distinction between feed availability and official starter confirmation.

This closes a context-propagation gap, not the workload-modeling gap: QB context is not yet a shared player/team distribution input, and there is still no validated QB replacement-value coefficient. Defensive player value also remains unavailable from the current player feed; offensive EPA must not be repurposed as defensive value.

## Required implementation sequence

1. NBA: derive calibrated replacement-value estimates from player/lineup history; apply availability adjustments before team Monte Carlo; reconcile player-prop and team-score distributions.
2. NFL: derive player offensive/defensive value above replacement from play-level and snap/route/carry data; apply availability adjustments before team Monte Carlo; build player-prop distributions.
3. Both: project starters, minutes/snaps, usage/routes/targets/carries; separate projected from confirmed lineups; preserve source, timestamp, and confidence for every field.
4. Fix NFL scoring bias with chronological out-of-sample residual analysis; replace uncalibrated scoring coefficients only after backtest evidence.
5. Validate with unit tests, integration tests, chronological holdout backtests, calibration, Brier/log loss, MAE, closing-line value, and ROI after vig.
6. Keep BET/PASS strict; Monte Carlo trial count never substitutes for calibration or data quality.

## Second implementation slice — calibration evaluation foundation

Added `betting_engine/calibration.py` with:
- event-level chronological train/holdout splitting (all forecasts for one event stay together);
- strict timezone-aware issuance timestamps and no mixed timestamps for one event;
- Brier score, log loss, ROC AUC, and reliability-bin summaries for binary markets;
- score forecast bias, MAE, and RMSE;
- explicit interpretation that metrics are evaluation diagnostics, not a self-certification of calibration.

Added unit tests covering temporal separation, event grouping, invalid inputs, probability metrics, and score residual metrics. This is an evaluation foundation only: the repository's historical forecast ledger still needs to be populated with immutable pregame predictions and settled outcomes, then run through rolling/chronological holdouts. No betting edge or ROI claim is made from these utilities.

## Third implementation slice — NBA teammate-absence usage scenarios

Added `nba/usage_redistribution.py` and integrated it into the confirmed-lineup NBA player-prop path. The pipeline now:
- fetches recent, current-team-verified game logs for eligible rostered players, including officially OUT players needed to measure vacated usage;
- estimates a simple usage proxy from field-goal attempts, free-throw attempts and turnovers per 36 minutes;
- compares the recent usage volume of OUT players with active players' confirmed projected minutes;
- applies a conservative, capped (maximum 1.20 by default) research multiplier to active-player points, threes, assists and turnovers;
- records the source, applied multipliers and explicit uncalibrated status in each affected projection;
- emits no multiplier when usage evidence is missing.

This is deliberately **not** described as player points-above-replacement. It does not estimate defense, does not alter team score distributions, and cannot unlock BET eligibility. The usage allocation fraction is a provisional scenario assumption that must be tested on chronological player-prop holdouts before being trusted. Added unit tests and wired them into the main test workflow.

## Fourth implementation slice — NFL teammate-absence workload scenarios

Added `nfl_workload_redistribution.py` and integrated it into `matchup_player_pipeline.py`. The pipeline estimates recent target/carry volume held by players with official OUT/inactive designations, then redistributes a shrunk share to game-day confirmed active starters on the same team. Each player's allocation is weighted by recent offensive snap share, with observed target/carry volume as fallback, so the adjustment is player-specific rather than a blanket multiplier. Target-linked and carry-linked stats are scaled separately, with a default 1.20 cap. Provisional depth-chart candidates are not recipients. Applied multipliers and the role-weight source are returned in the matchup report.

This is explicitly a research-only workload scenario, not a calibrated EPA or team-points-above-replacement model. It does not alter team scoring or betting eligibility. Missing workload data produces no adjustment. Added focused unit tests and wired them into CI.

## Fifth implementation slice — player-prop forecast ledger

Added `betting_engine/player_prop_ledger.py` with append-only forecast IDs, strict pre-kickoff timestamp checks, duplicate-write protection, one-way settlement, push handling, and chronological event-level holdout evaluation. NBA and NFL player-prop command-line pipelines can optionally write priced projections into the shared ledger when the operator supplies a verified event ID and timezone-aware kickoff timestamp. Added tests for both report adapters and ledger integrity, and wired the tests into CI.

The ledger does not auto-settle, calculate realized ROI or closing-line value, or certify calibration. It records predictions for future evidence-based evaluation; records are currently marked not bet-eligible.

## Sixth implementation slice — NFL offensive EPA context

Extended the nflverse player-data aggregation to retain passing, rushing and receiving EPA per game plus per-field observation counts. Added `nfl_offensive_value.py`, which calculates a research-only position-specific EPA-per-snap rate, 25th-percentile replacement baseline, shrinkage toward the positional median, and a projected-snap adjustment for QB/RB/WR/TE. The matchup player-prop report includes this context when source evidence and minimum peer counts are available.

This is not a causal or calibrated player-value estimate: EPA is context-dependent, defensive value is not modeled, and these figures are not team points above replacement. They are not consumed by team scoring or the calibrated availability-impact contract. Added focused tests and wired them into CI.

The NFL full-slate workflow exposes an opt-in forecast-ledger archive input and passes ESPN event IDs and kickoff timestamps into the player-prop CLI. The resulting CSV is included in the uploaded slate artifact; missing schedule identity or invalid pregame timing blocks the write.

## Ledger integrity follow-up

Forecast IDs are idempotent, but a repeated write with the same identity and issuance timestamp must also be byte-for-byte consistent in its prediction, quote and availability fields. The ledger now rejects conflicting rewrites instead of silently keeping the first version. A new prediction must use a new issuance timestamp / forecast ID. A regression test covers this behavior.

## CI verification snapshot — 2026-12-27

The current draft branch completed its latest GitHub Actions checks successfully:
- shared betting-engine tests: passed;
- NBA simulator and backtest tests: passed;
- NBA workflow lint, YAML validation, data-quality check and CLI smoke test: passed;
- full cross-sport unit-test workflow: passed;
- NFL pregame-gated 100,000-trial validation workflow: passed;
- NBA workflow's focused 201-test suite: passed.

The NBA CI smoke test verified the requested CHA-home / LAC-away identity and completed 100,000 trials. This is a deterministic engineering smoke test, not a live betting recommendation.

The latest chronological NBA historical evaluation reported 6,034 team-score observations with rolling score MAE 9.660 versus 10.278 for the league-average baseline, and 3,017 margin observations with MAE 11.773. On verified venue rows, 628 observations had venue-blended score MAE 9.626 versus 9.638 for the all-games baseline. Player rolling MAE versus season-to-date baseline was 5.153 vs 5.735 minutes, 4.708 vs 4.848 points, 1.946 vs 1.964 rebounds, and 1.374 vs 1.394 assists (62,993 rows each). These are forecast-error comparisons, not market-line hit rates or proof of betting profitability.

The same CI data-quality report found current team data for all 30 NBA teams, refreshed 3.78 hours before the check, but several optional features were absent for every team: recent/home/road pace and offensive/defensive ratings, three-point percentage, and opponent three-point volume/accuracy. Because these features are missing, do not interpret the current backtest as validation of a fully featured lineup-adjusted model.

No verified historical sportsbook-line/odds archive is available to establish CLV, vig-adjusted ROI, or market-specific probability calibration. The official injury feeds also do not automatically produce calibrated player impact values. These remain explicit release blockers for any betting-ready claim.

## Seventh implementation slice — NBA defensive box-score history

Extended the third-party NBA historical import to retain steals, blocks and personal fouls when supplied. Historical player context now exposes last-10/last-20 steals, blocks, turnovers and made threes where observed, and the chronological player backtest evaluates these additional stats without filling missing values with zero. Added importer, profile and backtest regression tests.

This is a wider descriptive box-score history, not a defensive player-value estimator. Steals and blocks alone do not measure defensive impact; trusted on/off, lineup, matchup and play-level data are still required before estimating defensive points above replacement or feeding defense into team scoring.
The NBA historical profile now includes minutes-normalized per-36 rates for steals, blocks, turnovers and made threes over last-10 and last-20 windows. These are descriptive rates based on observed values only; they do not estimate on-court defensive impact or causal player value.


## Eighth implementation slice — evidence-based calibration release gate

Added a strict release gate to betting_engine/calibration.py and connected it to the shared player-prop forecast ledger. A chronological holdout now passes calibration only when both over and under forecasts independently satisfy all of the following:
- at least 500 settled non-push forecasts;
- at least 100 distinct game events;
- Brier skill of at least 0.01 versus a constant base-rate forecast;
- log loss better than that base-rate forecast;
- expected calibration error no greater than 0.05.

The ledger now exposes each metric, threshold and blocker and only sets its calibration flag when both sides pass. This prevents a small or weak historical sample from being treated as calibrated merely because it has been evaluated. Calibration passing is still not a profitability claim: market-price integrity, closing-line value, vig-adjusted ROI, availability and full data readiness remain separate release requirements. Added regression tests for sample-size/event-count enforcement and missing event identity.


## Ninth implementation slice — NFL team-market chronological calibration gate

Connected the same evidence-based calibration standard to the NFL team forecast ledger used by the root NFL simulator. The evaluator now:
- partitions settled games chronologically by kickoff, with the latest pregame forecast retained once per unique event;
- excludes forecasts without timezone-aware kickoff and pregame issuance timestamps;
- keeps all outcomes from an event in one holdout partition;
- independently evaluates moneyline, spread and total probabilities on the holdout, excluding ties/pushes from binary scoring;
- requires each market to clear 500 holdout forecasts, 100 distinct events, positive Brier skill of at least 0.01, better log loss than a base-rate forecast, and expected calibration error no greater than 5%.

The shared NFL decision layer now receives a calibration flag that can only become true when all three team markets clear this gate. Current historical coverage is not assumed: missing or insufficient timestamped settled forecasts keep the gate closed. This does not certify player props or prove ROI/CLV.


## Tenth implementation slice — chronological test of the live NBA player-rate blend

Extended the NBA walk-forward backtest to evaluate the live player-projection central estimate itself, not just rolling and season-to-date averages. For each player/stat forecast, the diagnostic recreates the production rate shrinkage (season rate weighted by 8, recent-five rate weighted by the observed recent sample count) and the production minutes blend (65% prior season average, 35% prior-five average). Minutes are evaluated using the same minutes blend. Every forecast uses only games dated before the target game; same-day and future observations remain excluded.

The report now compares this live minutes/rate blend against rolling-last-10 and season-to-date baselines and only recommends it when it beats both on the same chronological observations. This is a diagnostic candidate, not an automatic production change: the live Monte Carlo distribution also samples recent game-level rates and minutes, so central-estimate MAE alone does not validate its tails, over/under probabilities, or correlation structure. CI must pass before accepting this slice. Historical sportsbook odds are still required for market calibration, CLV and ROI.


## Eleventh implementation slice — measured NBA live-blend comparison

The full NBA workflow run 52190382285 completed successfully on the preceding implementation head. Its chronological report evaluated 62,993 player-game forecasts per stat. The production-like minutes blend MAE was 5.250 versus 5.153 for rolling-last-10 and 5.735 for season-to-date, so rolling-last-10 remains the better diagnostic minutes baseline. For points, rebounds, assists, blocks, turnovers and made threes, the live minutes/rate blend beat both simple baselines (MAE 4.693, 1.924, 1.358, 0.514, 0.909 and 0.901 respectively). For steals, it did not beat season-to-date (0.727). These findings support further controlled tests, not an automatic production change: no live distribution tails, prop-line probabilities, vig adjustment, CLV or ROI were validated.

The historical player backtest was then refactored to maintain running season sums and a bounded recent window rather than repeatedly rebuilding/scanning every player's full prior history for each forecast. Recent-five game-window semantics are retained, including missing optional stat rows. This is a performance-only refactor intended to make repeated chronological evaluation practical; the latest commit's CI must confirm equivalence before the change is accepted.
