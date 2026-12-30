"""Fetch and parse the NBA's official daily injury-report PDF.

The report is authoritative for the league's submitted participation designations.
It does not establish starters, expected minutes, or the point impact of an absence.
"""
from __future__ import annotations

import argparse
import io
import json
import re
import urllib.error
import urllib.request
from datetime import date, datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from pypdf import PdfReader

BASE = "https://official.nba.com/nba-injury-report-{season_slug}-season"
PDF_HOST = "https://ak-static.cms.nba.com"
TEAM_NAMES = {
    "Atlanta Hawks": "ATL", "Boston Celtics": "BOS", "Brooklyn Nets": "BKN",
    "Charlotte Hornets": "CHA", "Chicago Bulls": "CHI", "Cleveland Cavaliers": "CLE",
    "Dallas Mavericks": "DAL", "Denver Nuggets": "DEN", "Detroit Pistons": "DET",
    "Golden State Warriors": "GS", "Houston Rockets": "HOU", "Indiana Pacers": "IND",
    "LA Clippers": "LAC", "Los Angeles Clippers": "LAC", "Los Angeles Lakers": "LAL",
    "Memphis Grizzlies": "MEM", "Miami Heat": "MIA", "Milwaukee Bucks": "MIL",
    "Minnesota Timberwolves": "MIN", "New Orleans Pelicans": "NO",
    "New York Knicks": "NY", "Oklahoma City Thunder": "OKC", "Orlando Magic": "ORL",
    "Philadelphia 76ers": "PHI", "Phoenix Suns": "PHX", "Portland Trail Blazers": "POR",
    "Sacramento Kings": "SAC", "San Antonio Spurs": "SA", "Toronto Raptors": "TOR",
    "Utah Jazz": "UTAH", "Washington Wizards": "WSH",
}
TEAM_NAMES_SORTED = sorted(TEAM_NAMES, key=len, reverse=True)
PLAYER_ROW = re.compile(
    r"^(?P<last>[^,]+),\s*(?P<first>.+?)\s+"
    r"(?P<status>Available|Out|Questionable|Doubtful|Probable)\b"
    r"(?:\s+(?P<reason>.*))?$", re.IGNORECASE
)
REPORT_LINK = re.compile(r"Injury-Report_(\d{4}-\d{2}-\d{2})_(\d{1,2})_(\d{2})(AM|PM)\.pdf", re.I)
GAME_HEADER = re.compile(
    r"^(?P<date>\d{1,2}/\d{1,2}/\d{4})\s+\d{1,2}:\d{2}\s+\(ET\)\s+"
    r"(?P<matchup>[A-Z]{2,4}@[A-Z]{2,4})\s*(?P<rest>.*)$"
)
# Later game sections in the NBA's compact PDF omit the repeated date/time.
MATCHUP_ONLY_HEADER = re.compile(
    r"^(?P<matchup>[A-Z]{2,4}@[A-Z]{2,4})\s+(?P<rest>.*)$"
)
TEAM_CODE_ALIASES = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}

class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.hrefs: list[str] = []
    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            href = dict(attrs).get("href")
            if href:
                self.hrefs.append(href)

def _get(url: str, timeout: int = 30) -> bytes:
    request = urllib.request.Request(url, headers={"Accept": "text/html,application/pdf,*/*", "User-Agent": "Mozilla/5.0 (compatible; DougsEliteNBASimulator/1.0)", "Referer": "https://www.nba.com/", "Accept-Language": "en-US,en;q=0.9"})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            if response.status != 200:
                raise RuntimeError(f"NBA injury report source returned HTTP {response.status}")
            return response.read()
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"NBA official injury report request failed: {exc}") from exc

