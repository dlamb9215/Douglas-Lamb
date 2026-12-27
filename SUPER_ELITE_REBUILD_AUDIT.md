# Doug's Elite Game Simulator — Super-Elite Rebuild

Branch: `integration/super-elite-rebuild-20261227`

## Audit findings (2026-12-27)

### NBA

- A dedicated player-prop engine exists in `nba/player_props.py`; the slate runner invokes it separately from the team simulator.
- Official NBA injury reports are fetched and roster-cross-checked.
- Confirmed lineup validation exists and requires five confirmed available starters per team for bet-eligible player props.
- Projected lineup support exists for provisional research output.
- The team simulator's automatic injury report is fetched **after** the initial team simulation. The report is used for readiness/availability gating, but its injury rows do not change `home_points` or `away_points`.
- Team score changes currently come only from manually supplied `--home-injury-points` / `--away-injury-points`, which are not derived from the official injury report.
- Therefore NBA player availability and team scoring are not yet joined into one coherent game model.

### NFL

- The current root `main.py` is a team-level simulator. Its README explicitly says player props are not part of the active engine.
- Weekly player/depth/injury context is available, but the reported snap-weighted injury exposure is explicitly a sensitivity indicator, not a calibrated point deduction.
- The scoring baseline is a transparent blend of team points-for and opponent points-allowed, plus a shrunk yardage adjustment and home-field adjustment. The README says this scoring adjustment is not empirically calibrated.
- Final official inactives and confirmed starters are not fully integrated into the scoring model.
- The current drive simulation is a possession-level approximation, not a play-by-play engine.

### Shared betting controls

- `betting_engine/decision.py` already blocks a BET when data readiness, confirmed availability, out-of-sample calibration, edge, expected value, or quote freshness requirements fail.
- Monte Carlo confidence intervals quantify sampling error, not model accuracy.
- The NFL forecast ledger records forecasts and descriptive Brier metrics, but does not self-certify calibration.

## First implementation slice

Added `betting_engine/availability_impact.py` and tests. This is a strict, cross-sport contract for translating *already calibrated* player points-above-replacement into team-score deltas. It:
- requires fresh, timestamped, matchup-specific inputs;
- requires explicit absence probability for questionable/doubtful players;
- treats OUT/INACTIVE as absent and AVAILABLE/PROBABLE as available;
- accounts for both offensive value lost and defensive value lost;
- rejects duplicate players, invalid workload shares, stale feeds, and implausible impact values;
- emits an auditable per-player breakdown.

**Important limitation:** this first slice does not fabricate player impact values and is not yet wired into either simulator's live feed. The next implementation step is to build the sport-specific replacement-value estimators, integrate this contract before Monte Carlo scoring, and connect NFL player-prop projections. Until those steps and historical holdout tests pass, team and player selections remain research-only / PASS where the existing readiness gates require it.

## Required implementation sequence

1. NBA: derive calibrated replacement-value estimates from player/lineup history; apply availability adjustments before team Monte Carlo; reconcile player-prop and team-score distributions.
2. NFL: derive player offensive/defensive value above replacement from play-level and snap/route/carry data; apply availability adjustments before team Monte Carlo; build player-prop distributions.
3. Both: project starters, minutes/snaps, usage/routes/targets/carries; separate projected from confirmed lineups; preserve source, timestamp, and confidence for every field.
4. Fix NFL scoring bias with chronological out-of-sample residual analysis; replace uncalibrated scoring coefficients only after backtest evidence.
5. Validate with unit tests, integration tests, chronological holdout backtests, calibration, Brier/log loss, MAE, closing-line value, and ROI after vig.
6. Keep BET/PASS strict; Monte Carlo trial count never substitutes for calibration or data quality.
