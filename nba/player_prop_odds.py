"""SportsGameOdds adapter for pregame NBA player prop lines.

The ESPN app's official sportsbook/odds provider is DraftKings. This adapter
retrieves DraftKings prices and can be configured for another supported book.
It never invents a line or price.
"""
from __future__ import annotations

import json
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


DUNKAPI_STAT_MAP = {
    "player_points": "points",
    "player_rebounds": "rebounds",
    "player_assists": "assists",
    "player_threes": "threes",
    "player_blocks": "blocks",
    "player_steals": "steals",
    "player_points_rebounds_assists": "pra",
    "player_points_rebounds": "points_rebounds",
    "player_points_assists": "points_assists",
    "player_rebounds_assists": "rebounds_assists",
}


def _player_key(value: Any) -> str:
    import re
    tokens = re.findall(r"[a-z0-9]+", str(value or "").casefold())
    while tokens and tokens[-1] in {"jr", "sr", "ii", "iii", "iv"}:
        tokens.pop()
    return " ".join(tokens)


def fetch_dunkapi_player_prop_lines(
    game_id: str, game_date: date, home: str, away: str, api_key: str,
    team_by_player: dict[str, str], bookmaker: str = "draftkings", timeout: int = 25,
) -> tuple[dict[str, dict[str, dict[str, Any]]], dict[str, Any]]:
    """Fallback player markets from DunkAPI, joined only to exact current-team rosters."""
    key = (api_key or "").strip()
    book = (bookmaker or "draftkings").strip().casefold()
    if not key:
        return {}, {"status": "not_configured", "provider": "DunkAPI", "bookmaker": book}
    request = urllib.request.Request(
        "https://mcp.dunkapi.com/v1/get_player_props",
        data=json.dumps({
            "game_id": str(game_id), "bookmaker": book, "league": "nba",
            "snapshot_type": "closing",
        }).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json", "x-api-key": key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(f"DunkAPI player-prop request failed: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("success") is False:
        raise RuntimeError("DunkAPI player-prop response was unsuccessful or invalid")
    data = payload.get("data", payload)
    props = data.get("props") if isinstance(data, dict) else None
    if not isinstance(props, list):
        raise RuntimeError("DunkAPI player-prop response has no props array")

    home_code = TEAM_ALIASES.get(home.upper(), home.upper())
    away_code = TEAM_ALIASES.get(away.upper(), away.upper())
    roster_map = {_player_key(name): TEAM_ALIASES.get(str(team).upper(), str(team).upper())
                  for name, team in (team_by_player or {}).items()}
    now = datetime.now(timezone.utc)
    selected: dict[tuple[str, str], dict[str, Any]] = {}
    skipped = {"wrong_game": 0, "wrong_date": 0, "unmatched_player": 0,
               "stale_or_invalid_timestamp": 0, "incomplete_market": 0}
    for row in props:
        if not isinstance(row, dict):
            continue
        if str(row.get("game_id") or "") != str(game_id):
            skipped["wrong_game"] += 1
            continue
        if str(row.get("game_date") or "")[:10] != game_date.isoformat():
            skipped["wrong_date"] += 1
            continue
        if str(row.get("bookmaker") or book).casefold() != book:
            continue
        stat = DUNKAPI_STAT_MAP.get(str(row.get("market") or "").casefold())
        if stat is None:
            continue
        player_name = str(row.get("player_name") or "").strip()
        team = roster_map.get(_player_key(player_name))
        if not player_name or team not in {home_code, away_code}:
            skipped["unmatched_player"] += 1
            continue
        try:
            line = float(row.get("line"))
            over_odds = _american(row.get("over_odds"))
            under_odds = _american(row.get("under_odds"))
            captured = datetime.fromisoformat(str(row.get("captured_at")).replace("Z", "+00:00"))
            starts = datetime.fromisoformat(str(row.get("scheduled_start")).replace("Z", "+00:00"))
            if captured.tzinfo is None or starts.tzinfo is None:
                raise ValueError("timezone missing")
            captured = captured.astimezone(timezone.utc)
            starts = starts.astimezone(timezone.utc)
        except (TypeError, ValueError):
            skipped["stale_or_invalid_timestamp"] += 1
            continue
        if line <= 0 or over_odds is None or under_odds is None or captured > starts or (now - captured) > timedelta(hours=36):
            skipped["incomplete_market"] += 1
            continue
        market = {
            "line": line, "over_odds": over_odds, "under_odds": under_odds,
            "book": "DraftKings" if book == "draftkings" else book,
            "source": "DunkAPI", "quoted_at": captured.isoformat(),
            "team": team,
        }
        key_tuple = (f"{team}:{player_name.casefold()}", stat)
        existing = selected.get(key_tuple)
        if existing is None or captured > existing["_captured"]:
            selected[key_tuple] = {**market, "_captured": captured}
    lines: dict[str, dict[str, dict[str, Any]]] = {}
    for (player_key, stat), row in selected.items():
        market = {key: value for key, value in row.items() if key != "_captured"}
        lines.setdefault(player_key, {})[stat] = market
    return lines, {
        "status": "available" if lines else "no_two_sided_player_props",
        "provider": "DunkAPI", "bookmaker": book, "game_id": str(game_id),
        "requested_home": home_code, "requested_away": away_code,
        "two_sided_markets": sum(len(markets) for markets in lines.values()),
        "players_with_props": len(lines), "skipped_rows": skipped,
        "retrieved_at": now.isoformat(),
    }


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
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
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