def latest_report_url(game_date: date, season: int = 2027) -> str:
    season_slug = f"{season-1}-{str(season)[-2:]}"
    page_url = BASE.format(season_slug=season_slug)
    html = _get(page_url).decode("utf-8", errors="replace")
    links = _Links()
    links.feed(html)
    choices = []
    for href in links.hrefs:
        match = REPORT_LINK.search(href)
        if not match:
            continue
        report_day = date.fromisoformat(match.group(1))
        if report_day > game_date or (game_date - report_day).days > 1:
            continue
        hour = int(match.group(2))
        minute = int(match.group(3))
        suffix = match.group(4).upper()
        hour = hour % 12 + (12 if suffix == "PM" else 0)
        report_time = datetime.combine(report_day, datetime.min.time()).replace(
            hour=hour, minute=minute, tzinfo=timezone.utc
        )
        url = href if href.startswith("http") else PDF_HOST + href
        choices.append((report_time, url))
    if not choices:
        raise RuntimeError(
            f"No NBA official injury-report PDF found for {game_date.isoformat()} "
            "or the preceding day. Do not substitute stale designations."
        )
    return max(choices, key=lambda item: item[0])[1]

def parse_report_text(
    text: str, teams: set[str] | None = None, game_date: date | None = None
) -> dict[str, Any]:
    """Parse only the requested matchup's section of the league-wide PDF.

    The official PDF contains many games on one report. Filtering only by team
    abbreviation can accidentally import that team's previous-game injuries
    into tomorrow's matchup. Track each date/matchup header and ignore every
    other game's team sections.
    """
    rows: list[dict[str, str]] = []
    team_submission: dict[str, str] = {}
    current_team = None
    target_teams = {TEAM_CODE_ALIASES.get(code.upper(), code.upper()) for code in teams} if teams is not None else None
    current_game_matches = game_date is None
    current_report_day: date | None = None
    target_game_found = False

    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line or line.startswith(("Injury Report:", "Page ")):
            continue

        header = GAME_HEADER.match(line)
        # PDF text extraction may prefix a compact matchup with a time or page
        # layout whitespace, so detect matchup tokens anywhere in the line.
        matchup_token = re.search(r"(?<![A-Z])([A-Z]{2,4}@[A-Z]{2,4})(?![A-Z])", line)
        if header:
            current_report_day = datetime.strptime(header.group("date"), "%m/%d/%Y").date()
            matchup_value = header.group("matchup")
            remainder = header.group("rest").strip()
        elif matchup_token:
            date_token = re.search(r"\b(\d{1,2}/\d{1,2}/\d{4})\b", line)
            if date_token:
                current_report_day = datetime.strptime(date_token.group(1), "%m/%d/%Y").date()
            matchup_value = matchup_token.group(1)
            remainder = (line[:matchup_token.start()] + " " + line[matchup_token.end():]).strip()
        else:
            matchup_value = None
            remainder = ""
        if matchup_value:
            matchup_codes = [
                TEAM_CODE_ALIASES.get(code.upper(), code.upper())
                for code in matchup_value.split("@")
            ]
            current_game_matches = (
                game_date is None or current_report_day == game_date
            ) and (
                target_teams is None or set(matchup_codes) == target_teams
            )
            if current_game_matches and target_teams is not None:
                target_game_found = True
            current_team = None
            if not remainder:
                continue
            line = remainder

        if not current_game_matches:
            continue

        # Team names may share a PDF text line with the first player row.
        found_team = None
        remainder = line
        matches = [
            (line.find(team_name), team_name)
            for team_name in TEAM_NAMES_SORTED
            if line.find(team_name) >= 0
        ]
        if matches:
            pos, team_name = min(matches, key=lambda item: (item[0], -len(item[1])))
            found_team = TEAM_NAMES[team_name]
            remainder = line[pos + len(team_name):].strip()

        if found_team:
            current_team = found_team
            if target_teams is not None and current_team not in target_teams:
                current_team = None
                continue
            # A team heading in the requested game is evidence of a submission;
            # the explicit not-submitted marker overrides it.
            team_submission.setdefault(found_team, "SUBMITTED")
            if remainder.upper() == "NOT YET SUBMITTED":
                team_submission[found_team] = "NOT YET SUBMITTED"
                continue
            if not remainder:
                continue
            line = remainder
        if current_team is None:
            continue
        if line.upper() == "NOT YET SUBMITTED":
            team_submission[current_team] = "NOT YET SUBMITTED"
            continue
        match = PLAYER_ROW.match(line)
        if match:
            player = f"{match.group('first').strip()} {match.group('last').strip()}"
            rows.append({
                "team": current_team, "player": player,
                "status": match.group("status").title(),
                "reason": (match.group("reason") or "").strip(),
            })
    # The official PDF uses two side-by-side game columns. Text extraction can
    # interleave the second team's heading with another game's header, which
    # resets the linear parser state. Recover target-game submission markers
    # from the final occurrence of each requested team name after its exact
    # matchup header; this never promotes an unsubmitted team to available.
    if game_date is not None and target_teams is not None:
        lines = [re.sub(r"\s+", " ", raw).strip() for raw in text.splitlines()]
        target_header_index = None
        for index, candidate in enumerate(lines):
            header = GAME_HEADER.match(candidate)
            if not header:
                continue
            report_day = datetime.strptime(header.group("date"), "%m/%d/%Y").date()
            codes = {
                TEAM_CODE_ALIASES.get(code.upper(), code.upper())
                for code in header.group("matchup").split("@")
            }
            if report_day == game_date and codes == target_teams:
                target_header_index = index
                break
        if target_header_index is not None:
            for team_name in TEAM_NAMES_SORTED:
                code = TEAM_NAMES[team_name]
                if code not in target_teams:
                    continue
                occurrences = [
                    index for index in range(target_header_index, len(lines))
                    if team_name in lines[index]
                ]
                if not occurrences:
                    continue
                # PDF text extraction can interleave the two visual columns and
                # attach unrelated players to the wrong team. An explicit
                # NOT YET SUBMITTED marker near the requested team's heading is
                # authoritative and must override any stray inferred rows.
                explicit_not_submitted = any(
                    "NOT YET SUBMITTED" in " ".join(lines[index:index + 5]).upper()
                    for index in occurrences
                )
                if explicit_not_submitted:
                    team_submission[code] = "NOT YET SUBMITTED"
                elif code not in team_submission:
                    team_submission[code] = "SUBMITTED"

    # Never retain player rows for a target team without an explicit
    # SUBMITTED marker for this exact game.
    rows = [
        row for row in rows
        if team_submission.get(row["team"]) == "SUBMITTED"
    ]
    # In compact NBA PDFs, a matchup section is evidence that both teams'
    # rows were included. Teams with no reportable injuries have no player row;
    # explicit NOT YET SUBMITTED markers remain authoritative.
    if target_game_found and target_teams is not None:
        for code in target_teams:
            team_submission.setdefault(code, "SUBMITTED")
    return {"players": rows, "team_submission": team_submission, "target_game_found": target_game_found}


