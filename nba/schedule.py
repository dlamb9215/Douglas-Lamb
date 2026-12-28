"""ESPN public NBA scoreboard adapter for verified matchup and rest context.

ESPN's site scoreboard is an undocumented public feed, not an official supported API.
Use low request volume, short timeouts and explicit source/timestamp metadata.
No injury status is inferred. Arena travel is an approximate great-circle distance, not a flight itinerary.
"""
from __future__ import annotations

import argparse
import json
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
ALIASES = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
REVERSE = {v: k for k, v in ALIASES.items()}

# Current NBA arena coordinates; great-circle distances are approximations,
# not flight itineraries or actual miles traveled.
ARENA_COORDS = {
    "ATL": (33.7573, -84.3963), "BOS": (42.3662, -71.0621),
    "BKN": (40.6826, -73.9754), "CHA": (35.2251, -80.8392),
    "CHI": (41.8807, -87.6742), "CLE": (41.4965, -81.6882),
    "DAL": (32.7905, -96.8104), "DEN": (39.7487, -105.0077),
    "DET": (42.3411, -83.0552), "GS": (37.7680, -122.3877),
    "HOU": (29.7508, -95.3621), "IND": (39.7640, -86.1555),
    "LAC": (33.9438, -118.3422), "LAL": (34.0430, -118.2673),
    "MEM": (35.1382, -90.0506), "MIA": (25.7814, -80.1870),
    "MIL": (43.0451, -87.9172), "MIN": (44.9795, -93.2760),
    "NO": (29.9490, -90.0821), "NY": (40.7505, -73.9934),
    "ORL": (28.5392, -81.3839), "OKC": (35.4634, -97.5151),
    "PHI": (39.9012, -75.1710), "POR": (45.5316, -122.6668),
    "PHX": (33.4457, -112.0712), "SAC": (38.5802, -121.4997),
    "SA": (29.4271, -98.4375), "TOR": (43.6435, -79.3791),
    "UTAH": (40.7683, -111.9011), "WSH": (38.8981, -77.0209),
}


def _haversine_miles(origin, destination):
    from math import asin, cos, radians, sin, sqrt
    lat1, lon1 = map(radians, origin)
    lat2, lon2 = map(radians, destination)
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlon / 2) ** 2
    return 3958.7613 * 2 * asin(sqrt(min(1.0, a)))



def normalize_team(code: str) -> str:
    value = str(code).strip().upper()
    return ALIASES.get(value, value)

def _get_json(url: str, retries: int = 3, timeout: int = 20) -> dict[str, Any]:
    last_error = None
    for attempt in range(retries):
        try:
            # Do not spoof a browser user-agent; ESPN's public feed has blocked that in some environments.
            request = urllib.request.Request(url, headers={"Accept": "application/json"})
            with urllib.request.urlopen(request, timeout=timeout) as response:
                if response.status != 200:
                    raise RuntimeError(f"ESPN scoreboard returned HTTP {response.status}")
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict) or not isinstance(payload.get("events"), list):
                raise RuntimeError("ESPN scoreboard response has no events list")
            return payload
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, RuntimeError) as exc:
            last_error = exc
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"ESPN scoreboard request failed after {retries} attempts: {last_error}")

_SCOREBOARD_CACHE: dict[str, list[dict[str, Any]]] = {}
_SCOREBOARD_MONTH_CACHE: dict[str, list[dict[str, Any]]] = {}


def fetch_scoreboard(day: date, retries: int = 3, timeout: int = 20) -> list[dict[str, Any]]:
    """Fetch a scoreboard once per process/date; the full-slate runner reuses dates."""
    key = day.isoformat()
    if key not in _SCOREBOARD_CACHE:
        url = f"{BASE}?dates={day:%Y%m%d}"
        _SCOREBOARD_CACHE[key] = _get_json(url, retries=retries, timeout=timeout)["events"]
    return list(_SCOREBOARD_CACHE[key])

def fetch_scoreboard_month(day: date, retries: int = 3, timeout: int = 20) -> list[dict[str, Any]]:
    """Fallback schedule lookup using ESPN's documented YYYYMM scoreboard filter."""
    key = day.strftime("%Y%m")
    if key not in _SCOREBOARD_MONTH_CACHE:
        url = f"{BASE}?dates={key}&limit=500"
        _SCOREBOARD_MONTH_CACHE[key] = _get_json(url, retries=retries, timeout=timeout)["events"]
    return list(_SCOREBOARD_MONTH_CACHE[key])


def _event_local_day(event: dict[str, Any]) -> date | None:
    """Resolve the NBA schedule day in Eastern time, not the UTC date."""
    raw = event.get("date")
    try:
        start = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return start.astimezone(ZoneInfo("America/New_York")).date()
    except (AttributeError, ValueError):
        return None


