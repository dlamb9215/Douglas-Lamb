"""NBA player prop projections with confirmed and provisional availability modes.

Official injury designations and ESPN game logs are combined with lineup/minutes inputs.
Provisional mode includes rostered players unless officially listed Out; uncertain
availability is labeled and never promoted to betting eligibility.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Any

from nba.injuries import fetch_official_injuries
from nba.player_prop_odds import fetch_player_prop_lines, fetch_dunkapi_player_prop_lines
import os
from betting_engine.integrations import evaluate_two_way_market

SITE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
WEB = "https://site.web.api.espn.com/apis/common/v3/sports/basketball/nba"
ALIASES = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
NBA_TEAM_IDS = {
    "ATL": "1610612737", "BOS": "1610612738", "BKN": "1610612751",
    "CHA": "1610612766", "CHI": "1610612741", "CLE": "1610612739",
    "DAL": "1610612742", "DEN": "1610612743", "DET": "1610612765",
    "GS": "1610612744", "HOU": "1610612745", "IND": "1610612754",
    "LAC": "1610612746", "LAL": "1610612747", "MEM": "1610612763",
    "MIA": "1610612748", "MIL": "1610612749", "MIN": "1610612750",
    "NO": "1610612740", "NY": "1610612752", "OKC": "1610612760",
    "ORL": "1610612753", "PHI": "1610612755", "PHX": "1610612756",
    "POR": "1610612757", "SAC": "1610612758", "SA": "1610612759",
    "TOR": "1610612761", "UTAH": "1610612762", "WSH": "1610612764",
}
EXCLUDED_STATUSES = {"out"}
# Explicit user-requested exclusion: never roster, project, or simulate this player.
EXCLUDED_PLAYER_NAMES = {"rj barrett"}
MIN_GAMES = 5
MIN_AVERAGE_MINUTES = 10.0


def _lineup_names(value: Any) -> list[str]:
    """Extract player names from DunkAPI lineup list/object/string variants."""
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            decoded = json.loads(raw)
        except json.JSONDecodeError:
            return [raw]
        return _lineup_names(decoded)
    if isinstance(value, dict):
        name = (value.get("displayName") or value.get("fullName")
                or value.get("name") or value.get("player_name"))
        return [str(name).strip()] if name else []
    if isinstance(value, list):
        names = []
        for item in value:
            names.extend(_lineup_names(item))
        return names
    return []


def parse_dunkapi_starting_lineups(payload: dict[str, Any], game_date: date,
                                   home: str, away: str) -> dict[str, Any]:
    """Parse one exact matchup's Expected/Confirmed DunkAPI starting fives."""
    aliases = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
    home_code = aliases.get(home.upper(), home.upper())
    away_code = aliases.get(away.upper(), away.upper())
    data = payload.get("data", payload) if isinstance(payload, dict) else {}
    games = data.get("games") if isinstance(data, dict) else None
    if not isinstance(games, list):
        raise ValueError("DunkAPI starting-lineup response has no games array")
    matched = [
        game for game in games
        if isinstance(game, dict)
        and str(game.get("date") or "")[:10] == game_date.isoformat()
        and aliases.get(str(game.get("home") or "").upper(), str(game.get("home") or "").upper()) == home_code
        and aliases.get(str(game.get("away") or "").upper(), str(game.get("away") or "").upper()) == away_code
    ]
    if len(matched) != 1:
        raise ValueError(
            f"DunkAPI lineup feed returned {len(matched)} exact {away_code}@{home_code} games for {game_date}"
        )
    game = matched[0]
    team_rows = game.get("teams")
    if not isinstance(team_rows, list):
        raise ValueError("DunkAPI matchup is missing team lineup rows")
    result = {}
    for team_row in team_rows:
        if not isinstance(team_row, dict):
            continue
        code = aliases.get(str(team_row.get("team") or "").upper(), str(team_row.get("team") or "").upper())
        if code not in {home_code, away_code}:
            continue
        status = str(team_row.get("lineup_status") or "").strip().title()
        if status not in {"Expected", "Confirmed"}:
            raise ValueError(f"DunkAPI {code} lineup status is missing or unsupported: {status!r}")
        starters = _lineup_names(team_row.get("starters"))
        inactive = _lineup_names(team_row.get("inactive"))
        starter_keys = [_player_name_key(name) for name in starters]
        if len(starters) != 5 or len(set(starter_keys)) != 5:
            raise ValueError(f"DunkAPI {code} lineup must contain exactly five unique starters")
        if len({_player_name_key(name) for name in inactive}) != len(inactive):
            raise ValueError(f"DunkAPI {code} inactive list contains duplicate names")
        result[code] = {
            "lineup_status": status,
            "starters": starters,
            "inactive": inactive,
            "expected_at": team_row.get("expected_at") or game.get("expected_at"),
            "confirmed_at": team_row.get("confirmed_at") or game.get("confirmed_at"),
        }
    if set(result) != {home_code, away_code}:
        raise ValueError("DunkAPI lineup response did not include both requested teams")
    return {
        "source": "DunkAPI NBA starting lineups",
        "game_id": game.get("game_id"),
        "game_date": game_date.isoformat(),
        "home": home_code,
        "away": away_code,
        "starts_at": game.get("starts_at"),
        "teams": result,
    }


