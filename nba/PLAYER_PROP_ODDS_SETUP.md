# NBA player-prop odds setup

The NBA workflow can now attach sportsbook player-prop lines to the historical player projections.

## Provider and book

The adapter uses SportsGameOdds' NBA events endpoint and requests DraftKings. ESPN's official sportsbook and odds provider is DraftKings; ESPN BET was rebranded to theScore Bet on December 1, 2025. The provider is external and is not an official ESPN API.

The adapter currently imports the main full-game lines for:
- Points
- Rebounds
- Assists
- Points + rebounds + assists (PRA)

It requires both Over and Under prices from the same book and line, checks the player belongs to one of the requested teams, and records the quote timestamp. It does not invent prices or silently substitute a different bookmaker.

## Configure the API key

1. Create a SportsGameOdds account and obtain an API key: https://sportsgameodds.com/player-props-odds-api
2. In the GitHub repository, open **Settings → Secrets and variables → Actions**.
3. Choose **New repository secret**.
4. Set the name to `SPORTSGAMEODDS_API_KEY` and paste the API key as the value.
5. Leave `SPORTSGAMEODDS_BOOKMAKER` set to `draftkings` in the NBA workflow.

The free Amateur plan advertises 2,500 event objects per month, a 10-minute refresh interval, and DraftKings coverage. Check the provider's current terms and limits before relying on it.

## How results are labeled

- If the API key is configured and two-sided quotes are returned, the JSON artifact includes the line, Over/Under prices, book, and quote timestamp beside the player projection.
- If the key is missing or a market is unavailable, the simulator still emits historical-baseline projections but marks the odds feed as unavailable/not configured.
- Provisional projections are never betting-eligible. Confirmed lineups, official injury validation, and calibration remain separate gates.
