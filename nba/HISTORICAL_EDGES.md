# Historical edge engine (no paid API key)

The historical engine is offline and reads public CSV exports placed in `nba/data/`.
It makes no network calls and requires no API credentials.

## Inputs

Copy the example files and populate them with actual historical game-log rows:

- `historical_team_games.csv`: `game_date,team,opponent,is_home,points_for,points_against`
- `historical_player_games.csv`: `game_date,player,team,minutes,points,rebounds,assists`

Use one row per team per game and one row per player appearance. Dates are ISO `YYYY-MM-DD`.
The team field uses the simulator's team abbreviations. Do not include future games.
Historical player statistics describe performance only; they do not establish over/under hit
rates without historical sportsbook lines.

## Build

```bash
python -m nba.historical_edges
python -m unittest -v nba.test_historical_edges
```

Output: `nba/historical_edges.json`. Missing datasets produce an explicit
`no_historical_team_data` status and empty edge maps, never fabricated numbers.

## Safeguards

- All rows on or after `--as-of` are excluded.
- Small samples are shrunk toward neutral baselines.
- Historical trends are descriptive, not claims of profitable betting edges.
- The existing prediction and player-prop ledgers remain the source for prospective
  out-of-sample model evaluation. Use closing odds/lines to assess CLV and ROI.
- No historical adjustment is applied to the live Monte Carlo model until the data
  is populated and a chronological holdout demonstrates incremental improvement.