def _text_parse_signature(parsed: dict[str, Any]) -> tuple[tuple[str, str, str], ...]:
    """Stable signature for comparing independent PDF text extractors."""
    return tuple(sorted({
        (
            str(row.get("team", "")).upper(),
            re.sub(r"[^a-z0-9]+", " ", str(row.get("player", "")).casefold()).strip(),
            str(row.get("status", "")).strip().casefold(),
        )
        for row in parsed.get("players", [])
    }))


def _verified_text_consensus(
    candidates: list[tuple[str, str, dict[str, Any]]],
    target_teams: set[str],
) -> dict[str, Any] | None:
    """Accept text-derived rows only when two PDF engines agree exactly."""
    target = {TEAM_CODE_ALIASES.get(code.upper(), code.upper()) for code in target_teams}
    by_signature: dict[tuple[tuple[str, str, str, str], ...], list[tuple[str, str, dict[str, Any]]]] = {}
    for engine, raw_text, parsed in candidates:
        if not parsed.get("target_game_found"):
            continue
        submissions = parsed.get("team_submission", {})
        if any(submissions.get(team) != "SUBMITTED" for team in target):
            continue
        text_folded = raw_text.casefold()
        headings_present = all(
            any(re.search(rf"(?<![a-z]){re.escape(name.casefold())}(?![a-z])", text_folded)
                for name, team_code in TEAM_NAMES.items() if team_code == code)
            for code in target
        )
        if not headings_present:
            continue
        rows = [
            row for row in parsed.get("players", [])
            if str(row.get("team", "")).upper() in target
            and submissions.get(str(row.get("team", "")).upper()) == "SUBMITTED"
        ]
        if not rows:
            continue
        normalized = dict(parsed)
        normalized["players"] = rows
        signature = _text_parse_signature(normalized)
        if signature:
            by_signature.setdefault(signature, []).append((engine, raw_text, normalized))

    for matches in by_signature.values():
        engines = {match[0].split("_", 1)[0] for match in matches}
        if len(engines) < 2:
            continue
        selected = max(matches, key=lambda item: (len(item[2].get("players", [])), item[0]))[2]
        selected["explicit_team_rows_verified"] = True
        selected["text_extractor_consensus"] = sorted(engines)
        return selected
    return None

