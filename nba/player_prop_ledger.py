"""Append pregame NBA player-prop forecasts to an immutable audit ledger.

Only projections with a priced or explicitly supplied line and a timestamp
strictly before the scheduled tip are archived. Provisional projections remain
marked ineligible; archiving is for later settlement and calibration, not approval.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FIELDS = [
    "forecast_id", "forecasted_at", "game_start_time", "game_date", "event_id",
    "home_team", "away_team", "team", "player_id", "player", "stat",
    "projection", "line", "over_probability", "under_probability",
    "over_odds", "under_odds", "sportsbook", "quote_at",
    "projected_minutes", "minutes_source", "projected_starter",
    "availability", "availability_confirmed", "bet_eligible",
    "workflow_run_id", "git_sha", "actual", "settled_at",
]


def _as_bool(value: Any) -> bool:
    """Parse explicit readiness flags without treating the string 'false' as true."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value == 1
    return str(value or "").strip().casefold() in {"true", "1", "yes"}


def _aware(value: Any, label: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None:
        raise ValueError(f"{label} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _scheduled_team_code(value: Any) -> str:
    """Read a canonical team code from the ESPN schedule event."""
    if isinstance(value, dict):
        value = value.get("abbreviation") or value.get("team") or ""
    aliases = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
    code = str(value or "").strip().upper()
    return aliases.get(code, code)

def build_rows(payload: dict[str, Any], readiness: dict[str, Any],
               run_id: str, git_sha: str) -> list[dict[str, Any]]:
    event = ((readiness.get("sources") or {}).get("schedule_rest") or {}).get("event") or {}
    game_start_raw = event.get("start_time")
    if not game_start_raw:
        raise ValueError("readiness report is missing the scheduled game start time")
    game_start = _aware(game_start_raw, "game_start_time")
    forecasted_at = _aware(payload.get("retrieved_at"), "player-projection retrieved_at")
    if forecasted_at >= game_start:
        raise ValueError("refusing to archive player props generated at or after game start")
    event_id = str(event.get("event_id") or "")
    home = _scheduled_team_code(payload.get("home"))
    away = _scheduled_team_code(payload.get("away"))
    scheduled_home = _scheduled_team_code(event.get("home"))
    scheduled_away = _scheduled_team_code(event.get("away"))
    if not event_id or not home or not away or home == away:
        raise ValueError("player-prop payload/readiness must identify one scheduled matchup")
    if not scheduled_home or not scheduled_away:
        raise ValueError("readiness event is missing scheduled home/away team identities")
    if (home, away) != (scheduled_home, scheduled_away):
        raise ValueError(
            "player-prop matchup does not match scheduled event: "
            f"payload {away} at {home}, schedule {scheduled_away} at {scheduled_home}"
        )

    rows: list[dict[str, Any]] = []
    for team, players in (payload.get("teams") or {}).items():
        team = _scheduled_team_code(team)
        if team not in {home, away}:
            raise ValueError(f"unexpected player team key in prop payload: {team}")
        for player in players or []:
            for stat, projection in (player.get("projections") or {}).items():
                if not isinstance(projection, dict):
                    continue
                line = projection.get("line")
                over_p = projection.get("over_probability")
                under_p = projection.get("under_probability")
                if line is None or over_p is None or under_p is None:
                    continue
                try:
                    line = float(line)
                    over_p = float(over_p)
                    under_p = float(under_p)
                    projection_mean = float(projection.get("mean"))
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ValueError(
                        f"invalid numeric {stat} projection for {player.get('player')}"
                    ) from exc
                if not all(math.isfinite(value) for value in
                           (line, over_p, under_p, projection_mean)):
                    raise ValueError(
                        f"non-finite {stat} projection or probability for {player.get('player')}"
                    )
                if not 0 <= over_p <= 100 or not 0 <= under_p <= 100:
                    raise ValueError(f"invalid {stat} probability for {player.get('player')}")
                market = projection.get("market") or {}
                player_id = str(player.get("player_id") or "")
                player_name = str(player.get("player") or "").strip()
                if not player_id or not player_name:
                    continue
                forecast_id = f"{run_id}:{event_id}:{team}:{player_id}:{stat.lower()}"
                rows.append({
                    "forecast_id": forecast_id,
                    "forecasted_at": forecasted_at.isoformat(),
                    "game_start_time": game_start.isoformat(),
                    "game_date": str(payload.get("game_date") or event.get("date") or ""),
                    "event_id": event_id,
                    "home_team": home, "away_team": away, "team": team,
                    "player_id": player_id, "player": player_name,
                    "stat": stat.lower(), "projection": projection_mean,
                    "line": line, "over_probability": over_p,
                    "under_probability": under_p,
                    "over_odds": market.get("over_odds"),
                    "under_odds": market.get("under_odds"),
                    "sportsbook": market.get("book") or market.get("source") or "",
                    "quote_at": market.get("quoted_at") or market.get("checked_at_utc") or "",
                    "projected_minutes": player.get("projected_minutes"),
                    "minutes_source": player.get("minutes_source") or "unknown",
                    "projected_starter": player.get("projected_starter"),
                    "availability": player.get("availability") or "unknown",
                    "availability_confirmed": _as_bool(player.get("availability_confirmed")),
                    "bet_eligible": _as_bool(player.get("bet_eligible")),
                    "workflow_run_id": str(run_id), "git_sha": str(git_sha),
                    "actual": "", "settled_at": "",
                })
    return rows


def append_rows(rows: list[dict[str, Any]], ledger_path: str) -> dict[str, Any]:
    path = Path(ledger_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing: set[str] = set()
    if path.exists() and path.stat().st_size:
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            if reader.fieldnames != FIELDS:
                raise ValueError("player-prop ledger schema mismatch; refusing to append")
            existing = {row.get("forecast_id", "") for row in reader}
    new_rows = [row for row in rows if row["forecast_id"] not in existing]
    write_header = not path.exists() or path.stat().st_size == 0
    with path.open("a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        if write_header:
            writer.writeheader()
        writer.writerows(new_rows)
    return {
        "status": "archived" if new_rows else "no_new_priced_props",
        "rows_added": len(new_rows), "duplicates_skipped": len(rows) - len(new_rows),
        "ledger": str(path),
    }


def archive(payload_path: str, readiness_path: str, ledger_path: str,
            run_id: str, git_sha: str) -> dict[str, Any]:
    payload = json.loads(Path(payload_path).read_text(encoding="utf-8"))
    readiness = json.loads(Path(readiness_path).read_text(encoding="utf-8"))
    rows = build_rows(payload, readiness, run_id, git_sha)
    result = append_rows(rows, ledger_path)
    result["candidate_rows"] = len(rows)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description="Archive pregame NBA player-prop projections")
    parser.add_argument("--payload", required=True)
    parser.add_argument("--readiness", required=True)
    parser.add_argument("--ledger", default="nba/ledger/player_props.csv")
    parser.add_argument("--run-id", default=os.getenv("GITHUB_RUN_ID", "local"))
    parser.add_argument("--git-sha", default=os.getenv("GITHUB_SHA", "unknown"))
    args = parser.parse_args()
    print(json.dumps(archive(args.payload, args.readiness, args.ledger,
                             args.run_id, args.git_sha), indent=2))


if __name__ == "__main__":
    main()