def _event_row(event: dict[str, Any], scoreboard_day: date | None = None) -> dict[str, Any] | None:
    competitions = event.get("competitions") or []
    if not competitions:
        return None
    comp = competitions[0]
    competitors = comp.get("competitors") or []
    teams = {}
    for competitor in competitors:
        side = competitor.get("homeAway")
        team = competitor.get("team") or {}
        if side in ("home", "away") and team.get("abbreviation"):
            teams[side] = {
                "abbreviation": normalize_team(team["abbreviation"]),
                "name": team.get("displayName", team.get("name", team["abbreviation"])),
                "score": _number_or_none(competitor.get("score")),
            }
    if set(teams) != {"home", "away"}:
        return None
    status = (comp.get("status") or event.get("status") or {}).get("type") or {}
    start = comp.get("date") or event.get("date")
    try:
        start_dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    venue = comp.get("venue") or {}
    return {
        "event_id": str(event.get("id", "")),
        # ESPN scoreboard's requested calendar day is the league schedule day;
        # the UTC start timestamp can fall on the next date for late local games.
        "date": (scoreboard_day or start_dt.date()).isoformat(),
        "start_time": start_dt.astimezone(timezone.utc).isoformat(),
        "home": teams["home"],
        "away": teams["away"],
        "status": status.get("state", "unknown"),
        "completed": bool(status.get("completed", False)),
        "venue": venue.get("fullName"),
        "venue_city": (venue.get("address") or {}).get("city"),
        "neutral_site": bool(comp.get("neutralSite", False)),
        "source": "ESPN public NBA scoreboard",
    }

def _number_or_none(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None

def build_context(home: str, away: str, game_date: date, lookback_days: int = 10) -> dict[str, Any]:
    home_code, away_code = normalize_team(home), normalize_team(away)
    if home_code == away_code:
        raise ValueError("Home and away teams must differ")
    if not 1 <= lookback_days <= 30:
        raise ValueError("lookback_days must be between 1 and 30")

    events: list[dict[str, Any]] = []
    # Fetch each calendar day separately to avoid relying on undocumented range semantics.
    for offset in range(lookback_days, -1, -1):
        day = game_date - timedelta(days=offset)
        if offset != lookback_days:
            time.sleep(0.25)
        events.extend(_event_row(event, day) for event in fetch_scoreboard(day))
    events = [row for row in events if row]
    candidates = [
        row for row in events
        if row["date"] == game_date.isoformat()
        and row["home"]["abbreviation"] == home_code
        and row["away"]["abbreviation"] == away_code
    ]
    # ESPN's daily scoreboard can omit a future event even when the month
    # schedule contains it. Retry once against the documented YYYYMM filter,
    # deriving the NBA game day in Eastern time before accepting a match.
    month_fallback_error = None
    if not candidates:
        try:
            month_events = fetch_scoreboard_month(game_date)
            month_rows = []
            for event in month_events:
                local_day = _event_local_day(event)
                if local_day == game_date:
                    row = _event_row(event, local_day)
                    if row:
                        month_rows.append(row)
            candidates = [
                row for row in month_rows
                if row["home"]["abbreviation"] == home_code
                and row["away"]["abbreviation"] == away_code
            ]
        except Exception as exc:
            month_fallback_error = str(exc)
    if len(candidates) != 1:
        detail = f"; monthly fallback failed: {month_fallback_error}" if month_fallback_error else "; monthly fallback also found no unique event"
        raise ValueError(
            f"Expected exactly one ESPN schedule event for {away_code} at {home_code} "
            f"on {game_date.isoformat()}, found {len(candidates)}{detail}"
        )
    target = candidates[0]
    result = {
        "event": target,
        "home_rest_days": None,
        "away_rest_days": None,
        "home_travel_miles": None,
        "away_travel_miles": None,
        "source": "ESPN public NBA scoreboard",
        "travel_distance_source": "Bookies.com NBA arena coordinate table; Haversine great-circle calculation",
        "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "warnings": [
            "ESPN scoreboard does not provide official injury/inactive status in this context.",
            "Travel miles are approximate great-circle arena-to-arena distances, not flight itineraries or actual miles traveled.",
        ],
    }
    for side, code in (("home", home_code), ("away", away_code)):
        previous = [
            row for row in events
            if row["completed"] and row["date"] < game_date.isoformat()
            and code in (row["home"]["abbreviation"], row["away"]["abbreviation"])
        ]
        if previous:
            last = max(previous, key=lambda row: (row["date"], row["start_time"]))
            last_day = date.fromisoformat(last["date"])
            result[f"{side}_rest_days"] = max(0, (game_date - last_day).days - 1)
            if not target.get("neutral_site") and not last.get("neutral_site"):
                previous_venue_code = last["home"]["abbreviation"]
                current_venue_code = target["home"]["abbreviation"]
                previous_coords = ARENA_COORDS.get(previous_venue_code)
                current_coords = ARENA_COORDS.get(current_venue_code)
                if previous_coords and current_coords:
                    result[f"{side}_travel_miles"] = round(_haversine_miles(previous_coords, current_coords), 1)
                else:
                    result["warnings"].append(f"Travel miles unavailable for {code}: arena coordinates missing.")
            else:
                result["warnings"].append(f"Travel miles unavailable for {code}: current or previous game is at a neutral site.")
        else:
            result["warnings"].append(f"No completed prior game found for {code} in the {lookback_days}-day lookback.")
    return result

def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch NBA matchup schedule and rest context from ESPN")
    parser.add_argument("--home", required=True)
    parser.add_argument("--away", required=True)
    parser.add_argument("--date", required=True, help="Game date YYYY-MM-DD")
    parser.add_argument("--lookback-days", type=int, default=10)
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    context = build_context(args.home, args.away, date.fromisoformat(args.date), args.lookback_days)
    rendered = json.dumps(context, indent=2)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)

if __name__ == "__main__":
    main()
