"""SportsGameOdds adapter for pregame NBA player prop lines.

The ESPN app's official sportsbook/odds provider is DraftKings. This adapter
retrieves DraftKings prices and can be configured for another supported book.
It never invents a line or price.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Any


BASE_URL = "https://api.sportsgameodds.com/v2/events"
STAT_MAP = {
    "points": "points",
    "rebounds": "rebounds",
    "assists": "assists",
    "points+rebounds+assists": "pra",
    "points_rebounds_assists": "pra",
    "threepointersmade": "threes",
    "steals": "steals",
    "blocks": "blocks",
    "blocks+steals": "blocks_steals",
    "turnovers": "turnovers",
    "points+rebounds": "points_rebounds",
    "points_rebounds": "points_rebounds",
    "points+assists": "points_assists",
    "points_assists": "points_assists",
    "rebounds+assists": "rebounds_assists",
    "rebounds_assists": "rebounds_assists",
}
TEAM_ALIASES = {
    "GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA",
    "UTA": "UTAH", "WAS": "WSH",
}


def _american(value: Any) -> int | None:
    try:
        number = float(str(value).replace("+", ""))
    except (TypeError, ValueError):
        return None
    if number == 0:
        return None
    return int(number) if number.is_integer() else number


def _event_team_code(team: dict[str, Any]) -> str:
    names = team.get("names") or {}
    return TEAM_ALIASES.get(str(names.get("short") or "").upper(),
                            str(names.get("short") or "").upper())


def fetch_player_prop_lines(home: str, away: str, game_date: date, api_key: str,
                            bookmaker: str = "draftkings", timeout: int = 25
                            ) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, Any]]:
    """Return team-qualified two-sided main lines for all supported NBA player stat and combo markets."""
    key = (api_key or "").strip()
    book = (bookmaker or "draftkings").strip().casefold()
    if not key:
        return {}, {
            "status": "not_configured", "provider": "SportsGameOdds",
            "bookmaker": book, "note": "Add SPORTSGAMEODDS_API_KEY as a GitHub Actions secret."
        }

    start = datetime.combine(game_date, datetime.min.time(), tzinfo=timezone.utc)
    end = start + timedelta(days=2)
    params = {
        "apiKey": key,
        "leagueID": "NBA",
        "oddsAvailable": "true",
        "bookmakerID": book,
        "includeAltLines": "false",
        "startsAfter": start.isoformat().replace("+00:00", "Z"),
        "startsBefore": end.isoformat().replace("+00:00", "Z"),
        "limit": "50",
    }
    url = BASE_URL + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    # SportsGameOdds can transiently rate-limit requests. Retry only retryable
    # HTTP responses, honoring Retry-After and failing closed when the requested
    # wait exceeds our bounded workflow budget. Never turn an unavailable feed
    # into synthetic or stale market lines.
    payload = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            break
        except urllib.error.HTTPError as exc:
            retryable = exc.code == 429 or 500 <= exc.code < 600
            if not retryable or attempt == 2:
                raise RuntimeError(
                    f"SportsGameOdds player-prop request failed: HTTP {exc.code}"
                ) from exc
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            try:
                delay = float(retry_after) if retry_after else 1.0 * (2 ** attempt)
            except (TypeError, ValueError):
                delay = 1.0 * (2 ** attempt)
            if delay < 0 or delay > 5:
                raise RuntimeError(
                    f"SportsGameOdds rate-limited player props (HTTP {exc.code}); "
                    f"Retry-After={retry_after!r} exceeds the 5-second retry budget"
                ) from exc
            time.sleep(delay)
        except Exception as exc:
            raise RuntimeError(f"SportsGameOdds player-prop request failed: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("success") is False:
        raise RuntimeError("SportsGameOdds returned an unsuccessful or invalid response")

    home_code = TEAM_ALIASES.get(home.upper(), home.upper())
    away_code = TEAM_ALIASES.get(away.upper(), away.upper())
    events = payload.get("data") or []
    matched = []
    for event in events:
        teams = event.get("teams") or {}
        event_home = _event_team_code(teams.get("home") or {})
        event_away = _event_team_code(teams.get("away") or {})
        if event_home == home_code and event_away == away_code:
            matched.append(event)
    if len(matched) != 1:
        return {}, {
            "status": "event_not_uniquely_matched" if matched else "event_not_found",
            "provider": "SportsGameOdds", "bookmaker": book,
            "requested_home": home_code, "requested_away": away_code,
            "matched_events": len(matched), "retrieved_at": datetime.now(timezone.utc).isoformat(),
        }

    event = matched[0]
    players = event.get("players") or {}
    team_ids = {
        str((event.get("teams", {}).get("home") or {}).get("teamID") or ""): home_code,
        str((event.get("teams", {}).get("away") or {}).get("teamID") or ""): away_code,
    }
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}
    for odd in (event.get("odds") or {}).values():
        if not isinstance(odd, dict):
            continue
        stat = STAT_MAP.get(str(odd.get("statID") or "").casefold())
        if stat is None or odd.get("periodID") != "game" or odd.get("betTypeID") != "ou":
            continue
        player_id = str(odd.get("playerID") or odd.get("statEntityID") or "")
        if not player_id or player_id in {"all", "home", "away"}:
            continue
        player = players.get(player_id) or {}
        player_name = str(player.get("name") or "").strip()
        player_team = team_ids.get(str(player.get("teamID") or ""))
        if not player_name or player_team not in {home_code, away_code}:
            continue
        book_data = (odd.get("byBookmaker") or {}).get(book) or {}
        if book_data.get("available") is not True:
            continue
        line = book_data.get("overUnder")
        odds = _american(book_data.get("odds"))
        side = str(odd.get("sideID") or "").casefold()
        try:
            numeric_line = float(line)
        except (TypeError, ValueError):
            continue
        if odds is None or side not in {"over", "under"}:
            continue
        quote_time = book_data.get("lastUpdatedAt") or ""
        group_key = (player_name.casefold(), stat, str(numeric_line))
        row = grouped.setdefault(group_key, {
            "line": numeric_line, "over_odds": None, "under_odds": None,
            "book": "DraftKings" if book == "draftkings" else book,
            "source": "SportsGameOdds", "quoted_at": quote_time,
            "player": player_name, "team": player_team,
        })
        row[side + "_odds"] = odds
        if quote_time > str(row.get("quoted_at") or ""):
            row["quoted_at"] = quote_time

    lines: dict[str, dict[str, dict[str, Any]]] = {}
    complete = 0
    for (player_key, stat, _line), row in grouped.items():
        if row.get("over_odds") is None or row.get("under_odds") is None:
            continue
        market = {
            key: row[key] for key in (
                "line", "over_odds", "under_odds", "book", "source", "quoted_at"
            )
        }
        # Keep team identity in the primary key to prevent cross-team quote joins.
        lines.setdefault(f"{row['team']}:{player_key}", {})[stat] = market
        # Preserve legacy name lookup for existing integrations.
        lines.setdefault(player_key, {}).setdefault(stat, market)
        complete += 1

    return lines, {
        "status": "available" if complete else "no_two_sided_player_props",
        "provider": "SportsGameOdds", "bookmaker": book,
        "event_id": event.get("eventID"),
        "event_start": (event.get("status") or {}).get("startsAt"),
        "matched_home": home_code, "matched_away": away_code,
        "players_with_props": len(lines), "two_sided_markets": complete,
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
    }
