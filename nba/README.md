# Doug's Elite NBA Simulator

A team-level NBA forecasting and betting-analysis engine. It is separate from the NFL simulator.

## Included model features
- Matchup pace estimate and offensive rating versus opposing defensive rating.
- NBA Four Factors: effective field-goal percentage, turnover rate, offensive rebounding rate and free-throw rate, plus opponent-side factors.
- Full-season statistics blended with the prior season using an eight-game prior weight.
- Recent-form features are supplied by the free historical box-score import when the file is fresh and each team has at least eight valid advanced-metric games; otherwise neutral/current-season baselines remain in use.
- Recent home/road efficiency splits are enriched from completed, non-neutral ESPN scoreboard events over the most recent 120 days; unverified or unmatched games remain venue-unknown.
- Team scoring variance uses a recent historical score standard deviation when enough valid games exist; otherwise it uses the documented fallback.
- Schedule adjustments for rest, back-to-backs and travel distance. When `--game-date` is supplied, the simulator checks ESPN's public scoreboard for the matchup, derives each team's days of rest from the prior 10 calendar days, and removes home-court advantage for a neutral-site event. Travel distance remains unset unless verified itinerary/venue coordinates are available.
- Optional official NBA injury-report PDF ingestion by game date, including player status rows and team-submission warnings. It reports Out/Questionable/Doubtful/Probable/Available designations but does not invent player-minute or team-point impacts; those still require player-level modeling.
- Correlated full-game and first-half Monte Carlo score distributions. Regulation ties are resolved with stochastic five-minute overtime periods so NBA moneyline probabilities do not split regulation ties as half-wins.
- Full-game moneyline confidence intervals plus first-half moneyline win/tie probabilities.
- Spread and total probabilities, pushes, projected score, projected margin, projected total, and model-vs-line edge.
- 1,000,000 baseline trials; borderline matchups refine to 5,000,000 trials.
- Fixed seeds and machine-readable JSON output for auditability.
- Betting leans require both at least 55% model probability and at least 1.5 points of model line edge. Otherwise the output is PASS.
- Historical evaluation utility reports point MAE, margin/total MAE, Brier score, log loss, calibration buckets, hit rates and optional closing-line movement.
- Optional The Odds API v4 integration retrieves current NBA moneyline, spread and total markets across US books, selects best prices at the selected consensus line, reports no-vig market probabilities and calculates expected net value per $100 risked. Manual odds remain supported. Spread/total EV accounts for pushes as stake refunds; moneyline ties are split evenly between teams in the model estimate.
- A shared data-quality gate validates all 30 expected teams, metric ranges, season metadata, timezone-aware timestamps and 72-hour freshness; it reports early-season sample-size and unavailable-feature warnings without inventing values.

## Output scope
The team engine provides moneyline probabilities plus spread and game-total analysis for full game and first half. Each matchup report also includes a source-backed home/away team comparison for pace, offensive/defensive ratings, Four Factors, opponent factors, three-point profile, recent form, verified venue ratings and scoring variance; unavailable fields remain null rather than fabricated. No alternate spreads are created. The experimental `nba.player_props` pipeline builds player points/rebounds/assists/three-pointers-made/steals/blocks/blocks-plus-steals/PRA projections from ESPN and NBA Stats game logs, with matching DraftKings sportsbook lines when the SportsGameOdds feed supplies them. It also reports a descriptive per-36 usage-volume proxy from FGA, FTA and turnovers when those fields are present; this is not the official NBA usage percentage and does not independently adjust probabilities. It requires a fresh confirmed-lineup/minutes input. Player props are separate from the team score model and are not yet calibrated betting recommendations.

## Settlement and ongoing calibration
The scheduled/manual NBA settlement workflows now generate versioned backtest reports after settling completed game and player-prop ledgers. Game reports are written to `nba/ledger/backtest-report.json`; player-prop reports are written to `nba/ledger/player_prop_backtest.json`. Both include chronological event-level holdouts when timestamped settled forecasts exist. Pending-only ledgers return an explicit not-ready status. Neither report automatically approves bets: calibration remains disabled until the holdout sample, market comparison, and independent review gates are met.

## Refresh data
Run the **Update NBA Statistics** workflow. It requests current and prior-season ESPN-derived team aggregates through DunkAPI. The updater validates all 30 teams and writes only after both season requests and data checks succeed. It preserves the last good file if a refresh fails.