def parse_report_tables(tables: list[list[list[Any]]], teams: set[str], game_date: date) -> dict[str, Any]:
    """Parse official NBA PDF tables, including split headers and merged team cells.

    The NBA report is frequently extracted as separate table fragments. Header
    labels may span multiple rows, and a merged team heading may appear in the
    Player column. Only exact team names/codes are accepted; unknown nonblank
    team cells clear the current team so a player's row cannot inherit a
    potentially incorrect team.
    """
    target = {TEAM_CODE_ALIASES.get(code.upper(), code.upper()) for code in teams}
    known_codes = set(TEAM_NAMES.values())
    known_names = {name.casefold(): code for name, code in TEAM_NAMES.items()}
    rows: list[dict[str, str]] = []
    submissions: dict[str, str] = {}
    current_date: date | None = None
    current_matchup: set[str] | None = None
    current_team: str | None = None
    explicit_team_rows: set[str] = set()
    target_game_found = False

    def clean(value: Any) -> str:
        return re.sub(r"\s+", " ", str(value or "")).strip()

    def parse_day(value: str) -> date | None:
        match = re.search(r"\b(\d{1,2}/\d{1,2}/\d{4}|\d{4}-\d{2}-\d{2})\b", value)
        if not match:
            return None
        for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
            try:
                return datetime.strptime(match.group(1), fmt).date()
            except ValueError:
                pass
        return None

    def header_map(cells: list[str]) -> dict[str, int]:
        result: dict[str, int] = {}
        for idx, value in enumerate(cells):
            token = value.casefold().strip()
            if token in {"date", "game date", "game_date", "report date"} or token.startswith("game date"):
                result["date"] = idx
            elif "matchup" in token or token == "game":
                result["matchup"] = idx
            elif token == "team" or token.startswith("team "):
                result["team"] = idx
            elif "player" in token or token in {"athlete", "player name"}:
                result["player"] = idx
            elif "status" in token or "designation" in token:
                result["status"] = idx
            elif "reason" in token or "injury" in token or "illness" in token:
                result["reason"] = idx
        return result

    for table in tables:
        header: dict[str, int] | None = None
        pending_headers: list[list[str]] = []
        for raw_row in table or []:
            cells = [clean(cell) for cell in (raw_row or [])]
            if not any(cells):
                continue

            # Header labels occasionally wrap onto a second extracted row.
            pending_headers.append(cells)
            pending_headers = pending_headers[-3:]
            width = max((len(row) for row in pending_headers), default=0)
            combined = [
                " ".join(row[idx] for row in pending_headers if idx < len(row) and row[idx])
                for idx in range(width)
            ]
            candidate_header = header_map(combined)
            if {"matchup", "team", "player", "status"}.issubset(candidate_header):
                header = candidate_header
                pending_headers = []
                if "date" not in header and current_date is None:
                    current_date = game_date
                continue

            if header is None:
                continue

            def cell(key: str) -> str:
                idx = header.get(key, -1)
                return cells[idx] if 0 <= idx < len(cells) else ""

            day_value = parse_day(cell("date"))
            if day_value:
                current_date = day_value

            matchup_value = re.sub(r"\s+", "", cell("matchup").upper())
            matchup_match = re.search(r"([A-Z]{2,4})@([A-Z]{2,4})", matchup_value)
            if matchup_match:
                codes = {
                    TEAM_CODE_ALIASES.get(matchup_match.group(1), matchup_match.group(1)),
                    TEAM_CODE_ALIASES.get(matchup_match.group(2), matchup_match.group(2)),
                }
                current_matchup = codes
                current_team = None
                if current_date == game_date and codes == target:
                    target_game_found = True

            team_value = cell("team")
            if not team_value or team_value in {"—", "-", "–"}:
                # Colspan team headings are sometimes emitted in another cell.
                team_value = next(
                    (value for value in cells
                     if value.casefold() in known_names
                     or value.upper() in TEAM_CODE_ALIASES
                     or value.upper() in known_codes),
                    "",
                )

            if team_value and team_value not in {"—", "-", "–"}:
                resolved = known_names.get(team_value.casefold())
                if resolved is None:
                    code = TEAM_CODE_ALIASES.get(team_value.upper(), team_value.upper())
                    resolved = code if code in known_codes else None
                current_team = resolved
                if current_date == game_date and current_matchup == target and current_team in target:
                    explicit_team_rows.add(current_team)
                    submissions.setdefault(current_team, "SUBMITTED")

            if current_date != game_date or current_matchup != target:
                continue

            joined = " ".join(cells).upper()
            if "NOT YET SUBMITTED" in joined:
                if current_team in target:
                    submissions[current_team] = "NOT YET SUBMITTED"
                continue

            player_value = cell("player")
            status_value = cell("status")
            reason_value = cell("reason")
            if not player_value or player_value in {"—", "-", "–"} or not status_value:
                continue
            status_match = re.match(
                r"^(Available|Out|Questionable|Doubtful|Probable)\b",
                status_value,
                re.I,
            )
            if not status_match or current_team not in target:
                continue

            name_parts = player_value.split(",", 1)
            player = (
                name_parts[1].strip() + " " + name_parts[0].strip()
                if len(name_parts) == 2 else player_value
            )
            rows.append({
                "team": current_team,
                "player": player,
                "status": status_match.group(1).title(),
                "reason": reason_value,
            })

    if target_game_found:
        for code in target:
            submissions.setdefault(code, "SUBMITTED")

    rows = [
        row for row in rows
        if submissions.get(row["team"]) == "SUBMITTED"
    ]
    # The same page can be extracted under several pdfplumber table strategies.
    unique_rows = {
        (row["team"], row["player"].casefold(), row["status"], row["reason"].casefold()): row
        for row in rows
    }
    return {
        "players": list(unique_rows.values()),
        "team_submission": submissions,
        "target_game_found": target_game_found,
        "explicit_team_rows_verified": target_game_found and explicit_team_rows == target,
    }


