"""Settle archived NBA player-prop forecasts from completed games and NBA Stats logs.

A missing player game-log row is not converted to zero: DNP/inactive/void cases
remain pending for manual review rather than contaminating calibration.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import tempfile
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from nba.player_prop_ledger import FIELDS
from nba.player_props import fetch_player_gamelog
from nba.schedule import fetch_scoreboard, normalize_team, _event_row


def _season_for(day: date) -> int:
    return day.year + 1 if day.month >= 10 else day.year


def _team_from_matchup(value: Any) -> str | None:
    text = str(value or "").strip().upper()
    match = re.match(r"^([A-Z]{2,4})\s+(?:VS\.?|@)\s+", text)
    return normalize_team(match.group(1)) if match else None


def _actual_for(row: dict[str, Any], stat: str) -> float:
    """Resolve every archived box-score market from the same verified game log."""
    direct = {
        "points": "points", "rebounds": "rebounds", "assists": "assists",
        "threes": "threes", "steals": "steals", "blocks": "blocks",
        "turnovers": "turnovers",
    }
    if stat in direct:
        value = row.get(direct[stat])
        if value is None:
            raise ValueError(f"player game log omitted required stat: {stat}")
        return float(value)
    components = {
        "pra": ("points", "rebounds", "assists"),
        "points_rebounds": ("points", "rebounds"),
        "points_assists": ("points", "assists"),
        "rebounds_assists": ("rebounds", "assists"),
        "blocks_steals": ("blocks", "steals"),
    }
    if stat in components:
        keys = components[stat]
        if any(row.get(key) is None for key in keys):
            raise ValueError(f"player game log omitted component stat for: {stat}")
        return sum(float(row[key]) for key in keys)
    raise ValueError(f"unsupported player-prop stat: {stat}")


def settle_player_prop_ledger(
    ledger_path: str,
    scoreboard_fetcher: Callable[[date], list[dict[str, Any]]] | None = None,
    player_log_fetcher: Callable[..., list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    scoreboard_fetcher = scoreboard_fetcher or fetch_scoreboard
    player_log_fetcher = player_log_fetcher or fetch_player_gamelog
    path = Path(ledger_path)
    if not path.exists():
        return {"status": "ledger_not_created_yet", "checked_events": 0,
                "settled": 0, "pending": 0, "errors": [], "ledger": str(path)}
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != FIELDS:
            raise ValueError("player-prop ledger schema mismatch; refusing to settle")
        rows = list(reader)

    pending = [row for row in rows if not row.get("settled_at")]
    by_day: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in pending:
        if row.get("game_date") and row.get("event_id"):
            by_day[row["game_date"]].append(row)

    completed_events: dict[str, dict[str, Any]] = {}
    checked_events = settled = 0
    errors: list[str] = []
    game_logs: dict[tuple[str, str], list[dict[str, Any]]] = {}

    for day_text, day_rows in by_day.items():
        try:
            day = date.fromisoformat(day_text)
            events = scoreboard_fetcher(day)
        except Exception as exc:
            errors.append(f"{day_text}: scoreboard unavailable: {exc}")
            continue
        normalized = [_event_row(event, day) for event in events]
        normalized = [event for event in normalized if event]
        event_ids = {str(event["event_id"]) for event in normalized}
        for event_id in {str(row["event_id"]) for row in day_rows}:
            matches = [event for event in normalized if str(event["event_id"]) == event_id]
            if len(matches) != 1:
                errors.append(f"{event_id}: expected one matching scoreboard event; found {len(matches)}")
                continue
            event = matches[0]
            checked_events += 1
            if not event["completed"]:
                continue
            completed_events[event_id] = event

        for forecast in day_rows:
            event = completed_events.get(str(forecast["event_id"]))
            if not event:
                continue
            home = normalize_team(forecast["home_team"])
            away = normalize_team(forecast["away_team"])
            if event["home"]["abbreviation"] != home or event["away"]["abbreviation"] != away:
                errors.append(
                    f"{forecast['forecast_id']}: scoreboard team mismatch; not settled"
                )
                continue
            cache_key = (str(forecast["player_id"]), day_text)
            if cache_key not in game_logs:
                try:
                    game_logs[cache_key] = player_log_fetcher(
                        str(forecast["player_id"]), _season_for(day),
                        day + timedelta(days=1),
                        provider="ESPN", team_code=str(forecast["team"])
                    )
                    time.sleep(0.15)
                except Exception as exc:
                    errors.append(f"{forecast['forecast_id']}: player game log unavailable: {exc}")
                    game_logs[cache_key] = []
            matches = [game for game in game_logs[cache_key]
                       if str(game.get("date")) == day_text]
            if len(matches) != 1:
                errors.append(
                    f"{forecast['forecast_id']}: no unique player game-log row; "
                    "possible DNP/inactive or provider delay, left pending"
                )
                continue
            game = matches[0]
            # ESPN rows are already scoreboard-validated against the requested
            # team in parse_gamelog; use that explicit team identity rather than
            # interpreting the opponent abbreviation as the player's own team.
            game_team = normalize_team(game.get("team")) if game.get("team") else _team_from_matchup(game.get("opponent"))
            if game_team != normalize_team(forecast["team"]):
                errors.append(
                    f"{forecast['forecast_id']}: player game-log team mismatch "
                    f"({game_team or 'unknown'} vs {forecast['team']}); not settled"
                )
                continue
            try:
                actual = _actual_for(game, str(forecast["stat"]).lower())
            except (KeyError, TypeError, ValueError) as exc:
                errors.append(f"{forecast['forecast_id']}: invalid box-score stat: {exc}")
                continue
            forecast["actual"] = str(actual)
            forecast["settled_at"] = datetime.now(timezone.utc).isoformat()
            settled += 1

    if settled:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(prefix=path.name, suffix=".tmp", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(rows)
            os.replace(temp_name, path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    return {
        "status": "updated" if settled else "no_completed_player_props",
        "checked_events": checked_events,
        "settled": settled,
        "pending": sum(not row.get("settled_at") for row in rows),
        "errors": errors,
        "ledger": str(path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Settle NBA player-prop forecasts from completed box scores")
    parser.add_argument("--ledger", default="nba/ledger/player_props.csv")
    args = parser.parse_args()
    print(json.dumps(settle_player_prop_ledger(args.ledger), indent=2))


if __name__ == "__main__":
    main()