To fetch the official injury report, supply `game_date` and enable `auto_injuries`; this downloads the latest NBA league injury-report PDF for that date and fails closed if only stale reports are available. To enable live sportsbook lines, add an `ODDS_API_KEY` Actions secret and select `auto_odds` when launching the matchup workflow. The integration uses The Odds API v4 featured NBA markets; coverage and quota depend on the account plan. Without the secret, leave `auto_odds` disabled and enter actual sportsbook lines/prices manually. The scheduled updater uses the 2026-27 season and 2025-26 as the prior baseline. Confirm the season settings when a new season begins. It requires the `DUNKAPI_API_KEY` Actions secret. The team-stat provider does not currently supply all opponent Four Factors, recent form, home/road splits, rotations, 3P accuracy, or team game-log residual distributions; the model uses documented neutral/fixed fallbacks rather than fabricating these fields. The matchup workflow rejects data older than 72 hours. ESPN's public scoreboard adapter supplies schedule event identity, neutral-site status and recent rest context, but it is an undocumented feed and does not replace official NBA injury reports or a supported data contract.

## Run on GitHub
1. Open Actions.
2. Run **Update NBA Statistics** and confirm it completes successfully.
3. Run **Run Doug's Elite NBA Simulator**.
4. Enter home/away abbreviations and manual team-level injury point adjustments. Leave `game_date` blank to use the current calendar date in America/New_York, or enter an explicit YYYY-MM-DD date for a future/historical matchup. The workflow uses that same effective date for ESPN schedule/rest/neutral-site context, the official NBA injury report and player props. The optional `player_props` stage fetches rosters, game logs and the official injury report, but **withholds every player prop unless you also supply a fresh `confirmed_lineups_json` input** with confirmed players, availability and projected minutes/uncertainty. This prevents roster membership from being mistaken for a confirmed game lineup. For manual player-prop lines, provide a JSON mapping of player names to stat lines using `--lines-json`. Either select `auto_odds` (after adding `ODDS_API_KEY`) or enter actual sportsbook lines and prices manually. Enable `auto_injuries` to fetch the NBA's official injury report.
5. Keep the default 1,000,000 trials. The engine increases borderline runs to 5,000,000.
6. Download the text and JSON results artifact.

Spread convention: enter the home team's sportsbook line (for example, -4.5 when the home team is favored). Enter only the actual market line; no alternate line recommendations are generated.

## Run locally
```bash
python -m pip install numpy
python -m unittest -v nba.test_simulator nba.test_backtest nba.test_data_quality nba.test_schedule nba.test_odds nba.test_injuries nba.test_player_props nba.test_player_props_backtest
python -m nba.simulator --home BOS --away NYK --spread -3.5 --total 221.5 --trials 1000000
```

## Automated code checks
The `NBA Simulator CI` workflow runs unit tests, backtest tests, 30-team data validation, and a command-line smoke test on relevant code changes. Passing CI validates software behavior, not predictive accuracy.

## Confirmed player props and validation

The experimental player-prop workflow requires a fresh, timezone-aware lineup JSON input. The top-level object must include `source`, `confirmed_at` and `teams`. The timestamp must be no more than 12 hours old. Team keys must match the provider codes (for example, `BOS`, `NY`, `GS`, `NO`; `NYK` is normalized to `NY`).

Example:
```json
{
  "source": "Official team lineup report",
  "confirmed_at": "2026-11-09T18:30:00-05:00",
  "teams": {
    "BOS": {
      "Player Name": {
        "confirmed": true,
        "status": "available",
        "minutes": 34,
        "minutes_sd": 2.5
      }
    },
    "NY": {
      "Another Player": {
        "confirmed": true,
        "status": "probable",
        "minutes": 32,
        "minutes_sd": 3
      }
    }
  }
}
```

Each projected player must be explicitly confirmed, available/probable, and have a bounded game-specific minutes estimate. Players absent from the supplied lineup, questionable/doubtful/out, or with uncertain minutes are withheld. The official NBA injury report is also checked. If the lineup input is missing, stale, incomplete or untrusted, the player-prop artifact reports that props were withheld instead of generating picks. The player-prop model remains experimental: usage changes, matchup-position defense and teammate-absence impact are not automatically inferred. For documented sensitivity analysis, a confirmed lineup player entry may optionally include `stat_rate_multipliers`, a mapping of `points`, `rebounds`, `assists`, `threes`, `steals`, `blocks`, or `turnovers` to finite multipliers from 0.5 through 1.5. Example: `"stat_rate_multipliers": {"points": 1.10, "assists": 1.05}`. These are analyst-supplied scenario assumptions, not measured usage redistribution or automatic injury adjustments. They affect the selected stat rates and correlated combo markets; absent the field, the baseline projection is unchanged. Record the source and rationale for each scenario outside the model output before using it.