def _tables_contain_target_game(tables: list[list[list[Any]]], teams: set[str], game_date: date) -> bool:
    """Detect the requested date/matchup in extracted table cells, even if row parsing failed.

    This is a fail-closed guard: if structured cells show the target game but the
    table parser cannot preserve Team/Player associations, do not replace them
    with linear PDF text, which can interleave the NBA report's side-by-side columns.
    """
    target = {TEAM_CODE_ALIASES.get(code.upper(), code.upper()) for code in teams}
    matchup_tokens = {
        "@".join(sorted(target)),
        "@".join(sorted(target, reverse=True)),
    }
    date_token = game_date.strftime("%m/%d/%Y")
    values = [
        re.sub(r"\s+", " ", str(cell or "")).strip()
        for table in tables for row in (table or []) for cell in (row or [])
    ]
    joined = " ".join(values).upper().replace(" ", "")
    return date_token in joined and any(token in joined for token in matchup_tokens)


def _espn_injury_fallback(game_date: date, target_teams: set[str]) -> dict[str, Any]:
    """Parse ESPN's public injury endpoint in both flat and team-grouped shapes.

    ESPN has returned a top-level list of team objects whose injuries/athletes
    are nested under each team, as well as flat player-level rows. Supporting
    both shapes prevents the old parser from silently returning zero injuries.
    This feed remains third-party and never upgrades availability to confirmed.
    """
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
    payload = json.loads(_get(url).decode("utf-8", errors="replace"))
    entries = payload.get("injuries")
    if not isinstance(entries, list):
        raise RuntimeError("ESPN injury feed returned no recognizable injuries array")
    aliases = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}

    def team_code(value: Any) -> str:
        if isinstance(value, dict):
            value = value.get("abbreviation") or value.get("shortDisplayName") or value.get("name") or ""
        code = str(value or "").strip().upper()
        return aliases.get(code, code)

    def text_value(value: Any) -> str:
        if isinstance(value, dict):
            for key in ("displayName", "name", "description", "shortName", "abbreviation", "value"):
                if value.get(key) not in (None, ""):
                    return text_value(value[key])
            return ""
        if isinstance(value, list):
            return next((text_value(item) for item in value if text_value(item)), "")
        return str(value or "").strip()

    def normalize_status(value: Any) -> str:
        raw = text_value(value)
        folded = raw.casefold()
        if "out" in folded:
            return "Out"
        if "doubt" in folded:
            return "Doubtful"
        if "question" in folded or "day-to-day" in folded or folded in {"gtd", "game time decision"}:
            return "Questionable"
        if "probab" in folded:
            return "Probable"
        if "avail" in folded or "active" in folded or folded in {"healthy", "not injured"}:
            return "Available"
        return raw

    rows = []
    seen = set()
    for group in entries:
        if not isinstance(group, dict):
            continue
        inherited_team = team_code(group.get("team"))
        # Flat player rows have athlete at the top level. Team-grouped rows
        # hold player injury records in injuries, athletes, or players.
        player_entries = []
        if group.get("athlete") or group.get("player"):
            player_entries.append(group)
        for collection_key in ("injuries", "athletes", "players"):
            collection = group.get(collection_key)
            if isinstance(collection, list):
                player_entries.extend(item for item in collection if isinstance(item, dict))
        for item in player_entries:
            nested_injury = item.get("injury") if isinstance(item.get("injury"), dict) else {}
            athlete = item.get("athlete") or item.get("player") or nested_injury.get("athlete") or {}
            if isinstance(athlete, str):
                name = athlete
            elif isinstance(athlete, dict):
                name = athlete.get("displayName") or athlete.get("fullName") or athlete.get("name")
            else:
                name = None
            code = team_code(item.get("team")) or inherited_team
            if code not in target_teams or not name:
                continue
            status_value = (
                item.get("status") or item.get("availability") or item.get("statusType")
                or nested_injury.get("status") or nested_injury.get("availability")
                or item.get("type")
            )
            status = normalize_status(status_value)
            if not status:
                continue
            reason = (
                text_value(nested_injury.get("details"))
                or text_value(nested_injury.get("shortComment"))
                or text_value(item.get("details"))
                or text_value(item.get("shortComment"))
            )
            key = (code, re.sub(r"[^a-z0-9]+", " ", str(name).casefold()).strip(), status)
            if key in seen:
                continue
            seen.add(key)
            rows.append({"team": code, "player": str(name), "status": status, "reason": reason})
    return {
        "game_date": game_date.isoformat(), "teams": sorted(target_teams),
        "report_url": url, "retrieved_at": datetime.now(timezone.utc).isoformat(),
        "player_statuses": rows, "team_submission": {},
        "player_statuses_verified": False,
        "source": "ESPN public injury feed (third-party fallback; not the official NBA report)",
        "warnings": [
            "NBA official injury-report PDF was inaccessible; ESPN third-party injury feed used instead.",
            "ESPN injury feed may differ from the latest team-submitted NBA report; verify late changes.",
            "This feed does not confirm starters or minutes projections.",
            "Unknown statuses are not treated as Available.",
        ],
    }


