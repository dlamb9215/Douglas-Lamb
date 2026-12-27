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
- The NFL player-prop simulator converts analyst-supplied workload and efficiency assumptions into player means, then uses normal-approximation distributions. Its own documentation says dispersion requires historical calibration.
- The matchup pipeline uses the refreshed player pool, opponent adjustments, and game-day confirmations when supplied. The full-slate runner currently writes a placeholder confirmation file, so its player projections are not official-active-confirmed.
- Weekly player/depth/injury context is available, but snap-weighted injury exposure is explicitly a sensitivity indicator, not a calibrated point deduction.
- The team scoring baseline is a transparent blend of team points-for and opponent points-allowed, plus a shrunk yardage adjustment and home-field adjustment; it is not empirically calibrated.
- NFL player props and team scoring are separate and do not share one availability/workload simulation. The current drive simulation is a possession-level approximation, not a play-by-play engine.

### Shared betting controls

- `betting_engine/decision.py` already blocks a BET when data readiness, confirmed availability, out-of-sample calibration, edge, expected value, or quote freshness requirements fail.
- Monte Carlo confidence intervals quantify sampling error, not model accuracy.
- The NFL forecast ledger records forecasts and descriptive Brier metrics, but does not self-certify calibration.

## First implementation slice

Added `betting_engine/availability_impact.py` and tests, and connected optional payload consumption to both `nba/simulator.py` and NFL `main.py`. This is a strict, cross-sport contract for translating *already calibrated* player points-above-replacement into team-score deltas. It:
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