Archive player-prop rows with `player,stat,projection,actual,line,over_probability` in a CSV and run:
```bash
python -m nba.player_props_backtest --csv nba/player_prop_history.csv
```
This reports projection MAE, Brier score, log loss, hit rate and probability calibration for points, rebounds, assists, threes, steals, blocks, blocks-plus-steals and PRA. Unsettled ledger rows and pushes are excluded from binary over/under scoring. When forecast and game-start timestamps are present, it also reports a chronological event-level 70/30 development/holdout split, keeping every player from the same game on one side of the split. Rows without timing remain descriptive only and cannot establish out-of-sample calibration. A holdout below 200 bets per stat is not sample-sufficient for review; even a larger holdout is not an automatic betting approval. Never tune and evaluate on the same games.

### Historical box-score feature integration
The free historical importer now retains FGM/FGA/3PM/3PA/FTA/offensive rebounds/defensive rebounds/turnovers when present in the source and derives estimated possessions (FGA - offensive rebounds + turnovers + 0.44 × FTA), pace, offensive/defensive rating and Four Factors. The rolling historical feature builder summarizes the most recent 20 team games and estimates team scoring variance when at least five scores are available. The simulator consumes this context only when the historical file is ready, no more than 14 days old, and has at least eight valid advanced-metric games for that team. Four Factors and shot-profile inputs receive a maximum 20% blend; recent pace/efficiency are then blended through the simulator's documented recent-form weight, and scoring variance is partially blended with the neutral fallback. Recent home/road efficiency splits are added only when completed, non-neutral ESPN scoreboard events verify the venue; this still does not create sportsbook-line hit rates or proof of profitability. The upstream game-log export is third-party and must be reviewed for its terms and accuracy.

## Historical validation
Build a CSV of archived pregame predictions and final scores with the columns described in `nba/backtest.py`. Run:
```bash
python -m nba.backtest --csv nba/historical_predictions.csv
```
Do not call the model calibrated until it has enough chronologically separated out-of-sample games and its calibration, Brier score, log loss, MAE and closing-line value have been reviewed. The backtest script evaluates data supplied to it; it does not fabricate historical predictions or results.

For imported historical game logs, run:
```bash
python -m nba.historical_backtest --as-of 2026-12-17
```
This walk-forward report includes player/team rolling-score baselines and a separate verified home/road scoring baseline. The venue baseline uses only prior same-venue games and compares against an all-venue baseline on the same sample; it is not the full live model and does not establish a betting edge.

## Known limitations
- Team-level injury point adjustments are manual. No official inactive/lineup feed is currently integrated.
- Rest days, neutral-site status and approximate arena-to-arena travel distances can be fetched from ESPN's public scoreboard when a game date is supplied. Travel uses great-circle distance, not actual flight routes. ESPN's feed is undocumented and may change; schedule lookup failure blocks the requested auto-context run.
- Official NBA injury designations are ingested, but the system does not automatically verify starting lineups or player rotations. Player props require a fresh, user-supplied confirmed lineup and game-specific minutes file; missing, stale or uncertain entries are withheld. Player-level injury impact estimates and a calibrated player-prop probability model are not implemented. The separate manual player-prop simulator also requires verified user-supplied inputs. Play-by-play possession simulation is not implemented. Live featured odds require the user to add an Odds API key and enable the workflow input.
- The score distribution is a transparent approximation pending fitting against historical game residuals. One million trials reduce Monte Carlo sampling noise; they do not correct bad inputs or model misspecification.
- Probabilities are estimates, not guaranteed outcomes or proof of a profitable betting edge.

 
## Data-readiness gate

`python -m nba.data_quality --data nba/team_stats.json --max-age-hours 72` is run by the CI, statistics-refresh and matchup workflows. It blocks incomplete, malformed, future-dated or stale team data and reports warnings for small current-season samples and provider fields that are unavailable. Passing this gate means the input file is structurally ready; it does not establish predictive calibration or a profitable betting edge.


## ESPN BET line comparison (new)
The matchup workflow now enables the ESPN BET odds adapter by default. It uses ESPN's public Core API event-odds collection and selects ESPN BET by provider ID 68. It does not silently replace ESPN BET with FanDuel, DraftKings, a consensus line, or another sportsbook. If ESPN BET has not posted a market or ESPN's feed is unavailable, the matchup workflow stops with an explicit error so the user does not mistake another book's price for ESPN BET.