def fetch_official_injuries(game_date: date, home: str, away: str, season: int = 2027) -> dict[str, Any]:
    aliases = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
    target_teams = {aliases.get(home.upper(), home.upper()), aliases.get(away.upper(), away.upper())}
    try:
        report_url = latest_report_url(game_date, season)
        pdf = _get(report_url)
        # Prefer structured table extraction; the NBA PDF is multi-column and
        # linear text extraction can scramble row associations.
        import pdfplumber
        extracted_tables = []
        table_modes = [
            ("default", {}),
            ("text_grid", {"vertical_strategy": "text", "horizontal_strategy": "text"}),
            ("lines_grid", {"vertical_strategy": "lines", "horizontal_strategy": "lines"}),
            ("text_lines", {"vertical_strategy": "text", "horizontal_strategy": "lines"}),
        ]
        try:
            with pdfplumber.open(io.BytesIO(pdf)) as document:
                best_table_score = (-1, -1)
                parsed = {"players": [], "team_submission": {}, "target_game_found": False}
                extraction_mode = "pdfplumber_no_matching_table"
                for mode_name, settings in table_modes:
                    candidate_tables = []
                    for page in document.pages:
                        candidate_tables.extend(page.extract_tables(table_settings=settings) or [])
                    extracted_tables.extend(candidate_tables)
                    candidate = parse_report_tables(candidate_tables, target_teams, game_date)
                    score = (
                        len(candidate.get("team_submission", {})),
                        len(candidate.get("players", [])),
                    )
                    if candidate.get("target_game_found") and score > best_table_score:
                        parsed = candidate
                        extraction_mode = "pdfplumber_" + mode_name
                        best_table_score = score
                if best_table_score == (-1, -1):
                    parsed = parse_report_tables(extracted_tables, target_teams, game_date)
                    extraction_mode = "pdfplumber_multi_settings"
        except Exception:
            # Preserve independent text extraction if the PDF table detector
            # cannot handle the NBA report's multi-column layout.
            parsed = {"players": [], "team_submission": {}, "target_game_found": False}
            extraction_mode = "pdfplumber_unavailable"
        # Structured PDF table rows preserve the explicit Team column. If the
        # requested matchup and both team submissions were found, do not replace
        # those rows with linear text extraction: NBA's side-by-side PDF layout
        # can interleave players from adjacent games and attach them to the wrong team.
        structured_matchup_complete = (
            parsed.get("target_game_found")
            and parsed.get("explicit_team_rows_verified") is True
            and len(parsed.get("team_submission", {})) == len(target_teams)
        )
        player_statuses_verified = bool(structured_matchup_complete)
        if not structured_matchup_complete:
            # The official PDF is laid out in side-by-side game columns. Some
            # pdfplumber table strategies find the matchup but lose Team/Player
            # associations. Accept text rows only when independent PDF engines
            # agree exactly; data_hub and player_props still cross-check every
            # resulting player/team assignment against the current roster.
            text_candidates: list[tuple[str, str, dict[str, Any]]] = []
            try:
                reader = PdfReader(io.BytesIO(pdf))
                pypdf_text = "\n".join(
                    (page.extract_text(extraction_mode="layout") or "")
                    for page in reader.pages
                )
                pypdf_parsed = parse_report_text(pypdf_text, target_teams, game_date)
                text_candidates.append(("pypdf_layout", pypdf_text, pypdf_parsed))
            except Exception:
                pass
            try:
                with pdfplumber.open(io.BytesIO(pdf)) as document:
                    pdfplumber_text = "\n".join(
                        page.extract_text(layout=True) or "" for page in document.pages
                    )
                pdfplumber_parsed = parse_report_text(pdfplumber_text, target_teams, game_date)
                text_candidates.append(("pdfplumber_layout", pdfplumber_text, pdfplumber_parsed))
            except Exception:
                pass
            consensus = _verified_text_consensus(text_candidates, target_teams)
            if consensus is not None:
                parsed = consensus
                player_statuses_verified = True
                extraction_mode = "independent_text_extractor_consensus"
            else:
                # No consensus means no trusted player statuses. Keep
                # submission context for diagnostics, but do not infer that
                # unparsed players are available.
                fallback = max(
                    (candidate[2] for candidate in text_candidates),
                    key=lambda item: (len(item.get("team_submission", {})), len(item.get("players", []))),
                    default={"players": [], "team_submission": {}, "target_game_found": False},
                )
                parsed = {
                    "players": [],
                    "team_submission": fallback.get("team_submission", {}),
                    "target_game_found": bool(
                        fallback.get("target_game_found")
                        or _tables_contain_target_game(extracted_tables, target_teams, game_date)
                    ),
                }
                extraction_mode = "text_extractor_consensus_failed"
        if not parsed.get("target_game_found") and not parsed["players"] and len(parsed["team_submission"]) != len(target_teams):
            raise RuntimeError(
                "Official injury report downloaded but table and text extraction could not "
                f"identify the requested matchup {sorted(target_teams)} on {game_date.isoformat()}"
            )
        return {
            "game_date": game_date.isoformat(), "teams": sorted(target_teams),
            "report_url": report_url, "retrieved_at": datetime.now(timezone.utc).isoformat(),
            "player_statuses": parsed["players"], "team_submission": parsed["team_submission"],
            "player_statuses_verified": player_statuses_verified,
            "source": "NBA official injury report",
            "pdf_text_extraction": extraction_mode,
            "warnings": [
                *(["Official PDF player rows were withheld because structured Team/Player columns could not be verified; do not infer availability from text layout."] if not player_statuses_verified else []),
                "Questionable and Doubtful players are not treated as confirmed active.",
                "This report does not confirm starters or minutes projections.",
                "Team point adjustments are not inferred from status labels; player impact must be modeled separately.",
            *(
                ["Structured PDF cells identified the requested game but Team/Player row associations could not be verified; player statuses were withheld rather than risk assigning an injury to the wrong team."]
                if extraction_mode == "structured_table_incomplete_fail_closed" else []
            ),
            ],
        }
    except (RuntimeError, OSError, ValueError, urllib.error.URLError) as official_error:
        try:
            fallback = _espn_injury_fallback(game_date, target_teams)
            fallback["warnings"].insert(0, f"Official NBA injury source unavailable: {official_error}")
            return fallback
        except Exception as fallback_error:
            raise RuntimeError(
                f"NBA official injury source unavailable ({official_error}); "
                f"ESPN fallback also failed ({fallback_error}). Injury status remains unknown."
            ) from fallback_error

def main():
    parser = argparse.ArgumentParser(description="Fetch the NBA official injury report for a matchup")
    parser.add_argument("--date", required=True)
    parser.add_argument("--home", required=True)
    parser.add_argument("--away", required=True)
    parser.add_argument("--season", type=int, default=2027)
    parser.add_argument("--output", default="")
    args = parser.parse_args()
    result = fetch_official_injuries(date.fromisoformat(args.date), args.home, args.away, args.season)
    rendered = json.dumps(result, indent=2)
    if args.output:
        Path(args.output).write_text(rendered + "\n", encoding="utf-8")
    print(rendered)

if __name__ == "__main__":
    main()
