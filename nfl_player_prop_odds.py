"""The Odds API adapter for current NFL player-prop lines.

Queries one matched event for the requested markets. It preserves one bookmaker's
Over/Under pair at the same line and never fabricates missing quotes.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
import urllib.error
from datetime import date, datetime, timezone, timedelta
from zoneinfo import ZoneInfo

from nfl_teams import NFL_TEAMS

SPORT = "americanfootball_nfl"
MARKET_TO_STAT = {
    "player_pass_yds": "passing_yards",
    "player_pass_completions": "completions",
    "player_pass_attempts": "passing_attempts",
    "player_pass_tds": "passing_tds",
    "player_pass_interceptions": "interceptions",
    "player_rush_yds": "rushing_yards",
    "player_rush_attempts": "carries",
    "player_rush_tds": "rushing_tds",
    "player_receptions": "receptions",
    "player_reception_yds": "receiving_yards",
    "player_reception_tds": "receiving_tds",
}
MARKETS = ",".join(MARKET_TO_STAT)


def _get_json(url: str) -> dict | list:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            detail = (
                "The Odds API returned HTTP 401 Unauthorized. Replace the ODDS_API_KEY "
                "GitHub Actions repository secret with a valid, active The Odds API key; "
                "the key is not printed in logs. Then rerun the workflow."
            )
        elif exc.code == 403:
            detail = (
                "The Odds API returned HTTP 403 Forbidden. Check that the ODDS_API_KEY "
                "account has access to NFL player-prop markets and sufficient quota."
            )
        elif exc.code == 429:
            detail = "The Odds API rate limit or quota was exceeded; check account usage and retry later."
        else:
            detail = f"The Odds API returned HTTP {exc.code}: {exc.reason}"
        raise RuntimeError(detail) from exc
    except Exception as exc:
        raise RuntimeError(f"The Odds API request failed: {exc}") from exc
    if not isinstance(payload, (dict, list)):
        raise RuntimeError("The Odds API returned an unexpected payload.")
    return payload


def _name_key(value: str) -> str:
    tokens = re.findall(r"[a-z0-9]+", str(value).casefold())
    while tokens and tokens[-1] in {"jr", "sr", "ii", "iii", "iv"}:
        tokens.pop()
    return " ".join(tokens)


def _event_date(event: dict) -> date | None:
    raw = event.get("commence_time")
    if not raw:
        return None
    try:
        stamp = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return stamp.astimezone(ZoneInfo("America/New_York")).date()
    except (TypeError, ValueError):
        return None


def fetch_nfl_player_prop_lines(home: str, away: str, game_date: date,
                                api_key: str, player_pool: dict,
                                bookmaker: str = "draftkings", region: str = "us",
                                now: datetime | None = None,
                                max_age_hours: int = 6) -> tuple[dict, dict]:
    """Return TEAM:Player:stat two-sided lines from one bookmaker and event."""
    if not api_key or not api_key.strip():
        raise RuntimeError("ODDS_API_KEY is not configured.")
    home, away = home.upper(), away.upper()
    if home not in NFL_TEAMS or away not in NFL_TEAMS or home == away:
        raise ValueError("A valid, distinct NFL home and away team is required.")

    query = urllib.parse.urlencode({"apiKey": api_key.strip()})
    events_url = f"https://api.the-odds-api.com/v4/sports/{SPORT}/events?{query}"
    events = _get_json(events_url)
    if not isinstance(events, list):
        raise RuntimeError("The Odds API events response was not a list.")
    candidates = [
        event for event in events
        if isinstance(event, dict)
        and event.get("home_team") == NFL_TEAMS[home]
        and event.get("away_team") == NFL_TEAMS[away]
        and _event_date(event) == game_date
    ]
    if not candidates:
        raise RuntimeError(f"No matching Odds API event found for {away} at {home} on {game_date}.")
    event = sorted(candidates, key=lambda item: item.get("commence_time", ""))[0]
    event_id = event.get("id")
    if not event_id:
        raise RuntimeError("The matched Odds API event has no event ID.")

    params = urllib.parse.urlencode({
        "apiKey": api_key.strip(),
        "regions": region,
        "markets": MARKETS,
        "oddsFormat": "american",
        "dateFormat": "iso",
    })
    odds_url = f"https://api.the-odds-api.com/v4/sports/{SPORT}/events/{event_id}/odds?{params}"
    payload = _get_json(odds_url)
    if not isinstance(payload, dict):
        raise RuntimeError("The Odds API event-odds response was not an object.")

    pool_rows = player_pool.get("players", []) if isinstance(player_pool, dict) else []
    roster_lookup = {
        _name_key(row.get("name", "")): row.get("team")
        for row in pool_rows if isinstance(row, dict) and row.get("name")
    }
    now = now or datetime.now(timezone.utc)
    now = now.astimezone(timezone.utc)
    books = payload.get("bookmakers") or []
    selected_book = next((book for book in books if book.get("key") == bookmaker), None)
    if selected_book is None:
        raise RuntimeError(f"{bookmaker} player-prop markets are not available for this event.")

    grouped = {}
    timestamps = []
    for market in selected_book.get("markets") or []:
        stat = MARKET_TO_STAT.get(market.get("key"))
        if not stat:
            continue
        updated = market.get("last_update")
        if not updated:
            continue
        try:
            market_timestamp = datetime.fromisoformat(str(updated).replace("Z", "+00:00"))
            if market_timestamp.tzinfo is None:
                continue
            market_timestamp = market_timestamp.astimezone(timezone.utc)
        except ValueError:
            continue
        age = now - market_timestamp
        if age < timedelta(minutes=-5) or age > timedelta(hours=max_age_hours):
            continue
        timestamps.append(market_timestamp)
        for outcome in market.get("outcomes") or []:
            player_name = outcome.get("description")
            side = str(outcome.get("name", "")).casefold()
            point = outcome.get("point")
            price = outcome.get("price")
            if not player_name or side not in {"over", "under"} or point is None or price is None:
                continue
            team = roster_lookup.get(_name_key(player_name))
            if team not in {home, away}:
                continue
            key = (team, player_name, stat, float(point))
            grouped.setdefault(key, {"quoted_at_utc": market_timestamp.isoformat()})[side] = float(price)

    lines = {}
    for (team, player, stat, point), sides in grouped.items():
        if "over" not in sides or "under" not in sides:
            continue
        key = f"{team}:{player}:{stat}"
        lines[key] = {
            "line": point,
            "over_odds": sides["over"],
            "under_odds": sides["under"],
            "source": f"The Odds API / {selected_book.get('title', bookmaker)}",
            "bookmaker": bookmaker,
            "quoted_at_utc": sides["quoted_at_utc"],
        }
    if not lines:
        raise RuntimeError(f"No two-sided {bookmaker} player-prop quotes matched players on {home}/{away}.")
    checked_at = max(timestamps).isoformat() if timestamps else now.isoformat()
    return lines, {
        "provided": True,
        "source": f"The Odds API / {selected_book.get('title', bookmaker)}",
        "bookmaker": bookmaker,
        "checked_at_utc": checked_at,
        "event_id": event_id,
        "markets_requested": list(MARKET_TO_STAT),
        "quoted_props": len(lines),
    }
