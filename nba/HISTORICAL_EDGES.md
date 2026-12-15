# Historical edge engine (no paid API key)

The GitHub Actions workflow imports public NBA player game logs automatically on pushes, manual simulator launches, and a daily scheduled refresh, then builds the local historical feature file. No paid API key is required.

## Automatic data source

`nba.historical_import` discovers the latest season CSV exports in the public
[xtheredshirtx NBA game-log repository](https://github.com/xtheredshirtx/fanduel-player-data/tree/main/NBA/csv).
It downloads the 2024-25, 2025-26, and current-season files available there and
normalizes player minutes, points, rebounds, and assists. It derives team scores
by summing player points and matching opponent team-game totals.

The upstream project says its box-score statistics are derived from public NBA
box scores and refreshed after slates. This is a third-party dataset, not an
official NBA endpoint. It is provided for personal research; review upstream
terms before redistribution or commercial use. The workflow records source
filenames, dates, row counts, and limitations in
`nba/data/historical_source_manifest.json`.

## Features and coverage

- Player rolling last-10 and last-20 minutes, points, rebounds, and assists.
- Team overall and last-20 game summaries, including scoring, margin, and
  shrunk win percentage.
- Home/away summaries are produced only when a verified `is_home` value exists.
  The current upstream player-game CSV does not include venue, so this source
  cannot support trustworthy home/away splits; the output marks them unavailable.
- All records on or after the as-of date are excluded to prevent future leakage.
- Duplicate player-game conflicts and implausible minutes/stat rows are rejected.
- Team scores are derived from player box-score points; team-game rows missing
  an opponent's matching player records are omitted.

## Run locally

```bash
python -m nba.historical_import --output-dir nba/data
python -m nba.historical_edges
python -m nba.historical_backtest
python -m unittest -v nba.test_historical_import nba.test_historical_edges nba.test_historical_backtest nba.test_historical_player_profiles
```

Outputs: `nba/historical_edges.json` and `nba/historical_backtest.json`. The walk-forward backtest reports team score/margin and player-stat forecast errors against simple baselines. Missing data produces an explicit
`no_historical_team_data` status; no synthetic records are created.

## Betting safeguards

- The walk-forward report evaluates forecast error only; it does not use same-day or future rows. It must be reviewed before any model adjustment is enabled.\n- These game logs do not contain historical sportsbook lines or odds. They
  cannot establish historical over/under hit rates, closing-line value, or ROI.
- Player game logs are descriptive context only. They do not alter projected
  player-prop probabilities.
- Team historical features are reported separately; they are not applied to
  Monte Carlo probabilities until chronological holdout backtests show a
  repeatable improvement.
- Keep official current injury reports, active rosters, and confirmed lineups
  separate from historical performance. Historical appearances do not prove a
  player is active today.
- Evaluate on strictly chronological holdouts and compare calibration, Brier
  score, log loss, and market-adjusted ROI before enabling any model adjustment.