For each event, the adapter records the retrieval timestamp and provider, normalizes current moneyline/spread/total prices, and captures opening spread, total and moneyline fields when ESPN supplies them. The simulator compares full-game Monte Carlo probabilities with two-way no-vig ESPN BET probabilities, reports probability edge in percentage points, and calculates expected net value per $100 risked. Spread/total expected value includes push handling. Opening-to-current line differences are included in the JSON artifact and printed for audit. Markets ESPN BET has not posted remain unavailable; the engine does not invent a line.

ESPN's public Core API is an undocumented public feed and can change or omit markets. The feed's provider ID and field names are validated in tests, but availability and prices must be checked at run time. ESPN BET prices are snapshots, not guaranteed executable offers. The model's probability edge is not proof of profitability; retain out-of-sample calibration and closing-line-value tracking before increasing stakes.

## Model upgrade audit (December 2026)

The repository already contains separate team Monte Carlo, player-prop projection, official injury-report ingestion, confirmed-lineup gating, market comparison, forecast ledgers, settlement, and chronological backtest modules. These are not interchangeable: a passing unit test or a million Monte Carlo trials verifies software behavior or sampling precision, not predictive accuracy. The live workflow must be evaluated with archived pregame inputs and settled outcomes before any confidence threshold or weighting is promoted.

The manual matchup workflow now leaves `game_date` blank by default so GitHub Actions resolves the current calendar date in `America/New_York`; a hard-coded prior date could silently run schedule, injury and player-prop context for the wrong day. Enter an explicit date only for a future or historical matchup.

Remaining evidence-gated work: (1) obtain a supported, timestamped source for confirmed rotations and player minutes; (2) expand team features only where source coverage is verified; (3) calibrate player-prop probabilities on chronological event-level holdouts; (4) compare market and model probabilities using timestamped executable prices; (5) require matchup identity and data freshness gates before publishing; (6) evaluate performance by market, stat and confidence bucket; and (7) promote model changes only when untouched holdout metrics improve. Until these gates are met, player-prop outputs without confirmed lineup/minutes remain research-only and all probabilities remain estimates.

## Repository ledger audit — 2026-12-22

A read-only audit of the committed prediction ledgers found 355 settled, timestamped pregame team forecasts across 180 unique event IDs. An event-level chronological 70/30 split leaves 55 unique holdout events and 158 forecast rows in the holdout. The holdout score MAE is 9.51 home points, 8.21 away points, 13.94 combined points and 11.47 margin points. The available holdout market rows are 158 moneyline, 61 spread and 61 total observations. These figures are descriptive only: repeated forecasts can exist for one event, market coverage is incomplete, and the historical ledger spans changing model commits, so this is not a clean prospective untouched experiment. The current backtest gate still requires at least 200 holdout rows per market for review; it does not approve betting automatically.

The player-prop ledger contains 3,251 archived rows but **zero settled outcomes** and zero rows marked bet-eligible. Therefore player-prop calibration cannot be measured from the current ledger. Player projections without fresh official game-specific confirmed starters and minutes remain research-only. No supported licensed rotation/minutes feed is configured in the repository; recent ESPN game logs are estimates, not confirmation.

The current team-stat file is timestamped 2026-12-22 and passes the 72-hour freshness and structural CI gate. Its provider does not supply several opponent Four Factors, recent form, verified home/road splits, three-point accuracy, or team score variance; the model transparently uses neutral priors or documented fallbacks. These unavailable inputs must not be described as completed source-backed feature upgrades.

**Release decision:** keep calibration and betting-eligibility gates closed. The passing CI proves software checks pass; it does not establish predictive superiority or profitability. A clean prospective evaluation requires timestamped pregame predictions, settled outcomes, market quote timestamps, sufficient per-market holdout samples, and independent review before any weights or confidence thresholds are promoted.

### Defensive box-score history (descriptive, not player defensive value)

The public historical import now retains steals, blocks and personal fouls when the source provides them. Historical player profiles and chronological backtests report steals and blocks (plus turnovers and made threes when available). These are box-score outcome forecasts only; they do not estimate on/off defensive impact, rim deterrence, matchup responsibility or causal defensive points above replacement. Missing source columns remain unavailable and are not converted into zero.
The descriptive historical player profile also reports minutes-normalized per-36 rates for steals, blocks, turnovers and made threes over the last 10 and 20 imported games. Rates are based only on games with the relevant stat observed and are context, not defensive-impact or betting-edge estimates.