def fetch_dunkapi_starting_lineups(game_date: date, home: str, away: str,
                                   api_key: str | None = None, timeout: int = 20) -> dict[str, Any]:
    """Fetch the live expected/confirmed lineup snapshot when a DunkAPI key exists."""
    key = (api_key or os.environ.get("DUNKAPI_API_KEY", "")).strip()
    if not key:
        raise RuntimeError("DUNKAPI_API_KEY is not configured")
    request = urllib.request.Request(
        "https://mcp.dunkapi.com/v1/get_starting_lineups",
        data=json.dumps({"date": game_date.isoformat()}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json", "x-api-key": key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(f"DunkAPI starting-lineup request failed: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("DunkAPI starting-lineup response was not a JSON object")
    return parse_dunkapi_starting_lineups(payload, game_date, home, away)


def _is_out_status(value: Any) -> bool:
    """Treat Out as a hard exclusion regardless of source capitalization."""
    return str(value or "").strip().casefold() == "out"


def _injury_reporting_by_team(status_map: dict, rosters: dict, team_codes: list[str]) -> tuple[dict, dict]:
    """Build auditable team injury status and listed-OUT output from verified status rows."""
    statuses = {team: [] for team in team_codes}
    excluded = {team: [] for team in team_codes}
    for (team, player_key), status in status_map.items():
        if team not in statuses:
            continue
        statuses[team].append({"player_key": player_key, "status": status})
        if _is_out_status(status):
            roster_player = next(
                (player for player in rosters.get(team, [])
                 if _player_name_key(player.get("name", "")) == player_key),
                None,
            )
            excluded[team].append({
                "player": roster_player.get("name") if roster_player else player_key,
                "status": status,
                "source": "NBA official injury report",
            })
    return statuses, excluded


def _player_name_key(value: str) -> str:
    """Normalize names for official-report/current-roster cross-checks."""
    tokens = re.findall(r"[a-z0-9]+", str(value).casefold())
    while tokens and tokens[-1] in {"jr", "sr", "ii", "iii", "iv"}:
        tokens.pop()
    return " ".join(tokens)
MIN_AVERAGE_MINUTES = 10.0

def confirmed_minutes(entry: dict[str, Any] | None) -> tuple[float | None, float | None, str | None]:
    """Validate explicit game-specific availability and minutes confirmation."""
    if not isinstance(entry, dict):
        return None, None, "not listed in confirmed lineup input"
    if entry.get("confirmed") is not True:
        return None, None, "lineup status not explicitly confirmed"
    status = str(entry.get("status", "")).strip().casefold()
    if status not in {"available", "probable"}:
        return None, None, f"lineup availability status is {status or 'missing'}"
    try:
        minutes = float(entry["minutes"])
        minutes_sd = float(entry["minutes_sd"])
    except (KeyError, TypeError, ValueError):
        return None, None, "confirmed minutes and minutes_sd are required"
    if not 8 <= minutes <= 48 or not 0 <= minutes_sd <= 8:
        return None, None, "minutes projection outside safe range"
    return minutes, minutes_sd, None

def validate_lineup_context(payload: dict[str, Any] | None, required_teams: list[str],
                            now: datetime | None = None) -> tuple[bool, str]:
    if not isinstance(payload, dict) or not isinstance(payload.get("teams"), dict):
        return False, "missing confirmed lineup teams object"
    if not str(payload.get("source", "")).strip():
        return False, "confirmed lineup source is missing"
    try:
        timestamp = datetime.fromisoformat(str(payload["confirmed_at"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return False, "confirmed_at must be an ISO-8601 timestamp"
    if timestamp.tzinfo is None:
        return False, "confirmed_at must include a timezone"
    current = now or datetime.now(timezone.utc)
    age = current - timestamp.astimezone(timezone.utc)
    if age < -timedelta(minutes=5) or age > timedelta(hours=12):
        return False, "confirmed lineup timestamp is future-dated or older than 12 hours"
    missing = [team for team in required_teams if not isinstance(payload["teams"].get(team), dict)]
    if missing:
        return False, "confirmed lineup missing team(s): " + ", ".join(missing)
    return True, "confirmed lineup input validated"


def validate_lineup_roster_membership(lineup: dict[str, Any], roster: list[dict[str, Any]]) -> tuple[bool, str]:
    """Require exactly five confirmed starters, all present on the requested team's roster."""
    roster_names = {
        " ".join(re.findall(r"[a-z0-9]+", str(player.get("name", "")).casefold()))
        for player in roster if player.get("name")
    }
    starters = [(str(name), entry) for name, entry in lineup.items()
                if isinstance(entry, dict) and entry.get("starter") is True]
    if len(starters) != 5:
        return False, f"expected exactly five named starters, found {len(starters)}"
    mismatches = []
    for name, entry in starters:
        key = " ".join(re.findall(r"[a-z0-9]+", name.casefold()))
        if key not in roster_names:
            mismatches.append(name)
    if mismatches:
        return False, "starter(s) absent from current team roster: " + ", ".join(mismatches)
    return True, "all five confirmed starters match the current team roster"


def validate_game_availability(payload: dict[str, Any] | None, required_teams: list[str],
                                now: datetime | None = None) -> tuple[bool, str]:
    """Require five explicitly confirmed available starters for each team."""
    valid, reason = validate_lineup_context(payload, required_teams, now)
    if not valid:
        return False, reason
    for team in required_teams:
        lineup = payload["teams"].get(team, {})
        starters = 0
        for entry in lineup.values():
            if not isinstance(entry, dict):
                continue
            if entry.get("confirmed") is not True:
                continue
            if str(entry.get("status", "")).strip().casefold() not in {"available", "probable"}:
                continue
            if entry.get("starter") is True:
                try:
                    minutes = float(entry.get("minutes"))
                    minutes_sd = float(entry.get("minutes_sd"))
                except (TypeError, ValueError):
                    continue
                if 8 <= minutes <= 48 and 0 <= minutes_sd <= 8:
                    starters += 1
        if starters < 5:
            return False, f"{team} has only {starters} explicitly confirmed available starters; five are required"
    return True, "both teams have five fresh confirmed available starters"


def _get_json(url: str, timeout: int = 20) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"ESPN player-data request failed: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("ESPN player-data response was not an object")
    return payload

def _walk_players(node: Any):
    if isinstance(node, dict):
        is_player = node.get("id") is not None and (
            bool(node.get("fullName")) or
            (bool(node.get("displayName")) and (node.get("position") is not None or node.get("jersey") is not None))
        )
        if is_player:
            yield node
        for value in node.values():
            yield from _walk_players(value)
    elif isinstance(node, list):
        for value in node:
            yield from _walk_players(value)

def _direct_roster_players(roster_nodes: list[Any]):
    """Yield only direct roster entries (or direct items in ESPN position groups).

    Do not recursively walk arbitrary nested metadata: an embedded athlete
    reference is not proof that the athlete belongs to this team's roster.
    """
    for node in roster_nodes:
        if not isinstance(node, dict):
            continue
        if node.get("id") is not None and (node.get("fullName") or node.get("displayName")):
            yield node
            continue
        items = node.get("items")
        if isinstance(items, list):
            for item in items:
                if isinstance(item, dict) and item.get("id") is not None and (item.get("fullName") or item.get("displayName")):
                    yield item


def _get_nba_stats_json(url: str, timeout: int = 25) -> dict[str, Any]:
    """Fetch an NBA Stats response with the headers required by stats.nba.com."""
    request = urllib.request.Request(url, headers={
        "Accept": "application/json, text/plain, */*",
        "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0 Safari/537.36",
        "Referer": "https://www.nba.com/",
        "Origin": "https://www.nba.com",
        "x-nba-stats-origin": "stats",
        "x-nba-stats-token": "true",
    })
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"NBA official roster request failed: {exc}") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("NBA official roster response was not an object")
    return payload


def _fetch_espn_roster(team: str, season: int) -> list[dict[str, Any]]:
    """Fallback roster feed; accept it only when ESPN identifies the exact team."""
    requested = ALIASES.get(team.upper(), team.upper())
    url = f"{SITE}/teams/{requested.lower()}/roster?season={int(season)}"
    payload = _get_json(url, timeout=30)
    team_meta = payload.get("team") or {}
    returned = ALIASES.get(str(team_meta.get("abbreviation") or "").upper(),
                           str(team_meta.get("abbreviation") or "").upper())
    if returned != requested:
        raise RuntimeError(
            f"ESPN roster team identity mismatch: requested {requested}, "
            f"received {returned or 'missing team abbreviation'}"
        )
    roster_nodes = payload.get("athletes") or payload.get("roster") or []
    players = []
    for node in _direct_roster_players(roster_nodes if isinstance(roster_nodes, list) else []):
        player_id = node.get("id")
        name = node.get("fullName") or node.get("displayName")
        if not player_id or not name:
            continue
        player_team = node.get("team") or {}
        if player_team:
            node_code = ALIASES.get(str(player_team.get("abbreviation") or "").upper(),
                                    str(player_team.get("abbreviation") or "").upper())
            if node_code and node_code != requested:
                continue
        players.append({
            "id": str(player_id), "name": str(name),
            "position": (node.get("position") or {}).get("abbreviation", "")
                if isinstance(node.get("position"), dict) else str(node.get("position") or ""),
            "active": True, "team_code": requested,
            "roster_source": "ESPN team roster (team identity verified)",
            "gamelog_provider": "ESPN",
        })
    unique = {player["id"]: player for player in players}
    players = list(unique.values())
    if not 8 <= len(players) <= 25:
        raise RuntimeError(
            f"ESPN roster size is implausible for {requested}: {len(players)} players"
        )
    return players


def fetch_roster(team: str, season: int = 2027) -> list[dict[str, Any]]:
    """Prefer NBA Stats roster; use ESPN only after verifying its team identity."""
    requested = team.upper()
    code = ALIASES.get(requested, requested)
    team_id = NBA_TEAM_IDS.get(code)
    if not team_id:
        raise RuntimeError(f"Unknown NBA team code for official roster lookup: {team}")
    season_label = f"{int(season) - 1}-{str(int(season))[-2:]}"
    params = urllib.parse.urlencode({
        "LeagueID": "00", "Season": season_label, "TeamID": team_id,
    })
    url = f"https://stats.nba.com/stats/commonteamroster?{params}"
    try:
        payload = _get_nba_stats_json(url, timeout=60)
    except RuntimeError as nba_error:
        try:
            return _fetch_espn_roster(requested, season)
        except Exception as espn_error:
            raise RuntimeError(
                f"NBA Stats roster failed ({nba_error}); verified ESPN roster fallback "
                f"also failed ({espn_error})"
            ) from espn_error
    result_sets = payload.get("resultSets")
    if not isinstance(result_sets, list):
        single = payload.get("resultSet")
        result_sets = [single] if isinstance(single, dict) else []
    roster_set = next(
        (item for item in result_sets
         if isinstance(item, dict) and item.get("name") == "CommonTeamRoster"),
        None,
    )
    if roster_set is None:
        raise RuntimeError(f"NBA official roster response omitted CommonTeamRoster for {requested}")
    headers = roster_set.get("headers")
    rows = roster_set.get("rowSet")
    if not isinstance(headers, list) or not isinstance(rows, list) or not rows:
        raise RuntimeError(f"NBA official roster is empty or malformed for {requested}")
    players = []
    for values in rows:
        if not isinstance(values, list) or len(values) != len(headers):
            continue
        record = dict(zip(headers, values))
        returned_team_id = str(record.get("TeamID") or "")
        if returned_team_id != team_id:
            raise RuntimeError(
                f"NBA official roster team mismatch: requested {requested} ({team_id}), "
                f"received {returned_team_id or 'missing team ID'}"
            )
        player_id = record.get("PLAYER_ID")
        name = record.get("PLAYER")
        if player_id is None or not name:
            continue
        players.append({
            "id": str(player_id), "name": str(name),
            "position": str(record.get("POSITION") or ""),
            "active": True, "team_code": requested,
            "official_team_id": team_id, "roster_source": "NBA Stats CommonTeamRoster",
        })
    if not players:
        raise RuntimeError(f"NBA official roster returned no verifiable players for {requested}")
    if not 8 <= len(players) <= 25:
        raise RuntimeError(
            f"NBA official roster size is implausible for {requested}: {len(players)} players"
        )
    return players

def fetch_projection_roster(team: str, season: int = 2027) -> list[dict[str, Any]]:
    """Require independent NBA Stats + ESPN agreement before projecting a player.

    ESPN athlete IDs remain paired with ESPN game logs, but a player is admitted
    only when the exact name is also present on the NBA Stats CommonTeamRoster
    for the requested team. If either source is unavailable or disagrees, fail
    closed rather than risk assigning a player to the wrong team.
    """
    requested = ALIASES.get(team.upper(), team.upper())
    official = fetch_roster(requested, season)
    if not official or any(
        p.get("roster_source") != "NBA Stats CommonTeamRoster"
        or p.get("official_team_id") != NBA_TEAM_IDS.get(requested)
        or ALIASES.get(str(p.get("team_code", "")).upper(), str(p.get("team_code", "")).upper()) != requested
        for p in official
    ):
        raise RuntimeError(
            f"Independent NBA Stats roster verification unavailable for {requested}; player projections withheld."
        )
    espn = _fetch_espn_roster(requested, season)
    official_names = {_player_name_key(p.get("name", "")) for p in official if p.get("name")}
    espn_names = [_player_name_key(p.get("name", "")) for p in espn if p.get("name")]
    if len(espn_names) != len(set(espn_names)):
        raise RuntimeError(f"ESPN roster contains duplicate player names for {requested}.")
    verified = [
        player for player in espn
        if _player_name_key(player.get("name", "")) in official_names
        and ALIASES.get(str(player.get("team_code", "")).upper(), str(player.get("team_code", "")).upper()) == requested
        and player.get("roster_source") == "ESPN team roster (team identity verified)"
        and player.get("gamelog_provider") == "ESPN"
    ]
    if len(verified) < 8:
        raise RuntimeError(
            f"Independent roster intersection too small for {requested}: "
            f"NBA Stats={len(official)}, ESPN={len(espn)}, matched={len(verified)}; projections withheld."
        )
    for player in verified:
        player["roster_source"] = "NBA Stats CommonTeamRoster + ESPN team-verified intersection"
        player["roster_verification"] = "independent NBA Stats/ESPN intersection"
        player["official_team_id"] = NBA_TEAM_IDS.get(requested)
    return verified

def fetch_research_projection_roster(team: str, season: int = 2027) -> list[dict[str, Any]]:
    """Return a team-identity-checked roster for research projections.

    Prefer the independent NBA Stats/ESPN intersection. If NBA Stats is
    unavailable, allow the direct ESPN team-roster endpoint only in the
    explicitly non-betting provisional model. The endpoint must identify the
    exact requested team, contain a plausible roster, and have unique IDs and
    names. Every player projection remains availability-unconfirmed until the
    injury/lineup checks pass.
    """
    requested = ALIASES.get(team.upper(), team.upper())
    try:
        return fetch_projection_roster(requested, season)
    except (RuntimeError, OSError, ValueError) as nba_error:
        try:
            roster = _fetch_espn_roster(requested, season)
        except (RuntimeError, OSError, ValueError) as espn_error:
            raise RuntimeError(
                f"NBA Stats/ESPN independent roster validation failed ({nba_error}); "
                f"team-verified ESPN research roster also failed ({espn_error})"
            ) from espn_error
        ids = [str(player.get("id", "")) for player in roster]
        names = [_player_name_key(player.get("name", "")) for player in roster]
        if (not 8 <= len(roster) <= 25 or len(ids) != len(set(ids))
                or len(names) != len(set(names))
                or any(ALIASES.get(str(player.get("team_code", "")).upper(),
                                   str(player.get("team_code", "")).upper()) != requested
                       for player in roster)):
            raise RuntimeError(
                f"ESPN research roster failed exact-team/uniqueness checks for {requested}"
            ) from nba_error
        for player in roster:
            player["roster_source"] = "ESPN exact-team roster (research-only fallback; NBA Stats unavailable)"
            player["roster_verification"] = "single-source research only"
        return roster


def _player_lines_for_team(lines: dict[str, Any], team_code: str, player_name: str) -> dict[str, Any] | None:
    """Prefer team-qualified live markets and reject quotes tagged to another team."""
    team_key = f"{team_code.upper()}:{player_name.casefold()}"
    qualified = lines.get(team_key)
    if isinstance(qualified, dict):
        return qualified
    legacy = lines.get(player_name.casefold())
    if not isinstance(legacy, dict):
        return None
    if any(isinstance(spec, dict) and spec.get("team") and
           str(spec.get("team")).upper() != team_code.upper()
           for spec in legacy.values()):
        return None
    return legacy

def _minutes(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if text in ("", "--", "DNP", "DND"):
        return None
    if ":" in text:
        try:
            minutes, seconds = text.split(":", 1)
            return float(minutes) + float(seconds) / 60
        except ValueError:
            return None
    try:
        return float(text)
    except ValueError:
        return None

def _stat_number(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip()
    if text in ("", "--", "DNP"):
        return None
    if "-" in text and text.count("-") == 1:
        text = text.split("-", 1)[0]
    try:
        return float(text)
    except ValueError:
        return None

_ESPN_EVENT_TEAM_CACHE: dict[str, dict[str, set[str]]] = {}


def _espn_event_teams_for_date(game_day: date) -> dict[str, set[str]]:
    """Return team abbreviations for ESPN event IDs from the public scoreboard."""
    cache_key = game_day.isoformat()
    if cache_key in _ESPN_EVENT_TEAM_CACHE:
        return {key: set(value) for key, value in _ESPN_EVENT_TEAM_CACHE[cache_key].items()}
    # ESPN player-game-log event timestamps are often stored in UTC, while
    # the public scoreboard is indexed by the arena's local calendar date.
    # For late games those dates differ by one day. Query both dates and merge    # event IDs so valid current-team games are not silently discarded.
    mapping: dict[str, set[str]] = {}
    for scoreboard_day in (game_day, game_day - timedelta(days=1)):
        params = urllib.parse.urlencode({"dates": scoreboard_day.strftime("%Y%m%d")})
        payload = _get_json(f"{SITE}/scoreboard?{params}", timeout=30)
        for event in payload.get("events", []):
            if not isinstance(event, dict) or not event.get("id"):
                continue
            teams: set[str] = set()
            for competition in event.get("competitions", []):
                for competitor in competition.get("competitors", []):
                    team = competitor.get("team") or {}
                    abbreviation = ALIASES.get(str(team.get("abbreviation") or "").upper(),
                                                str(team.get("abbreviation") or "").upper())
                    if abbreviation:
                        teams.add(abbreviation)
            if teams:
                mapping[str(event["id"])] = teams
    _ESPN_EVENT_TEAM_CACHE[cache_key] = mapping
    return {key: set(value) for key, value in mapping.items()}


def _espn_local_game_date(raw_date: str) -> date:
    """Convert ESPN timestamps to the NBA's local game date (America/New_York)."""
    parsed = datetime.fromisoformat(str(raw_date).replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.date()
    return parsed.astimezone(ZoneInfo("America/New_York")).date()


def parse_gamelog(payload: dict[str, Any], player: dict[str, Any], cutoff: date | None = None,
                  team_code: str | None = None,
                  event_team_map: dict[str, set[str]] | None = None) -> list[dict[str, Any]]:
    labels = [str(label).upper() for label in payload.get("labels", [])]
    index = {label: i for i, label in enumerate(labels)}
    # ESPN's game log uses labels such as MIN, REB, AST and PTS.
    required = {"MIN": "minutes", "REB": "rebounds", "AST": "assists", "PTS": "points"}
    optional = {"3PT": "threes", "3P": "threes", "STL": "steals", "BLK": "blocks",
                "FGA": "fga", "FTA": "fta", "TO": "turnovers", "TOV": "turnovers", "3PA": "three_pa"}
    if any(label not in index for label in required):
        raise ValueError(f"Player game log missing one of {', '.join(required)}")
    event_meta = payload.get("events", {})
    rows = []
    for season_type in payload.get("seasonTypes", []):
        name = str(season_type.get("displayName", "")).casefold()
        if name and "regular" not in name:
            continue
        for category in season_type.get("categories", []):
            for item in category.get("events", []):
                event_id = str(item.get("eventId", ""))
                event = event_meta.get(event_id, {})
                raw_date = event.get("gameDate") or event.get("date")
                try:
                    game_day = _espn_local_game_date(raw_date)
                except (AttributeError, ValueError):
                    continue
                if cutoff and game_day >= cutoff:
                    continue
                if team_code:
                    event_teams = (event_team_map or {}).get(event_id, set())
                    requested = ALIASES.get(team_code.upper(), team_code.upper())
                    opponent = ALIASES.get(
                        str((event.get("opponent") or {}).get("abbreviation") or "").upper(),
                        str((event.get("opponent") or {}).get("abbreviation") or "").upper(),
                    )
                    # A player-specific ESPN log records the opponent. The
                    # scoreboard confirms both participants; requiring the
                    # requested team to be the OTHER participant proves which
                    # side the player represented and excludes traded-player
                    # games against the requested team.
                    if requested not in event_teams or not opponent or opponent == requested:
                        continue
                    if opponent not in event_teams or len(event_teams) != 2:
                        continue
                stats = item.get("stats") or []
                values = {key: _stat_number(stats[i] if i < len(stats) else None)
                          for label, key in required.items() for i in [index[label]]}
                for label, key in optional.items():
                    if label in index:
                        values[key] = _stat_number(stats[index[label]] if index[label] < len(stats) else None)
                mins = _minutes(values["minutes"])
                if mins is None or mins <= 0:
                    continue
                if any(values[k] is None for k in ("points", "rebounds", "assists")):
                    continue
                start_label = next((label for label in ("START_POSITION", "STARTER", "START") if label in index), None)
                start_value = str(stats[index[start_label]]).strip().upper() if start_label and index[start_label] < len(stats) else ""
                row = {
                    "date": game_day.isoformat(), "minutes": mins,
                    "points": values["points"], "rebounds": values["rebounds"],
                    "assists": values["assists"], "opponent": (event.get("opponent") or {}).get("abbreviation"),
                    "team": requested if team_code else None,
                    "game_id": event_id,
                    "started": start_value not in ("", "0", "FALSE", "N", "NO", "--", "NONE"),
                    "start_status_available": start_label is not None,
                }
                row.update({key: values[key] for key in ("threes", "steals", "blocks", "fga", "fta", "turnovers", "three_pa") if key in values})
                rows.append(row)
    # Avoid duplicate event rows if ESPN exposes multiple category blocks.
    deduped = {row.get("game_id") or row["date"] + str(row["opponent"]): row for row in rows}
    return sorted(deduped.values(), key=lambda row: row["date"])

def parse_nba_stats_gamelog(payload: dict[str, Any], cutoff: date | None = None,
                             team_code: str | None = None) -> list[dict[str, Any]]:
    """Parse the NBA Stats PlayerGameLog response using NBA player IDs."""
    result_sets = payload.get("resultSets")
    if not isinstance(result_sets, list):
        single = payload.get("resultSet")
        result_sets = [single] if isinstance(single, dict) else []
    game_set = next(
        (item for item in result_sets
         if isinstance(item, dict) and item.get("name") == "PlayerGameLog"),
        None,
    )
    if game_set is None:
        raise ValueError("NBA Stats response omitted PlayerGameLog")
    headers, rows = game_set.get("headers"), game_set.get("rowSet")
    if not isinstance(headers, list) or not isinstance(rows, list):
        raise ValueError("NBA Stats PlayerGameLog response is malformed")
    required = {"GAME_DATE", "MIN", "PTS", "REB", "AST"}
    optional = {"FG3M": "threes", "STL": "steals", "BLK": "blocks",
                "FGA": "fga", "FTA": "fta", "TOV": "turnovers", "FG3A": "three_pa"}
    if not required.issubset(set(headers)):
        raise ValueError("NBA Stats PlayerGameLog missing required columns")
    requested_team = ALIASES.get(str(team_code or "").upper(), str(team_code or "").upper())
    if requested_team and "TEAM_ABBREVIATION" not in headers:
        raise ValueError("NBA Stats PlayerGameLog missing TEAM_ABBREVIATION; current-team validation unavailable")
    parsed = []
    for values in rows:
        if not isinstance(values, list) or len(values) != len(headers):
            continue
        row = dict(zip(headers, values))
        if requested_team:
            row_team = ALIASES.get(str(row.get("TEAM_ABBREVIATION") or "").upper(),
                                   str(row.get("TEAM_ABBREVIATION") or "").upper())
            if row_team != requested_team:
                continue
        raw_date = str(row.get("GAME_DATE") or "").strip()
        game_day = None
        for fmt in ("%b %d, %Y", "%B %d, %Y", "%m/%d/%Y", "%Y-%m-%d"):
            try:
                game_day = datetime.strptime(raw_date, fmt).date()
                break
            except ValueError:
                continue
        if game_day is None or (cutoff and game_day >= cutoff):
            continue
        minutes = _minutes(row.get("MIN"))
        points, rebounds, assists = (
            _stat_number(row.get("PTS")),
            _stat_number(row.get("REB")),
            _stat_number(row.get("AST")),
        )
        if minutes is None or minutes <= 0 or any(v is None for v in (points, rebounds, assists)):
            continue
        # Normalize column names before reading the optional starter field.
        # NBA Stats has returned both START_POSITION and differently-cased
        # variants across endpoints/fixtures; blank positions mean bench.
        normalized_row = {str(key).strip().upper(): value for key, value in row.items()}
        start_position = str(normalized_row.get("START_POSITION") or "").strip().upper()
        started = start_position not in {"", "0", "FALSE", "N", "NO", "--", "NONE", "NULL"}
        parsed_row = {
            "date": game_day.isoformat(), "minutes": minutes,
            "points": points, "rebounds": rebounds, "assists": assists,
            "opponent": str(row.get("MATCHUP") or ""),
            "game_id": str(row.get("Game_ID") or row.get("GAME_ID") or ""),
            "started": started,
            "start_status_available": "START_POSITION" in normalized_row,
        }
        parsed_row.update({
            key: _stat_number(row.get(column))
            for column, key in optional.items()
            if column in headers and _stat_number(row.get(column)) is not None
        })
        parsed.append(parsed_row)
    unique = {}
    for row in parsed:
        key = row["game_id"] or row["date"] + row["opponent"]
        unique[key] = row
    return sorted(unique.values(), key=lambda row: row["date"])


def fetch_player_gamelog(player_id: str, season: int, cutoff: date | None = None,
                        provider: str = "NBA Stats", team_code: str | None = None) -> list[dict[str, Any]]:
    """Fetch game logs and verify every included row belongs to the player's current team."""
    if provider == "ESPN":
        if not team_code:
            raise RuntimeError("ESPN game logs require a verified current team code")
        url = f"{WEB}/athletes/{urllib.parse.quote(str(player_id))}/gamelog?season={int(season)}"
        payload = _get_json(url, timeout=30)
        dates = set()
        for event in (payload.get("events") or {}).values():
            raw_date = event.get("gameDate") or event.get("date")
            try:
                dates.add(_espn_local_game_date(raw_date))
            except (AttributeError, ValueError):
                continue
        event_team_map: dict[str, set[str]] = {}
        for game_day in sorted(dates):
            event_team_map.update(_espn_event_teams_for_date(game_day))
        rows = parse_gamelog(payload, {"id": str(player_id)}, cutoff, team_code, event_team_map)
        if not rows:
            raise RuntimeError(
                f"ESPN game log had no rows verifiably associated with current team {team_code}; "
                "projection withheld rather than mixing prior-team statistics."
            )
        return rows
    season_label = f"{int(season) - 1}-{str(int(season))[-2:]}"
    params = urllib.parse.urlencode({
        "LeagueID": "00", "PlayerID": str(player_id),
        "Season": season_label, "SeasonType": "Regular Season",    })
    url = f"https://stats.nba.com/stats/playergamelog?{params}"
    payload = _get_nba_stats_json(url)
    return parse_nba_stats_gamelog(payload, cutoff, team_code)

def matchup_rate_multipliers(team_code: str, opponent_code: str,
                              team_stats_path: str = "nba/team_stats.json") -> dict[str, float]:
    """Build conservative pace/defense multipliers from the refreshed team data.

    Only measured fields are used. Missing or stale fields fall back to neutral
    factors; every factor is deliberately bounded to avoid overreacting to a
    small team sample or imperfect public-data feed.
    """
    aliases = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
    team = aliases.get(team_code.upper(), team_code.upper())
    opponent = aliases.get(opponent_code.upper(), opponent_code.upper())
    payload = json.loads(Path(team_stats_path).read_text(encoding="utf-8"))
    teams = payload.get("teams") if isinstance(payload, dict) else None
    if not isinstance(teams, dict) or team not in teams or opponent not in teams:
        raise ValueError(f"Team stats are missing {team} or {opponent}")
    def numeric(row, key):
        value = row.get(key) if isinstance(row, dict) else None
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None
    def average(key):
        values = [numeric(row, key) for row in teams.values()]
        values = [value for value in values if value is not None and value > 0]
        return sum(values) / len(values) if values else None
    own = teams[team]
    opp = teams[opponent]
    league_pace = average("pace")
    league_def = average("def_rating")
    league_opp_efg = average("opp_efg_pct")
    league_tov = average("tov_pct")
    own_pace, opp_pace = numeric(own, "pace"), numeric(opp, "pace")
    opp_def = numeric(opp, "def_rating")
    opp_efg = numeric(opp, "opp_efg_pct")
    opp_tov = numeric(opp, "tov_pct")
    pace = ((own_pace + opp_pace) / 2 / league_pace
            if own_pace and opp_pace and league_pace else 1.0)
    defense = (1.0 + ((opp_def / league_def) - 1.0) * 0.30
               if opp_def and league_def else 1.0)
    efg = (opp_efg / league_opp_efg
           if opp_efg and league_opp_efg else 1.0)
    turnover = (opp_tov / league_tov
                if opp_tov and league_tov else 1.0)
    pace = min(1.05, max(0.95, pace))
    defense = min(1.06, max(0.94, defense))
    efg = min(1.04, max(0.96, efg))
    turnover = min(1.10, max(0.90, turnover))
    scoring = min(1.10, max(0.90, pace * (0.55 * defense + 0.45 * efg)))
    return {
        "points": scoring,
        "rebounds": pace,
        "assists": min(1.08, max(0.92, pace * (0.65 + 0.35 * defense))),
        "threes": min(1.10, max(0.90, scoring)),
        "steals": turnover,
        "blocks": 1.0,
        "turnovers": 1.0,
    }


def project_player(player: dict[str, Any], games: list[dict[str, Any]], injury_status: str | None = None,
                   trials: int = 50000, seed: int = 42, lines: dict[str, float] | None = None,
                   confirmed_minutes: float | None = None,
                   confirmed_minutes_sd: float | None = None,
                   projected_rotation_minutes: float | None = None,
                   projected_rotation_minutes_sd: float | None = None,
                   stat_rate_multipliers: dict[str, float] | None = None,
                   team_minutes_scale: float = 1.0,
                   matchup_multipliers: dict[str, float] | None = None) -> dict[str, Any] | None:
    import numpy as np
    if _is_out_status(injury_status):
        return None
    if len(games) < MIN_GAMES:
        return None
    minutes = np.asarray([g["minutes"] for g in games], dtype=float)
    if float(np.mean(minutes)) < MIN_AVERAGE_MINUTES:
        return None
    recent = games[-10:]
    last5 = games[-5:]
    season_minutes = float(np.mean(minutes))
    recent_minutes = float(np.mean([g["minutes"] for g in last5]))
    recent5_minutes_sd = float(np.std([g["minutes"] for g in last5]))
    recent10_minutes = float(np.mean([g["minutes"] for g in recent]))
    usage_rows = [g for g in games if all(isinstance(g.get(key),(int,float)) for key in ("fga","fta","turnovers"))]
    def usage_proxy_per36(rows):
        total_minutes=sum(float(row["minutes"]) for row in rows)
        if not rows or total_minutes <= 0:
            return None
        used=sum(float(row["fga"])+.44*float(row["fta"])+float(row["turnovers"]) for row in rows)
        return used/total_minutes*36
    usage_proxy = usage_proxy_per36(usage_rows)
    recent5_usage_rows = [row for row in last5 if all(isinstance(row.get(key),(int,float)) for key in ("fga","fta","turnovers"))]
    recent5_usage_proxy = usage_proxy_per36(recent5_usage_rows)
    usage_change_pct = ((recent5_usage_proxy/usage_proxy)-1)*100 if usage_proxy and recent5_usage_proxy is not None else None
    role_usage_multiplier = 1.0
    if usage_proxy and recent5_usage_proxy is not None and usage_proxy > 0:
        usage_ratio = recent5_usage_proxy / usage_proxy
        role_usage_multiplier = min(1.10, max(0.90, 1.0 + 0.25 * (usage_ratio - 1.0)))
    matchup_multipliers = dict(matchup_multipliers or {})
    allowed_rate_stats = {"points", "rebounds", "assists", "threes", "steals", "blocks", "turnovers"}
    if set(matchup_multipliers) - allowed_rate_stats:
        raise ValueError("Unknown stat in matchup multipliers")
    for stat_name, multiplier in matchup_multipliers.items():
        if (not isinstance(multiplier, (int, float)) or isinstance(multiplier, bool)
                or not 0.85 <= float(multiplier) <= 1.15):
            raise ValueError("Matchup multipliers must be finite and between 0.85 and 1.15")
        matchup_multipliers[stat_name] = float(multiplier)
    projected_minutes = 0.65 * season_minutes + 0.35 * recent_minutes
    if (not isinstance(team_minutes_scale, (int, float)) or isinstance(team_minutes_scale, bool)
            or not 0.5 <= float(team_minutes_scale) <= 1.5):
        raise ValueError("Team minutes scale must be between 0.5 and 1.5")
    team_minutes_scale = float(team_minutes_scale)
    if confirmed_minutes is not None:
        if confirmed_minutes_sd is None or not 8 <= confirmed_minutes <= 48 or not 0 <= confirmed_minutes_sd <= 8:
            raise ValueError("Confirmed minutes require minutes_sd and must be within safe limits")
        projected_minutes = float(confirmed_minutes)
    elif projected_rotation_minutes is not None:
        if projected_rotation_minutes_sd is None or not 8 <= projected_rotation_minutes <= 48 or not 0 <= projected_rotation_minutes_sd <= 8:
            raise ValueError("Projected minutes require minutes_sd and must be within safe limits")
        projected_minutes = float(projected_rotation_minutes)
    rate_multipliers = dict(stat_rate_multipliers or {})
    unknown_rate_stats = set(rate_multipliers) - allowed_rate_stats
    if unknown_rate_stats:
        raise ValueError(f"Unsupported stat rate multiplier(s): {sorted(unknown_rate_stats)}")
    for stat_name, multiplier in rate_multipliers.items():
        if (not isinstance(multiplier, (int, float)) or isinstance(multiplier, bool)
                or not np.isfinite(multiplier) or not 0.5 <= float(multiplier) <= 1.5):
            raise ValueError("Stat rate multipliers must be finite numbers between 0.5 and 1.5")
        rate_multipliers[stat_name] = float(multiplier)
    rng = np.random.default_rng(seed)
    projections = {}
    draws = {}
    # Reuse the same sampled game and minutes for every stat in a trial. This
    # preserves empirical cross-stat and minutes covariance in PRA outcomes.
    shared_idx = rng.integers(0, len(recent), size=trials)
    sampled_minutes = np.asarray([recent[i]["minutes"] for i in shared_idx], dtype=float)
    minute_sample_for_draw = sampled_minutes.copy()
    # Automatic historical rotations are normalized as a team so the projected
    # player pool cannot allocate 300+ regulation minutes to a 240-minute game.
    # Keep raw historical minutes for per-minute rate calculations; only the
    # sampled game-minute draw is scaled. Explicit lineup minutes are supplied
    # as game-specific team inputs and are not rescaled here.
    if confirmed_minutes is None and projected_rotation_minutes is None:
        projected_minutes *= team_minutes_scale
        minute_sample_for_draw *= team_minutes_scale
    if confirmed_minutes is not None:
        minute_draw = np.clip(rng.normal(confirmed_minutes, confirmed_minutes_sd, trials), 0, 48)
    elif projected_rotation_minutes_sd is not None:
        minute_draw = np.clip(rng.normal(projected_minutes, projected_rotation_minutes_sd, trials), 0, 48)
    else:
        minute_draw = 0.5 * minute_sample_for_draw + 0.5 * projected_minutes
    for stat in ("points", "rebounds", "assists", "threes", "steals", "blocks", "turnovers"):
        if not all(isinstance(g.get(stat), (int, float)) for g in games):
            continue
        season_total = sum(float(g[stat]) for g in games)
        season_rate = season_total / max(1e-9, sum(float(g["minutes"]) for g in games))
        recent_total = sum(float(g[stat]) for g in last5)
        recent_mins = sum(float(g["minutes"]) for g in last5)
        recent_rate = recent_total / max(1e-9, recent_mins)
        shrunk_rate = (season_rate * 8 + recent_rate * len(last5)) / (8 + len(last5))
        sampled_values = np.asarray([recent[i][stat] for i in shared_idx], dtype=float)
        sampled_rate = sampled_values / np.maximum(sampled_minutes, 1e-9)
        rate_draw = 0.5 * sampled_rate + 0.5 * shrunk_rate
        # Explicit role/usage scenario inputs are applied per stat. The model
        # never infers a teammate's vacated usage from an injury designation.
        rate_draw = rate_draw * rate_multipliers.get(stat, 1.0)
        rate_draw = rate_draw * matchup_multipliers.get(stat, 1.0)
        if stat in {"points", "assists", "threes", "turnovers"}:
            rate_draw = rate_draw * role_usage_multiplier
        distribution = np.maximum(0, rate_draw * minute_draw)
        draws[stat] = distribution
        line_spec = (lines or {}).get(stat)
        line, market = _market_line(line_spec)
        mean_value = float(np.mean(distribution))
        probability_line = line if line is not None else round(mean_value * 2) / 2
        projections[stat] = {
            "mean": mean_value,
            "median": float(np.percentile(distribution, 50)),
            "p75": float(np.percentile(distribution, 75)),
            "line": line,
            "probability_line": probability_line,
            "probability_line_type": "sportsbook" if line is not None else "model_reference",
            "over_probability": float(np.mean(distribution > probability_line) * 100),
            "under_probability": float(np.mean(distribution < probability_line) * 100),
            "push_probability": float(np.mean(distribution == probability_line) * 100),
            "market": market,
        }
    if "blocks" in draws and "steals" in draws:
        bs_distribution = draws["blocks"] + draws["steals"]
        bs_line, bs_market = _market_line((lines or {}).get("blocks_steals"))
        bs_mean = float(np.mean(bs_distribution))
        bs_probability_line = bs_line if bs_line is not None else round(bs_mean * 2) / 2
        projections["blocks_steals"] = {
            "mean": bs_mean,
            "median": float(np.percentile(bs_distribution, 50)),
            "p75": float(np.percentile(bs_distribution, 75)),
            "line": bs_line,
            "probability_line": bs_probability_line,
            "probability_line_type": "sportsbook" if bs_line is not None else "model_reference",
            "over_probability": float(np.mean(bs_distribution > bs_probability_line) * 100),
            "under_probability": float(np.mean(bs_distribution < bs_probability_line) * 100),
            "push_probability": float(np.mean(bs_distribution == bs_probability_line) * 100),
            "market": bs_market,
        }
    # Additional combo markets use the same correlated per-trial stat draws.
    for combo_stat, components in {
        "points_rebounds": ("points", "rebounds"),
        "points_assists": ("points", "assists"),
        "rebounds_assists": ("rebounds", "assists"),
    }.items():
        if all(component in draws for component in components):
            combo_distribution = sum((draws[component] for component in components))
            combo_line, combo_market = _market_line((lines or {}).get(combo_stat))
            combo_mean = float(np.mean(combo_distribution))
            combo_probability_line = combo_line if combo_line is not None else round(combo_mean * 2) / 2
            projections[combo_stat] = {
                "mean": combo_mean, "median": float(np.percentile(combo_distribution, 50)),
                "p75": float(np.percentile(combo_distribution, 75)), "line": combo_line,
                "probability_line": combo_probability_line,
                "probability_line_type": "sportsbook" if combo_line is not None else "model_reference",
                "over_probability": float(np.mean(combo_distribution > combo_probability_line) * 100),
                "under_probability": float(np.mean(combo_distribution < combo_probability_line) * 100),
                "push_probability": float(np.mean(combo_distribution == combo_probability_line) * 100),
                "market": combo_market,
            }

    # Double-/triple-double probabilities use correlated per-trial box-score draws.
    dd_categories = [draws[key] for key in ("points", "rebounds", "assists", "steals", "blocks") if key in draws]
    if len(dd_categories) >= 2:
        double_counts = sum((values >= 10 for values in dd_categories))
        for stat_name, threshold in (("double_double", 2), ("triple_double", 3)):
            probability = float(np.mean(double_counts >= threshold) * 100)
            projections[stat_name] = {
                "mean": probability, "median": probability, "p75": probability,
                "line": None, "probability_line": 0.5,
                "probability_line_type": "model_event_probability",
                "over_probability": probability, "under_probability": 100.0 - probability,
                "push_probability": 0.0, "market": {},
                "note": "Probability of recording the event; no sportsbook line was supplied.",
            }

    pra_distribution = draws["points"] + draws["rebounds"] + draws["assists"]
    pra_line, pra_market = _market_line((lines or {}).get("pra"))
    pra_mean = float(np.mean(pra_distribution))
    pra_probability_line = pra_line if pra_line is not None else round(pra_mean * 2) / 2
    projections["pra"] = {
        "mean": pra_mean,
        "median": float(np.percentile(pra_distribution, 50)),
        "p75": float(np.percentile(pra_distribution, 75)),
        "line": pra_line,
        "probability_line": pra_probability_line,
        "probability_line_type": "sportsbook" if pra_line is not None else "model_reference",
        "over_probability": float(np.mean(pra_distribution > pra_probability_line) * 100),
        "under_probability": float(np.mean(pra_distribution < pra_probability_line) * 100),
        "push_probability": float(np.mean(pra_distribution == pra_probability_line) * 100),
        "market": pra_market,
    }
    return {
        "player_id": player["id"], "player": player["name"], "position": player.get("position"),
        "games_used": len(games), "recent_games_used": len(recent),
        "season_minutes_avg": season_minutes, "recent5_minutes_avg": recent_minutes,
        "recent5_minutes_sd": recent5_minutes_sd, "recent10_minutes_avg": recent10_minutes,
        "projected_minutes": projected_minutes,
        "team_minutes_scale": team_minutes_scale,
        "usage_proxy_per36": usage_proxy,
        "recent5_usage_proxy_per36": recent5_usage_proxy,
        "usage_proxy_change_pct": usage_change_pct,
        "stat_rate_multipliers": rate_multipliers,
        "matchup_rate_multipliers": matchup_multipliers,
        "role_usage_multiplier": role_usage_multiplier,
        "usage_proxy_note": "FGA + 0.44*FTA + turnovers per 36 minutes; descriptive role-volume proxy, not official NBA usage percentage. Unavailable when source logs omit these fields.",
        "minutes_source": ("confirmed game-specific input" if confirmed_minutes is not None
                           else "projected rotation input" if projected_rotation_minutes_sd is not None
                           else "historical baseline scaled to 240 team minutes"
                           if team_minutes_scale != 1.0 else "unconfirmed historical baseline"),
        "confirmed_minutes_sd": confirmed_minutes_sd,
        "availability_confirmed": confirmed_minutes is not None,
        "injury_status": injury_status or "Unknown — no verified injury designation data",
        "projections": projections,
        "warnings": ["Projected minutes are a recent/season statistical blend, not a confirmed rotation or starting-lineup projection."],
    }


def rotation_allocation_status(minutes: float, target: float = 240.0) -> str:
    """Classify regulation-minute allocation with a half-minute tolerance."""
    value = float(minutes)
    if value > target + 0.5:
        return "failed_overallocated"
    if value < target - 0.5:
        return "underfilled"
    return "passed"


def availability_label(status: str | None, source: str, official_verified: bool) -> str:
    """Describe injury status without promoting a third-party feed to official."""
    if status in {"Available", "Probable"}:
        if official_verified:
            return f"listed {status.lower()} in verified NBA official injury report"
        if source == "NBA official injury report":
            return f"listed {status.lower()} in NBA official report; roster/team validation incomplete"
        return f"listed {status.lower()} by third-party {source}; official availability unconfirmed"
    if status:
        return f"listed {status} by {source}; verify latest official report"
    return "not confirmed; check official report and lineup"


def _market_line(spec):
    if isinstance(spec, dict):
        try:
            line = float(spec["line"])
        except (KeyError, TypeError, ValueError):
            return None, {}
        return line, {key: spec.get(key) for key in ("over_odds", "under_odds", "book", "source", "quoted_at", "checked_at_utc")}
    try:
        return (float(spec), {}) if spec is not None else (None, {})
    except (TypeError, ValueError):
        return None, {}


def _implied_probability(american):
    try:
        odds = float(american)
    except (TypeError, ValueError):
        return None
    if odds == 0:
        return None
    return (-odds / (-odds + 100)) if odds < 0 else (100 / (odds + 100))


def _prop_edge(model_probability, chosen_odds, over_odds, under_odds):
    over_imp, under_imp = _implied_probability(over_odds), _implied_probability(under_odds)
    if over_imp is None or under_imp is None or chosen_odds is None:
        return {"no_vig_probability": None, "edge_percentage_points": None, "ev_per_100": None}
    over_nv = over_imp / (over_imp + under_imp)
    under_nv = under_imp / (over_imp + under_imp)
    no_vig = over_nv if str(chosen_odds) == str(over_odds) else under_nv
    odds = float(chosen_odds)
    profit = 100 * (odds / 100 if odds > 0 else 100 / abs(odds))
    p = model_probability / 100
    return {"no_vig_probability": no_vig * 100,
            "edge_percentage_points": model_probability - no_vig * 100,
            "ev_per_100": p * profit - (1 - p) * 100}


def select_best_two_props(teams, limit_per_team=2):
    selected = {}
    for team, players in teams.items():
        candidates = []
        for player in players:
            # Historical/provisional projections may be retained in the artifact
            # for research, but they must never be promoted into the "best props"
            # shortlist until player availability and game-specific minutes are
            # explicitly confirmed. The shared betting engine independently
            # applies its calibration and market gates after this filter.
            if player.get("availability_confirmed") is not True:
                continue
            for stat, projection in player.get("projections", {}).items():
                line = projection.get("line")
                over_p, under_p = projection.get("over_probability"), projection.get("under_probability")
                if line is None or over_p is None or under_p is None:
                    continue
                market = projection.get("market") or {}
                for side, probability, odds_key in (("OVER", over_p, "over_odds"), ("UNDER", under_p, "under_odds")):
                    if not 85.0 <= float(probability) <= 95.0:
                        continue
                    odds = market.get(odds_key)
                    edge = _prop_edge(probability, odds, market.get("over_odds"), market.get("under_odds"))
                    shared = evaluate_two_way_market(
                        sport="NBA", event="NBA matchup", market=f"player_prop:{stat}",
                        line=float(line),
                        selection_a=f"{player['player']} {stat.upper()} OVER",
                        probability_a=float(over_p) / 100,
                        odds_a=market.get("over_odds"),
                        selection_b=f"{player['player']} {stat.upper()} UNDER",
                        probability_b=float(under_p) / 100,
                        odds_b=market.get("under_odds"),
                        push_probability=float(projection.get("push_probability") or 0) / 100,
                        sportsbook=market.get("source") or market.get("book") or "",
                        quoted_at=market.get("quoted_at") or market.get("checked_at_utc") or "",
                        data_ready=int(player.get("games_used") or 0) >= MIN_GAMES,
                        availability_confirmed=player.get("availability_confirmed") is True,                        calibration_ready=False,
                        notes="Player passed explicit confirmed-lineup/minutes and official injury-report gates; NBA player-prop dispersion and edge calibration remain experimental.",
                    )
                    side_result = next((row for row in shared.get("selections", [])
                                        if row.get("selection", "").endswith(side)), {})
                    candidates.append({
                        "team": team, "player": player["player"], "stat": stat.upper(),
                        "side": side, "line": line, "model_probability": probability,
                        "odds": odds, "book": market.get("book"), **edge,
                        "shared_betting_decision": side_result,
                        "ranking_basis": "no-vig edge" if edge["edge_percentage_points"] is not None else "model probability only; no verified two-way market"
                    })
        candidates.sort(key=lambda row: (
            row["edge_percentage_points"] if row["edge_percentage_points"] is not None else -999,
            row["model_probability"]), reverse=True)
        selected[team] = candidates[:max(0, int(limit_per_team))]
    return selected



def select_protected_prop_watchlist(teams, limit_per_team=3):
    """Return a conservative, research-only list emphasizing stable recent roles.

    "Protected" is a shortlist label, not a guarantee. Require a real two-sided
    sportsbook line, starter/rotation stability, low recent minutes dispersion,
    and a moderate model probability. Never mark these eligible to bet.
    """
    watchlists = {}
    for team, players in teams.items():
        candidates = []
        for player in players:
            starts = player.get("recent_starts")
            start_sample = player.get("recent_start_sample") or 0
            recent_minutes = player.get("recent5_minutes_avg")
            minutes_sd = player.get("recent5_minutes_sd")
            stable_starter = starts is not None and start_sample >= 8 and starts >= 6
            stable_rotation = (
                isinstance(recent_minutes, (int, float)) and recent_minutes >= 28
                and isinstance(minutes_sd, (int, float)) and minutes_sd <= 5.0
            )
            if not (stable_starter or stable_rotation):
                continue
            for stat, projection in player.get("projections", {}).items():
                line = projection.get("line")
                market = projection.get("market") or {}
                try:
                    line = float(line)
                    over_p = float(projection.get("over_probability"))
                    under_p = float(projection.get("under_probability"))
                except (TypeError, ValueError):
                    continue
                if line <= 0 or not (0 < over_p < 100 and 0 < under_p < 100):
                    continue
                for side, probability, odds_key in (("OVER", over_p, "over_odds"), ("UNDER", under_p, "under_odds")):
                    # Conservative threshold avoids extreme/un-calibrated model claims.
                    if not 62.0 <= probability <= 85.0:
                        continue
                    candidates.append({
                        "team": team, "player": player.get("player"), "stat": stat.upper(),
                        "side": side, "line": line, "line_type": "sportsbook",
                        "model_probability": probability, "odds": market.get(odds_key),
                        "book": market.get("book") or market.get("source"),
                        "projected_minutes": player.get("projected_minutes"),
                        "recent_starts": starts, "recent_start_sample": start_sample,
                        "recent5_minutes_avg": recent_minutes,
                        "recent5_minutes_sd": minutes_sd,
                        "role_stability": "stable recent starter" if stable_starter else "stable high-minute rotation",
                        "bet_eligible": False,
                        "ranking_basis": "ESPN recent role/minutes stability plus sportsbook line; research-only",
                    })
        candidates.sort(key=lambda row: row["model_probability"], reverse=True)
        watchlists[team] = candidates[:limit_per_team]
    return watchlists


def select_provisional_prop_watchlist(teams, limit_per_team=4, allow_model_reference=False):
    """Rank up to four research-only prop sides per team using verified markets only.

    Model-reference lines are useful for exploratory player projections, but
    their rounded-to-mean thresholds can create misleading extreme probabilities.
    They must never enter the 85% shortlist. Require a positive line and both
    sides of a current sportsbook quote; all entries remain research-only.
    """
    watchlists = {}
    for team, players in teams.items():
        candidates = []
        for player in players:
            projections = player.get("projections", {})
            has_sportsbook_line = any(
                isinstance(spec, dict)
                and spec.get("line") is not None
                and (spec.get("market") or {}).get("over_odds") is not None
                and (spec.get("market") or {}).get("under_odds") is not None
                for spec in projections.values()
            )
            for stat, projection in projections.items():
                sportsbook_line = projection.get("line")
                market = projection.get("market") or {}
                has_two_sided_market = (
                    sportsbook_line is not None
                    and market.get("over_odds") is not None
                    and market.get("under_odds") is not None
                )
                if has_two_sided_market:
                    line_type = "sportsbook"
                    line = sportsbook_line
                else:
                    # Never promote model-reference thresholds into the
                    # high-confidence shortlist, regardless of caller flags.
                    continue
                try:
                    line = float(line)
                    over_p = float(projection.get("over_probability"))
                    under_p = float(projection.get("under_probability"))
                except (TypeError, ValueError):
                    continue
                if line <= 0 or not (0 < over_p < 100 and 0 < under_p < 100):
                    continue
                if not 85.0 <= max(over_p, under_p) <= 95.0:
                    continue
                for side, probability, odds_key in (
                    ("OVER", over_p, "over_odds"), ("UNDER", under_p, "under_odds")
                ):
                    if not 85.0 <= probability <= 95.0:
                        continue
                    candidates.append({
                        "team": team, "player": player.get("player"),
                        "stat": stat.upper(), "side": side, "line": line,
                        "line_type": line_type, "model_probability": probability,
                        "odds": market.get(odds_key) if line_type == "sportsbook" else None,
                        "book": market.get("book") or market.get("source") if line_type == "sportsbook" else None,
                        "availability": player.get("availability", "unconfirmed"),
                        "projected_minutes": player.get("projected_minutes"),
                        "projected_starter": player.get("projected_starter"),
                        "minutes_source": player.get("minutes_source", "historical baseline"),
                        "bet_eligible": False,
                        "ranking_basis": (
                            f"{str(player.get('minutes_source', 'historical baseline')).replace(' ', '-')}; current sportsbook line; provisional model probability"
                            if line_type == "sportsbook"
                            else "historical-baseline model-reference threshold only; no sportsbook line posted"
                        ),
                    })
        candidates.sort(key=lambda row: row["model_probability"], reverse=True)
        watchlists[team] = candidates[:limit_per_team]
    return watchlists

def build_matchup_player_projections(home: str, away: str, game_date: date, season: int = 2027,
                                     trials: int = 50000, seed: int = 42,
                                     lines_by_player: dict[str, dict[str, float]] | None = None,
                                     confirmed_lineups: dict[str, Any] | None = None) -> dict[str, Any]:
    aliases = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
    team_codes = [aliases.get(home.upper(), home.upper()), aliases.get(away.upper(), away.upper())]
    lineup_ok, lineup_reason = validate_lineup_context(confirmed_lineups, team_codes)
    if not lineup_ok:
        return {
            "game_date": game_date.isoformat(), "home": team_codes[0], "away": team_codes[1],
            "season": season, "trials_per_player": trials, "teams": {team: [] for team in team_codes},
            "source": "NBA official injury report plus ESPN historical game logs",
            "warnings": [f"Player props withheld: {lineup_reason}."],
            "limitations": ["No player props are released until each included player has a fresh confirmed lineup, available/probable status, and a bounded minutes projection."],
        }
    try:
        injury = fetch_official_injuries(game_date, home, away, season)
    except (RuntimeError, OSError, ValueError) as exc:
        return {
            "game_date": game_date.isoformat(), "home": home.upper(), "away": away.upper(),
            "season": season, "trials_per_player": trials,
            "source": "NBA official roster and NBA Stats player game logs; official injury report unavailable",
            "teams": {}, "warnings": [f"Player projections withheld because the official NBA injury report could not be retrieved: {exc}"],
            "limitations": [
                "No player projections are produced without current official injury designations.",
                "This experimental model does not confirm starters, rotations, or expected minutes.",
            ],
        }
    warnings = list(injury.get("warnings", []))
    empty_teams = {team: [] for team in team_codes}
    # Fail closed: a missing team submission, third-party fallback, or player
    # assigned to the wrong current roster means we cannot safely know which
    # players are OUT. Do not generate any player props for either team.
    if injury.get("source") != "NBA official injury report":
        return {
            "game_date": game_date.isoformat(), "home": team_codes[0], "away": team_codes[1],
            "season": season, "trials_per_player": trials, "teams": empty_teams,
            "source": injury.get("source", "unknown injury source"),
            "warnings": warnings + ["Player props withheld: official NBA injury report is not verified."],
            "limitations": ["No player projections are produced unless both official team submissions and every parsed player/team assignment are validated."],
        }
    if injury.get("player_statuses_verified") is False:
        return {
            "game_date": game_date.isoformat(), "home": team_codes[0], "away": team_codes[1],
            "season": season, "trials_per_player": trials, "teams": empty_teams,
            "source": "NBA official injury report; player rows not structurally verified",
            "warnings": warnings + ["Player props withheld: official PDF player/team rows could not be verified from structured Team columns."],
            "limitations": ["Do not infer player availability from team-submission markers alone."],
        }
    submissions = injury.get("team_submission", {})
    missing_submissions = [team for team in team_codes if submissions.get(team) != "SUBMITTED"]
    if missing_submissions:
        return {
            "game_date": game_date.isoformat(), "home": team_codes[0], "away": team_codes[1],
            "season": season, "trials_per_player": trials, "teams": empty_teams,
            "source": "NBA official injury report",
            "warnings": warnings + ["Player props withheld: official injury submission missing or incomplete for " + ", ".join(missing_submissions) + "."],
            "limitations": ["Unknown or unsubmitted injury status is never treated as Available."],
        }
    rosters = {team: fetch_roster(team, season) for team in team_codes}
    roster_names = {
        team: {_player_name_key(player.get("name", "")) for player in roster if player.get("name")}
        for team, roster in rosters.items()
    }
    mismatches = [
        f"{row.get('player', 'Unknown')} ({row.get('team', 'unknown team')})"
        for row in injury.get("player_statuses", [])
        if row.get("team") not in roster_names
        or _player_name_key(row.get("player", "")) not in roster_names.get(row.get("team"), set())
    ]
    if mismatches:
        return {
            "game_date": game_date.isoformat(), "home": team_codes[0], "away": team_codes[1],
            "season": season, "trials_per_player": trials, "teams": empty_teams,            "source": "NBA official injury report; roster cross-check failed",
            "warnings": warnings + ["Player props withheld: injury report contains player/team roster mismatches: " + "; ".join(mismatches) + "."],
            "limitations": ["No player props are released when any official injury row cannot be matched to that team's current roster."],
        }
    status_map = {
        (row["team"], _player_name_key(row["player"])): row["status"]
        for row in injury.get("player_statuses", [])
    }
    # Validate both teams before projecting either side. A single team's
    # lineup/roster mismatch invalidates the matchup context as a whole; do
    # not publish apparently usable props for the opposing team.
    lineup_errors = []
    for team_code in team_codes:
        lineup = confirmed_lineups["teams"].get(team_code, {})
        roster_ok, roster_reason = validate_lineup_roster_membership(lineup, rosters[team_code])
        if not roster_ok:
            lineup_errors.append(f"{team_code}: {roster_reason}")
    if lineup_errors:
        return {
            "game_date": game_date.isoformat(), "home": team_codes[0], "away": team_codes[1],
            "season": season, "trials_per_player": trials, "teams": empty_teams,
            "source": "NBA official injury report; confirmed lineup/roster cross-check failed",
            "warnings": warnings + [
                "Player props withheld for the entire matchup because lineup/roster validation failed: "
                + "; ".join(lineup_errors) + "."
            ],
            "limitations": [
                "No player props are released for either team when either confirmed lineup fails current-roster validation."
            ],
        }
    injury_statuses_by_team, excluded_players_by_team = _injury_reporting_by_team(
        status_map, rosters, team_codes
    )

    teams = {}
    for team_code in team_codes:
        roster = rosters[team_code]
        projections = []
        lineup = confirmed_lineups["teams"].get(team_code, {})
        for player in roster:
            player_team_code = ALIASES.get(str(player.get("team_code") or "").upper(),
                                           str(player.get("team_code") or "").upper())
            if player_team_code and player_team_code != team_code:
                warnings.append(
                    f"Skipped {player.get('name', 'unknown')} from {team_code}: roster entry is explicitly tagged {player_team_code}."
                )
                continue
            if _player_name_key(player.get("name", "")) in EXCLUDED_PLAYER_NAMES:
                warnings.append(f"Excluded {player.get('name')} ({team_code}) by explicit simulator exclusion.")
                continue
            if not player["active"]:
                continue
            status = status_map.get((team_code, _player_name_key(player["name"])))
            if _is_out_status(status):
                continue
            lineup_entry = next((value for name, value in lineup.items()
                                 if str(name).casefold() == player["name"].casefold()), None)
            minutes, minutes_sd, lineup_error = confirmed_minutes(lineup_entry)
            if lineup_error:
                warnings.append(f"Withheld {player['name']} ({team_code}): {lineup_error}.")
                continue
            try:
                time.sleep(0.25)
                games = fetch_player_gamelog(player["id"], season, game_date, player.get("gamelog_provider", "NBA Stats"), player.get("team_code"))
                player_lines = _player_lines_for_team(lines_by_player or {}, team_code, player["name"])
                projection = project_player(player, games, status, trials,
                    seed + int(player["id"]) % 100000, player_lines, minutes, minutes_sd)
                if projection:
                    projections.append(projection)
            except (RuntimeError, ValueError) as exc:
                warnings.append(f"Skipped {player['name']} ({team_code}): {exc}")
        teams[team_code] = sorted(projections, key=lambda row: row["projected_minutes"], reverse=True)
        if len(projections) < 5:
            warnings.append(f"{team_code} produced only {len(projections)} eligible player projections; lineup/roster feed may be incomplete.")
    return {
        "game_date": game_date.isoformat(), "home": team_codes[0], "away": team_codes[1],
        "season": season, "trials_per_player": trials,
        "source": "NBA official roster and NBA Stats player game logs plus NBA official injury report",
        "injury_report_url": injury["report_url"],
        "confirmed_lineup_source": confirmed_lineups.get("source", "user-supplied confirmed lineup"),
        "confirmed_lineup_timestamp": confirmed_lineups.get("confirmed_at"),
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "injury_statuses_by_team": injury_statuses_by_team,
        "excluded_players_by_team": excluded_players_by_team,
        "listed_out_by_team": {team: [row for row in rows if str(row.get("status", "")).strip().casefold() == "out"] for team, rows in excluded_players_by_team.items()},
        "teams": teams,
        "best_two_props_by_team": select_best_two_props(teams, limit_per_team=2),
        "best_four_props_by_team": select_best_two_props(teams, limit_per_team=4),
        "prop_ranking_note": "Top four confirmed-lineup props per team require 85–95% model probability; no-vig edge and EV require both over and under prices from a verified market. All remain blocked from betting until calibration approval.",
        "warnings": warnings,
        "limitations": [
            "Only players explicitly present in the supplied confirmed lineup/minutes file are projected.",
            "Historical per-minute rates remain a statistical baseline; usage, matchup-position defense, role changes and teammate-absence impact are not automatically inferred.",
            "Questionable, Doubtful and Out players are excluded; players absent from the report are not guaranteed to play.",
            "No sportsbook player-prop lines are included unless supplied separately.",
        ],
    }


def build_provisional_matchup_projections(home: str, away: str, game_date: date,
                                          season: int = 2027, trials: int = 50000,
                                          seed: int = 42,
                                          lines_by_player: dict[str, dict[str, Any]] | None = None,
                                          projected_lineups: dict[str, Any] | None = None,
                                          external_starting_lineups: dict[str, Any] | None = None,
                                          roster_cache: dict[str, list[dict[str, Any]]] | None = None,
                                          fetch_external_lineups: bool = True) -> dict[str, Any]:
    """Produce non-betting projections, optionally guided by an unconfirmed projected rotation."""
    aliases = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
    team_codes = [aliases.get(home.upper(), home.upper()), aliases.get(away.upper(), away.upper())]
    warnings = [
        "PROVISIONAL ONLY: no confirmed game-specific starting lineups or minutes were supplied.",
        "Player availability may be unknown; verify the latest official NBA injury report before using any projection.",
        "Historical per-minute rates receive bounded pace/opponent-defense and recent usage adjustments; teammate-absence usage redistribution remains unmodeled.",
        "DraftKings lines are attached only when SportsGameOdds or the optional DunkAPI fallback returns a fresh two-sided market; missing markets remain unpriced."
    ]
    projected_teams = {}
    if projected_lineups is not None:
        try:
            stamp = datetime.fromisoformat(str(projected_lineups["projected_at"]).replace("Z", "+00:00"))
            age = datetime.now(timezone.utc) - stamp.astimezone(timezone.utc) if stamp.tzinfo else None
            if stamp.tzinfo is None or age < -timedelta(minutes=5) or age > timedelta(hours=12):
                raise ValueError("projected_at must be timezone-aware, not future-dated, and no older than 12 hours")
            if not str(projected_lineups.get("source", "")).strip():
                raise ValueError("projected lineup source is required")
            projected_teams = projected_lineups.get("teams", {})
            if not isinstance(projected_teams, dict) or any(
                team not in projected_teams or not isinstance(projected_teams[team], dict)
                for team in team_codes
            ):
                raise ValueError("projected lineup must include both requested teams")
        except (KeyError, TypeError, ValueError) as exc:
            warnings.append(f"Projected lineup ignored: {exc}. Historical minutes will be used.")
            projected_lineups = None
            projected_teams = {}
        else:
            warnings.append("Projected starters/rotation are estimates, not official confirmations; all projections remain NOT BET ELIGIBLE.")
    # If no external projected rotation is supplied, derive a conservative
    # research-only rotation from current-roster players' recent game logs.
    # project_player requires >=5 games and >=10 average minutes, so deep-bench
    # and low-sample players are naturally omitted. These are NOT lineup or
    # availability confirmations and can never unlock betting eligibility.
    if projected_lineups is None:
        warnings.append(
            "No external projected rotation supplied: generating provisional player "
            "candidates from current-roster game logs and season/recent minutes. "
            "Starter status is unknown; every projection remains NOT BET ELIGIBLE."
        )

    if fetch_external_lineups and projected_lineups is None and external_starting_lineups is None and os.environ.get("DUNKAPI_API_KEY", "").strip():
        try:
            external_starting_lineups = fetch_dunkapi_starting_lineups(game_date, home, away)
        except (RuntimeError, OSError, ValueError) as exc:
            warnings.append(
                f"DunkAPI projected/confirmed starting lineup unavailable ({exc}); "
                "recent game-log rotation fallback will be used."
            )
    elif projected_lineups is None and external_starting_lineups is None:
        warnings.append(
            "DUNKAPI_API_KEY is not configured; live expected/confirmed starters and the DunkAPI market fallback "
            "are unavailable. Historical game-log rotation estimates will be used."
        )
    injury_status_map = {}
    injury_availability_verified = False
    provisional_injury_feed_verified = False
    roster_cache = dict(roster_cache or {})
    injury_source = "unavailable"
    injury_url = None
    try:
        injury = fetch_official_injuries(game_date, home, away, season)
        injury_source = injury.get("source", "unknown")
        injury_url = injury.get("report_url")
        if injury_source == "NBA official injury report":
            injury_rows_verified = injury.get("player_statuses_verified") is True
            if not injury_rows_verified:
                warnings.append(
                    "Official injury PDF player rows were not structurally verified; "
                    "PDF player designations are ignored until independently checked."
                )
                injury_status_map = {}
            submissions = injury.get("team_submission", {})
            missing_submissions = [team for team in team_codes if submissions.get(team) != "SUBMITTED"]
            for team in missing_submissions:
                warnings.append(f"{team} official injury submission is not confirmed; availability remains unknown.")
            if injury_rows_verified:
                injury_status_map = {
                    (row.get("team"), _player_name_key(row.get("player", ""))): row.get("status")
                    for row in injury.get("player_statuses", [])
                    if row.get("team") in team_codes
                }
            else:
                # Never consume rows from an extraction that failed structural
                # verification, even if a few names happened to parse.
                injury_status_map = {}
            # Validate every official injury row against the correct current roster before trusting any status.
            rosters_for_validation = {
                team: roster_cache.get(team) or fetch_research_projection_roster(team, season)
                for team in team_codes
            }
            independent_roster_verified = all(
                bool(roster) and all(
                    player.get("roster_verification") == "independent NBA Stats/ESPN intersection"
                    for player in roster
                )
                for roster in rosters_for_validation.values()
            )
            if independent_roster_verified:
                warnings.append("Player projection pool is restricted to the independent NBA Stats + team-verified ESPN roster intersection; unmatched players are excluded.")
            else:
                warnings.append("NBA Stats roster service unavailable: provisional candidates use ESPN team-identity-verified rosters only. This fallback is research-only and cannot establish betting eligibility.")
            roster_cache.update(rosters_for_validation)
            roster_keys = {
                team: {_player_name_key(p.get("name", "")) for p in roster}
                for team, roster in rosters_for_validation.items()
            }
            bad_rows = [
                f"{row.get('player')} ({row.get('team')})"
                for row in injury.get("player_statuses", [])
                if row.get("team") not in roster_keys
                or _player_name_key(row.get("player", "")) not in roster_keys.get(row.get("team"), set())
            ]
            if bad_rows:
                # A malformed/misassigned injury row invalidates injury-status
                # trust, not the separate research-only player projection pool.
                # Ignore the entire injury feed and retain all availability as unknown.
                injury_status_map = {}
                injury_rows_verified = False
                warnings.append(
                    "Official injury rows failed current-team roster validation for "
                    + "; ".join(bad_rows)
                    + "; all injury statuses ignored and player availability remains unconfirmed."
                )
            injury_availability_verified = bool(
                injury_rows_verified and not missing_submissions and not bad_rows
                and independent_roster_verified
            )
            # If the official PDF is incomplete or has bad player/team associations,
            # use ESPN's team-tagged feed only when every injury row matches the
            # NBA-authoritative roster. If that fallback is unavailable or dirty,
            # still emit a roster-only research projection with availability unknown.
            # This preserves useful statistical projections without treating unknown
            # players as active or promoting any prop to betting eligibility.
            if missing_submissions or bad_rows or not injury_rows_verified:
                from nba.injuries import _espn_injury_fallback
                try:
                    fallback = _espn_injury_fallback(game_date, set(team_codes))
                except Exception as fallback_error:
                    injury_status_map = {}
                    warnings.append(
                        "ESPN injury fallback unavailable; all player availability is unknown "
                        f"({fallback_error}). Roster-only projections remain provisional."
                    )
                else:
                    fallback_rows = fallback.get("player_statuses", [])
                    fallback_bad_rows = [
                        f"{row.get('player')} ({row.get('team')})"
                        for row in fallback_rows
                        if row.get("team") not in roster_keys
                        or _player_name_key(row.get("player", "")) not in roster_keys.get(row.get("team"), set())
                    ]
                    warnings.extend(fallback.get("warnings", []))
                    if fallback_bad_rows:
                        injury_status_map = {}
                        warnings.append(
                            "ESPN injury rows failed NBA-roster validation; no injury designations "
                            "were trusted: " + "; ".join(fallback_bad_rows)
                            + ". Roster-only projections remain provisional."
                        )
                    else:
                        injury_status_map = {
                            (row.get("team"), _player_name_key(row.get("player", ""))): row.get("status")
                            for row in fallback_rows if row.get("team") in team_codes
                        }
                        provisional_injury_feed_verified = True
                        injury_source = fallback.get("source", "ESPN public injury feed")
                        injury_url = fallback.get("report_url")
                        warnings.append(
                            "Official NBA PDF injury data failed completeness/team validation; "
                            "ESPN injury rows that match the NBA roster are used only to exclude "
                            "listed unavailable players. Missing ESPN entries remain availability-unknown."                        )
        else:
            warnings.append("Official NBA injury report source was not verified; player availability is unknown.")
    except (RuntimeError, OSError, ValueError) as exc:
        warnings.append(f"Official injury report unavailable ({exc}); player availability is unknown.")

    # Research projections do not require an injury feed to be available.
    # When no injury source can be validated, keep players in a conditional
    # research pool, label availability unknown, and never mark picks eligible.
    if not injury_availability_verified and not provisional_injury_feed_verified:
        warnings.append(
            "No injury feed passed roster validation; player projections continue as "
            "conditional research estimates with availability unknown. Check official "
            "inactives before relying on any player projection."
        )

    # Ensure both current-team rosters are available before validating any
    # external starting-five or inactive-player names.
    for team_code in team_codes:
        if team_code not in roster_cache:
            try:
                roster_cache[team_code] = fetch_research_projection_roster(team_code, season)
            except (RuntimeError, OSError, ValueError) as exc:
                warnings.append(f"Could not prefetch {team_code} roster for lineup validation: {exc}")

    if external_starting_lineups is not None:
        lineup_errors = []
        for team_code in team_codes:
            roster_names = {
                _player_name_key(player.get("name", ""))
                for player in roster_cache.get(team_code, [])
            }
            lineup_row = external_starting_lineups["teams"].get(team_code, {})
            supplied_names = lineup_row.get("starters", []) + lineup_row.get("inactive", [])
            unmatched = [name for name in supplied_names if _player_name_key(name) not in roster_names]
            if unmatched:
                lineup_errors.append(f"{team_code}: " + ", ".join(unmatched))
        if lineup_errors:
            warnings.append(
                "DunkAPI lineup/inactive names failed exact current-roster membership checks; "
                "the entire external lineup snapshot was rejected: " + "; ".join(lineup_errors)
            )
            external_starting_lineups = None
        else:
            warnings.append(
                "DunkAPI expected/confirmed starting fives and inactive lists matched both current team rosters; "
                "historical game logs still determine estimated minutes."
            )

    injury_statuses_by_team = {team: [] for team in team_codes}
    excluded_players_by_team = {team: [] for team in team_codes}
    for (status_team, player_key), status_value in injury_status_map.items():
        if status_team in injury_statuses_by_team:
            injury_statuses_by_team[status_team].append({"player_key": player_key, "status": status_value})

    teams = {}
    rotation_allocation_by_team = {}
    for team_index, team_code in enumerate(team_codes):
        opponent_code = team_codes[1 - team_index]
        try:
            matchup_multipliers = matchup_rate_multipliers(team_code, opponent_code)
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            matchup_multipliers = {}
            warnings.append(
                f"{team_code} matchup adjustments unavailable ({exc}); neutral rate multipliers used."
            )
        try:
            roster = roster_cache.get(team_code) or fetch_research_projection_roster(team_code, season)
        except (RuntimeError, OSError, ValueError) as exc:
            warnings.append(f"Could not retrieve {team_code} roster: {exc}")
            teams[team_code] = []
            rotation_allocation_by_team[team_code] = {
                "status": "unavailable", "projected_minutes": 0.0,
                "regulation_target_minutes": 240.0, "players_projected": 0,
            }
            continue
        projections = []
        projected_roster = projected_teams.get(team_code, {}) if projected_lineups else {}
        if projected_lineups:
            roster_keys = {_player_name_key(row.get("name", "")) for row in roster}
            unknown_names = [name for name in projected_roster if _player_name_key(name) not in roster_keys]
            if unknown_names:
                warnings.append(f"{team_code} projected lineup contains names not found on the NBA roster; ignored: {', '.join(unknown_names)}")
        eligible_players = []
        external_lineup = external_starting_lineups["teams"].get(team_code) if external_starting_lineups else None
        external_inactive_keys = {
            _player_name_key(name) for name in (external_lineup.get("inactive", []) if external_lineup else [])
        }
        for player in roster:
            if _player_name_key(player.get("name", "")) in EXCLUDED_PLAYER_NAMES:
                warnings.append(f"Excluded {player.get('name')} ({team_code}) by explicit simulator exclusion.")
                continue
            if not player.get("active", False):
                continue
            if _player_name_key(player.get("name", "")) in external_inactive_keys:
                excluded_players_by_team[team_code].append({
                    "player": player["name"], "status": "Inactive",
                    "source": "DunkAPI starting-lineup feed",
                })
                warnings.append(f"Excluded {player['name']} ({team_code}): listed inactive by DunkAPI lineup feed.")
                continue
            projected_entry = next((entry for name, entry in projected_roster.items()
                                    if _player_name_key(name) == _player_name_key(player.get("name", ""))), None)
            if projected_lineups and not isinstance(projected_entry, dict):
                continue
            status = injury_status_map.get((team_code, _player_name_key(player.get("name", ""))))
            # A verified OUT designation or an explicit projected-lineup OUT is a hard exclusion.
            if str(status or "").strip().casefold() in {"out", "questionable", "doubtful"}:
                excluded_players_by_team[team_code].append({"player": player["name"], "status": status, "source": injury_source})
                warnings.append(f"Excluded {player['name']} ({team_code}): injury-feed status is {status}.")
                continue
            if isinstance(projected_entry, dict) and str(projected_entry.get("status", "")).strip().casefold() in {"out", "questionable", "doubtful", "inactive", "suspended"}:
                projected_status = str(projected_entry.get("status")).strip()
                excluded_players_by_team[team_code].append({"player": player["name"], "status": projected_status, "source": "projected lineup"})
                warnings.append(f"Excluded {player['name']} ({team_code}): projected lineup marks player {projected_status}.")
                continue
            rotation_minutes = rotation_sd = None
            if isinstance(projected_entry, dict):
                try:
                    rotation_minutes = float(projected_entry["minutes"])
                    rotation_sd = float(projected_entry.get("minutes_sd", 3.0))
                except (KeyError, TypeError, ValueError):
                    warnings.append(f"Skipped {player['name']} ({team_code}): projected minutes are missing or invalid.")
                    continue
            eligible_players.append((player, projected_entry, status, rotation_minutes, rotation_sd))

        def fetch_player_logs(item):
            player, projected_entry, status, rotation_minutes, rotation_sd = item
            try:
                games = fetch_player_gamelog(
                    player["id"], season, game_date,
                    player.get("gamelog_provider", "NBA Stats"),
                    player.get("team_code"),
                )
                return item, games, None
            except (RuntimeError, ValueError, OSError) as exc:
                return item, None, str(exc)
            except Exception as exc:
                return item, None, f"unexpected game-log error: {exc}"

        # Fetch logs first, then allocate a single 240-minute regulation
        # budget across the eligible rotation before projecting any stat.
        # This makes each player's minutes and stat distributions consistent
        # with one shared team rotation rather than independent baselines.
        fetched_logs = []
        with ThreadPoolExecutor(max_workers=min(6, max(1, len(eligible_players)))) as executor:
            futures = [executor.submit(fetch_player_logs, item) for item in eligible_players]
            for future in as_completed(futures):
                item, games, error = future.result()
                if error:
                    warnings.append(f"Skipped {item[0].get('name')} ({team_code}): {error}")
                elif games:
                    fetched_logs.append((item, games))

        rotation_scale = 1.0
        if not projected_lineups and fetched_logs:
            raw_minutes = []
            for item, games in fetched_logs:
                if len(games) < MIN_GAMES:
                    continue
                all_minutes = [float(game["minutes"]) for game in games]
                if not all_minutes or sum(all_minutes) / len(all_minutes) < MIN_AVERAGE_MINUTES:
                    continue
                recent_minutes = [float(game["minutes"]) for game in games[-5:]]
                estimate = 0.65 * (sum(all_minutes) / len(all_minutes)) + 0.35 * (sum(recent_minutes) / len(recent_minutes))
                raw_minutes.append(estimate)
            total_raw_minutes = sum(raw_minutes)
            if total_raw_minutes > 240.0:
                rotation_scale = 240.0 / total_raw_minutes
                if rotation_scale < 0.5:
                    warnings.append(
                        f"{team_code} raw historical rotation totals {total_raw_minutes:.1f} minutes; "
                        f"240-minute normalization factor {rotation_scale:.3f} is outside safety bounds. "
                        "Player projections withheld for this team."
                    )
                    fetched_logs = []
                else:
                    warnings.append(
                        f"{team_code} historical rotation was reduced from {total_raw_minutes:.1f} "
                        "raw minutes to a 240-minute regulation allocation; individual minutes remain estimates."
                    )
            elif total_raw_minutes > 0:
                warnings.append(
                    f"{team_code} eligible historical rotation totals {total_raw_minutes:.1f} minutes; "
                    "no upward minute scaling was applied because available player logs do not cover a full rotation."
                )

        for item, games in fetched_logs:
            player, projected_entry, status, rotation_minutes, rotation_sd = item
            try:
                player_lines = _player_lines_for_team(lines_by_player or {}, team_code, player["name"])
                projection = project_player(
                    player, games, status, trials,
                    seed + int(player["id"]) % 100000, player_lines,
                    projected_rotation_minutes=rotation_minutes,
                    projected_rotation_minutes_sd=rotation_sd,
                    stat_rate_multipliers=(projected_entry.get("stat_rate_multipliers")
                                           if isinstance(projected_entry, dict) else None),
                    team_minutes_scale=(1.0 if projected_lineups else rotation_scale),
                    matchup_multipliers=matchup_multipliers,
                )
                if projection:
                    projection["team_code"] = team_code
                    projection["roster_identity"] = (
                        "verified team-tagged roster entry"
                        if ALIASES.get(str(player.get("team_code") or "").upper(),
                                       str(player.get("team_code") or "").upper()) == team_code
                        else "team code absent from mocked/provider roster entry"
                    )
                    projection["roster_source"] = player.get("roster_source", "unspecified roster source")
                    recent_games = games[-10:]
                    start_data_available = any(game.get("start_status_available") for game in recent_games)
                    projection["recent_starts"] = sum(bool(game.get("started")) for game in recent_games) if start_data_available else None
                    projection["recent_start_sample"] = len(recent_games)
                    projection["projected_starter"] = bool(projected_entry.get("starter")) if isinstance(projected_entry, dict) else None
                    projection["projected_starter_source"] = "supplied projected lineup" if isinstance(projected_entry, dict) else (
                        "automatic ESPN/NBA recent game-log start frequency" if start_data_available else "automatic recent 5-game minutes/rotation rank; starter estimate"
                    )
                    projection["availability"] = availability_label(
                        status, injury_source, injury_availability_verified
                    )
                    projection["bet_eligible"] = False
                    projection["warnings"] = [
                        ("Minutes use a supplied projected rotation estimate, not a confirmed game-specific assignment."
                         if isinstance(projected_entry, dict)
                         else ("Historical minutes were reduced to fit the shared 240-minute regulation budget; starter status is estimated."
                               if rotation_scale < 1.0
                               else "Historical minutes were not inflated because eligible logs do not cover a full team rotation; starter status is estimated.")),
                        "Availability and starting status are not confirmed by this projection."
                    ]
                    projections.append(projection)
            except (RuntimeError, ValueError, OSError) as exc:
                warnings.append(f"Skipped {player.get('name')} ({team_code}): {exc}")
            except Exception as exc:
                warnings.append(f"Skipped {player.get('name')} ({team_code}): unexpected projection error: {exc}")
        # Prefer a roster-validated external starting five when available.
        # It determines starter labels only; minutes remain historical estimates.
        if external_lineup is not None:
            external_starters = {_player_name_key(name) for name in external_lineup.get("starters", [])}
            lineup_status = external_lineup.get("lineup_status", "Expected")
            for player_projection in projections:
                is_starter = _player_name_key(player_projection.get("player", "")) in external_starters
                player_projection["projected_starter"] = is_starter
                player_projection["projected_starter_source"] = f"DunkAPI {lineup_status.lower()} starting lineup"
                player_projection["projected_starter_status"] = lineup_status
        # Otherwise infer the starting five from recent official game-log
        # starts, then recent minutes as an explicitly labeled fallback.
        elif not projected_lineups:
            has_start_data = any(player.get("recent_starts") is not None for player in projections)
            if has_start_data:
                projections.sort(key=lambda row: (
                    row.get("recent_starts") or 0,
                    row.get("projected_minutes") or 0,
                ), reverse=True)
                starter_source = "recent official game-log start frequency"
            else:
                projections.sort(key=lambda row: (
                    row.get("recent5_minutes_avg") or 0,
                    row.get("projected_minutes") or 0,
                ), reverse=True)
                starter_source = "recent 5-game minutes/rotation rank; starter estimate"
            for rank, player_projection in enumerate(projections):
                player_projection["projected_starter"] = rank < 5
                player_projection["projected_starter_source"] = starter_source
                player_projection["rotation_rank"] = rank + 1
        teams[team_code] = sorted(projections, key=lambda row: row["projected_minutes"], reverse=True)
        allocated_minutes = sum(float(row.get("projected_minutes") or 0.0) for row in projections)
        allocation_status = rotation_allocation_status(allocated_minutes)
        if allocation_status == "failed_overallocated":
            warnings.append(
                f"{team_code} projected player minutes total {allocated_minutes:.1f}, above the 240-minute "
                "regulation budget; all player projections for this team were withheld."
            )
            teams[team_code] = []
            allocated_minutes = 0.0
        elif allocation_status == "underfilled":
            warnings.append(
                f"{team_code} projected player minutes total {allocated_minutes:.1f}, below 240; "
                "the available player logs do not cover a complete rotation."
            )
        rotation_allocation_by_team[team_code] = {
            "status": allocation_status,
            "projected_minutes": round(allocated_minutes, 2),
            "regulation_target_minutes": 240.0,
            "players_projected": len(teams[team_code]),
            "minutes_source": (
                "supplied projected lineup" if projected_lineups
                else "historical player minutes; normalized downward only when above 240"
            ),
            "confirmed": False,
        }
    return {
        "mode": "provisional_projection_only",
        "bet_eligible": False,
        "game_date": game_date.isoformat(), "home": team_codes[0], "away": team_codes[1],
        "season": season, "trials_per_player": trials,
        "source": "NBA official roster and NBA Stats historical player game logs",
        "injury_report_source": injury_source, "injury_report_url": injury_url,
        "primary_player_data_source": "ESPN team rosters, ESPN athlete game logs, ESPN scoreboard/event team identity and ESPN injury/lineup feeds where available; NBA official injury report used as a safety cross-check",
        "projected_lineup_source": (
            projected_lineups.get("source") if projected_lineups
            else external_starting_lineups.get("source") if external_starting_lineups
            else "Automatic ESPN recent game-log starter-frequency and rotation-minutes model"
        ),
        "projected_lineup_timestamp": (
            projected_lineups.get("projected_at") if projected_lineups
            else max((row.get("confirmed_at") or row.get("expected_at") or "" for row in external_starting_lineups["teams"].values()), default=None)
            if external_starting_lineups else None
        ),
        "projected_lineup_method": (
            "DunkAPI Expected/Confirmed starting five; player minutes estimated from historical game logs"
            if external_starting_lineups else
            "last 10 games start frequency when supplied by provider; otherwise last 5 game minutes hierarchy; player projections use recent/season rates and projected rotation minutes"
        ),
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "injury_statuses_by_team": injury_statuses_by_team,
        "excluded_players_by_team": excluded_players_by_team,
        "listed_out_by_team": {team: [row for row in rows if str(row.get("status", "")).strip().casefold() == "out"] for team, rows in excluded_players_by_team.items()},
        "teams": teams,
        "rotation_allocation_by_team": rotation_allocation_by_team,
        "best_two_props_by_team": select_best_two_props(teams),
        "provisional_prop_watchlist_by_team": select_provisional_prop_watchlist(
            teams, allow_model_reference=provisional_injury_feed_verified
        ),
        "top_provisional_props_by_team": select_provisional_prop_watchlist(
            teams, allow_model_reference=provisional_injury_feed_verified
        ),
        "protected_props_by_team": select_protected_prop_watchlist(teams),
        "protected_props_note": "Protected props are a conservative research-only shortlist requiring stable recent starts or minutes, a sportsbook line, and 62–85% model probability. They are not guarantees and remain NOT BET ELIGIBLE until all official lineup, injury, and market checks pass.",
        "prop_ranking_note": "top_provisional_props_by_team contains up to four research-only prop sides per team with 85–95% model probability, only when a verified two-sided sportsbook line is available. Model-reference thresholds never qualify; no threshold is lowered to fill the list. Never betting eligible.",
        "warnings": warnings,
        "limitations": [
            "Not a confirmed active-player list or confirmed lineup; every projection remains bet_eligible=false.",
            ("Projected minutes are supplied rotation estimates, not confirmed game-specific rotations."
             if projected_lineups else
             "Starting five comes from a roster-validated DunkAPI Expected/Confirmed feed when available; minutes remain estimated from player game logs."
             if external_starting_lineups else
             "Projected starters and rotations are estimated from each player’s recent 10-game starts and last 5-game minutes; provider start-status gaps use a labeled minutes-rank proxy, not official confirmation."),
            "Model-reference probabilities are exploratory only and are excluded from the 85–95% shortlist. Shortlist candidates require a verified two-sided sportsbook quote.",
            "Players listed Out, Questionable, or Doubtful in the roster-validated injury feed are excluded. Players absent from that feed still have unconfirmed availability; verify the official report and starting lineup before betting."
        ]
    }

def render_prop_summary(result: dict[str, Any]) -> str:
    """Render player projections, line comparisons, projected margins and Over/Under probabilities."""
    lines = [
        "DOUG'S ELITE NBA PLAYER PROP PROJECTIONS",
        f"Matchup: {result.get('away', '???')} at {result.get('home', '???')}",
        f"Game date: {result.get('game_date', 'unknown')}",
        f"Mode: {result.get('mode', 'confirmed-lineup projection')}",
        f"Bet eligible: {bool(result.get('bet_eligible', False))}",
        "",
    ]
    provisional = result.get("bet_eligible") is not True
    listed_out = result.get("listed_out_by_team") or {}
    if listed_out:
        lines.extend(["LISTED OUT — EXCLUDED FROM PLAYER PROJECTIONS", ""])
        for team in (result.get("away"), result.get("home")):
            names = [f"{row.get('player')} ({row.get('status')})" for row in listed_out.get(team, [])]
            lines.append(f"  {team}: {', '.join(names) if names else 'No verified OUT designation captured'}")
        lines.append("")
    if provisional:
        protected = result.get("protected_props_by_team") or {}
        if any(protected.values()):
            lines.extend(["PROTECTED PROPS — STABLE RECENT ROLE SHORTLIST (RESEARCH ONLY)", ""])
            for team in (result.get("away"), result.get("home")):
                for item in protected.get(team, []):
                    lines.append(
                        f"  {team} | {item.get('player')} | {item.get('stat')} {item.get('side')} {item.get('line')} "
                        f"| {item.get('model_probability'):.1f}% | {item.get('role_stability')} "
                        f"| recent 5-game minutes {item.get('recent5_minutes_avg'):.1f} ± {item.get('recent5_minutes_sd'):.1f} "
                        f"| NOT BET ELIGIBLE"
                    )
            lines.append("")
        lines.extend([
            "PROVISIONAL RESEARCH ONLY — projected-lineup estimates, not confirmed betting picks.",
            "Projected starters and minutes are estimates; verify official availability before wagering.",
            "",
        ])
    teams = result.get("teams") or {}
    watchlists = result.get("top_provisional_props_by_team") or result.get("provisional_prop_watchlist_by_team") or {}
    confirmed = result.get("best_four_props_by_team") or result.get("best_two_props_by_team") or {}
    for team in (result.get("away"), result.get("home")):
        if not team:
            continue
        lines.append(f"{team} — PROJECTED STARTERS AND RECENT ROTATION")
        allocation = (result.get("rotation_allocation_by_team") or {}).get(team)
        if allocation:
            lines.append(
                f"  Regulation minutes: {allocation.get('projected_minutes', 0):.1f}/240 "
                f"({allocation.get('status')}; estimated, not confirmed)"
            )
        players = teams.get(team) or []
        starters = [p for p in players if p.get("projected_starter") is True]
        if starters:
            lines.append("  Projected five: " + ", ".join(p.get("player", "Unknown") for p in starters[:5]))
            sources = sorted({p.get("projected_starter_source") for p in starters if p.get("projected_starter_source")})
            if sources:
                lines.append("  Starter method: " + "; ".join(sources))
            lineup_statuses = sorted({p.get("projected_starter_status") for p in starters if p.get("projected_starter_status")})
            if lineup_statuses:
                lines.append("  External lineup status: " + ", ".join(lineup_statuses))
        lines.append(f"{team} — ALL PLAYER PROJECTIONS (PTS / REB / AST / 3PM / STL / BLK / BLK+STL / PRA)")
        if not players:
            lines.append("  No player projections returned for this team.")
        for player in players:
            stats = player.get("projections") or {}
            def mean(stat):
                value = (stats.get(stat) or {}).get("mean")
                return f"{value:.1f}" if isinstance(value, (int, float)) else "n/a"
            starter = "PROJECTED STARTER" if player.get("projected_starter") is True else "rotation"
            starts = player.get("recent_starts")
            start_note = f" | recent starts {starts}/{player.get('recent_start_sample', 10)}" if starts is not None else ""
            minutes = player.get("projected_minutes")
            minutes_text = f"{minutes:.1f} min" if isinstance(minutes, (int, float)) else "minutes n/a"
            lines.append(
                f"  {player.get('player', 'Unknown')} ({starter}) | {minutes_text}{start_note} | "
                f"PTS {mean('points')} | REB {mean('rebounds')} | AST {mean('assists')} | "
                f"3PM {mean('threes')} | STL {mean('steals')} | BLK {mean('blocks')} | TOV {mean('turnovers')} | "
                f"PR {mean('points_rebounds')} | PA {mean('points_assists')} | RA {mean('rebounds_assists')} | "
                f"BLK+STL {mean('blocks_steals')} | PRA {mean('pra')} | DD% {mean('double_double')} | TD% {mean('triple_double')}"
            )
            historical = player.get("historical_context") or {}
            last10, last20 = historical.get("last_10") or {}, historical.get("last_20") or {}
            if last10 or last20:
                lines.append(
                    "    HISTORICAL GAME LOG AVERAGES (not sportsbook-line hit rates): "
                    f"L10 PTS/REB/AST {last10.get('points', 'n/a')}/{last10.get('rebounds', 'n/a')}/{last10.get('assists', 'n/a')} | "
                    f"L20 {last20.get('points', 'n/a')}/{last20.get('rebounds', 'n/a')}/{last20.get('assists', 'n/a')}"
                )
            usage_proxy=player.get("usage_proxy_per36")
            recent_usage_proxy=player.get("recent5_usage_proxy_per36")
            usage_change=player.get("usage_proxy_change_pct")
            if isinstance(usage_proxy,(int,float)):
                recent_text=f"{recent_usage_proxy:.1f}" if isinstance(recent_usage_proxy,(int,float)) else "n/a"
                change_text=f"{usage_change:+.1f}%" if isinstance(usage_change,(int,float)) else "n/a"
                lines.append(f"    Usage-volume proxy: season {usage_proxy:.1f}/36 | recent 5 {recent_text}/36 | change {change_text} (not official usage%)")
            for stat in ("points", "rebounds", "assists", "threes", "steals", "blocks", "turnovers", "points_rebounds", "points_assists", "rebounds_assists", "blocks_steals", "pra", "double_double", "triple_double"):
                projection = stats.get(stat) or {}
                if projection.get("probability_line_type") == "model_event_probability":
                    event_probability = projection.get("over_probability")
                    if isinstance(event_probability, (int, float)):
                        lines.append(f"    {stat.upper()} EVENT PROBABILITY: {event_probability:.1f}% (model estimate; no sportsbook line)")
                    else:
                        lines.append(f"    {stat.upper()} EVENT PROBABILITY: unavailable")
                    continue
                if projection.get("probability_line_type") == "model_reference":
                    projected_mean = projection.get("mean")
                    median_value = projection.get("median")
                    p75_value = projection.get("p75")
                    if isinstance(projected_mean, (int, float)):
                        median_text = f"{median_value:.1f}" if isinstance(median_value, (int, float)) else "n/a"
                        p75_text = f"{p75_value:.1f}" if isinstance(p75_value, (int, float)) else "n/a"
                        lines.append(
                            f"    {stat.upper()} FORECAST: mean {projected_mean:.1f} | "
                            f"median {median_text} | P75 {p75_text} "
                            "(no sportsbook line; no market over/under probability)"
                        )
                    else:
                        lines.append(f"    {stat.upper()} FORECAST: unavailable (no sportsbook line)")
                    continue
                probability_line = projection.get("probability_line")
                over_probability = projection.get("over_probability")
                under_probability = projection.get("under_probability")
                if probability_line is None or over_probability is None or under_probability is None:
                    lines.append(f"    {stat.upper()} O n/a / U n/a (comparison line unavailable)")
                    continue
                line_label = "SPORTSBOOK LINE" if projection.get("probability_line_type") == "sportsbook" else "MODEL REFERENCE LINE — NOT A BOOK LINE"
                projected_mean = projection.get("mean")
                if isinstance(projected_mean, (int, float)):
                    difference = projected_mean - probability_line
                    if abs(difference) < 0.05:
                        margin_text = f"projected {projected_mean:.1f} — EVEN with line"
                    elif difference > 0:
                        margin_text = f"projected {projected_mean:.1f} — OVER by {difference:.1f}"
                    else:
                        margin_text = f"projected {projected_mean:.1f} — UNDER by {abs(difference):.1f}"
                    lines.append(f"    {stat.upper()} PROJECTION: {margin_text} (line {probability_line:g})")
                lines.append(
                    f"    {stat.upper()} OVER {over_probability:.1f}% | UNDER {under_probability:.1f}% "
                    f"at {probability_line:g} [{line_label}]"
                )
        candidates = watchlists.get(team) or confirmed.get(team) or []
        if candidates:
            lines.append(f"{team} — TOP 4 MODEL PROP CANDIDATES (85–95%, RESEARCH ONLY)")
            for item in candidates:
                odds = item.get("odds")
                odds_text = f"{odds:+g}" if isinstance(odds, (int, float)) else "odds unavailable"
                line_value = item.get("line")
                line_text = f"{item.get('side')} {line_value:g}" if isinstance(line_value, (int, float)) else str(item.get("side", ""))
                probability = item.get("model_probability")
                probability_text = f"{probability:.1f}%" if isinstance(probability, (int, float)) else "n/a"
                minutes = item.get("projected_minutes")
                minutes_text = f"{minutes:.1f} min" if isinstance(minutes, (int, float)) else "minutes unconfirmed"
                lines.append(
                    f"  {item.get('player', 'Unknown')} | {item.get('stat', 'PROP')} | "
                    f"{line_text} | Model: {probability_text} | {odds_text} | "
                    f"{item.get('book') or 'book unavailable'} | {minutes_text} | " +
                    f"{'SPORTSBOOK LINE' if item.get('line_type') == 'sportsbook' else 'MODEL REFERENCE — NOT A BOOK LINE'} | NOT BET ELIGIBLE"
                )
        else:
            lines.append("  No verified two-sided sportsbook player-prop lines were returned; model stat projections above are still shown.")
        lines.append("")
    if result.get("warnings"):
        lines.append("DATA WARNINGS")
        lines.extend(f"- {warning}" for warning in result["warnings"])
    return "\n".join(lines).rstrip() + "\n"


def main():
    parser = argparse.ArgumentParser(description="Generate experimental NBA player points/rebounds/assists/3PM/steals/blocks/turnovers/combo/double-double projections")
    parser.add_argument("--home", required=True)
    parser.add_argument("--away", required=True)
    parser.add_argument("--date", required=True)
    parser.add_argument("--season", type=int, default=2027)
    parser.add_argument("--trials", type=int, default=50000)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--output", default="nba-player-projections.json")
    parser.add_argument("--summary-output", default="", help="Optional human-readable player prop summary path")
    parser.add_argument("--lines-json", default="", help="Optional JSON mapping lowercase player names to points/rebounds/assists/threes/steals/blocks/turnovers/points_rebounds/points_assists/rebounds_assists/blocks_steals/pra lines")
    parser.add_argument("--lineups-json", default="", help="Confirmed game-specific lineups and minutes")
    parser.add_argument("--provisional", action="store_true", help="Emit historical-baseline player projections without confirmed lineups; never betting eligible")
    parser.add_argument("--projected-lineups-json", default="", help="Unconfirmed projected starters/rotation and minutes; research-only, never betting eligible")
    args = parser.parse_args()
    lines = {}
    if args.lines_json:
        raw_lines = json.loads(Path(args.lines_json).read_text(encoding="utf-8"))
        if not isinstance(raw_lines, dict):
            parser.error("--lines-json must contain an object keyed by player name")
        lines = {str(name).casefold(): values for name, values in raw_lines.items() if isinstance(values, dict)}
    projected_lineups = None
    if args.projected_lineups_json:
        projected_lineups = json.loads(Path(args.projected_lineups_json).read_text(encoding="utf-8"))
        if not isinstance(projected_lineups, dict):
            parser.error("--projected-lineups-json must contain source, projected_at and teams")
    lineups = None
    if args.lineups_json:
        lineups = json.loads(Path(args.lineups_json).read_text(encoding="utf-8"))
        if not isinstance(lineups, dict):
            parser.error("--lineups-json must contain an object with source, confirmed_at and teams")
    game_day = date.fromisoformat(args.date)
    bookmaker = os.getenv("SPORTSGAMEODDS_BOOKMAKER", "draftkings")
    dunkapi_key = os.getenv("DUNKAPI_API_KEY", "").strip()
    external_starting_lineups = None
    dunk_roster_cache: dict[str, list[dict[str, Any]]] = {}
    if args.provisional and not projected_lineups and dunkapi_key:
        try:
            external_starting_lineups = fetch_dunkapi_starting_lineups(
                game_day, args.home, args.away, dunkapi_key
            )
        except (RuntimeError, OSError, ValueError) as exc:
            print(f"DunkAPI starting-lineup fallback unavailable: {exc}")
    try:
        live_lines, odds_metadata = fetch_player_prop_lines(
            args.home, args.away, game_day,
            os.getenv("SPORTSGAMEODDS_API_KEY", ""), bookmaker
        )
    except RuntimeError as exc:
        live_lines, odds_metadata = {}, {
            "status": "unavailable", "provider": "SportsGameOdds",
            "bookmaker": bookmaker, "error": str(exc)
        }
    # SportsGameOdds can rate-limit. If it does not return two-sided lines,
    # optionally fall back to DunkAPI's timestamped game-specific markets.
    if not live_lines and dunkapi_key and external_starting_lineups and external_starting_lineups.get("game_id"):
        try:
            name_to_teams: dict[str, set[str]] = {}
            for team in (args.home, args.away):
                roster = fetch_research_projection_roster(team, args.season)
                canonical_team = ALIASES.get(team.upper(), team.upper())
                dunk_roster_cache[canonical_team] = roster
                for player in roster:
                    name_key = _player_name_key(player.get("name", ""))
                    if name_key:
                        name_to_teams.setdefault(name_key, set()).add(canonical_team)
            team_by_player = {
                name: next(iter(team_set))
                for name, team_set in name_to_teams.items()
                if len(team_set) == 1
            }
            dunk_lines, dunk_metadata = fetch_dunkapi_player_prop_lines(
                external_starting_lineups["game_id"], game_day, args.home, args.away,
                dunkapi_key, team_by_player, bookmaker,
            )
            if dunk_lines:
                live_lines, odds_metadata = dunk_lines, dunk_metadata
            else:
                odds_metadata = {
                    **dunk_metadata,
                    "primary_provider": "SportsGameOdds",
                    "primary_provider_status": odds_metadata.get("status"),
                }
        except (RuntimeError, OSError, ValueError) as exc:
            odds_metadata = {
                **odds_metadata,
                "fallback_provider": "DunkAPI",
                "fallback_error": str(exc),
            }
    for player_name, markets in live_lines.items():
        lines.setdefault(player_name, {}).update(markets)
    if args.provisional:
        result = build_provisional_matchup_projections(
            args.home, args.away, game_day, args.season, args.trials, args.seed, lines,
            projected_lineups=projected_lineups,
            external_starting_lineups=external_starting_lineups,
            roster_cache=dunk_roster_cache,
            fetch_external_lineups=False,
        )
    else:
        result = build_matchup_player_projections(
            args.home, args.away, game_day, args.season, args.trials, args.seed, lines, lineups
        )
    from nba.historical_edges import attach_player_profiles
    result = attach_player_profiles(result)
    result["player_prop_odds"] = odds_metadata
    if odds_metadata.get("status") != "available":
        result.setdefault("warnings", []).append(
            f"No verified two-sided {bookmaker} player-prop lines were retrieved from the configured market providers; model projections remain available without sportsbook comparisons."
        )
    Path(args.output).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    if args.summary_output:
        Path(args.summary_output).write_text(render_prop_summary(result), encoding="utf-8")
    print(json.dumps(result, indent=2))

if __name__ == "__main__":
    main()