"""Fetch public NBA player game logs and normalize them for historical features.

Source: xtheredshirtx/fanduel-player-data NBA CSV exports. The source states
that box-score stats are derived from public league box scores and is provided
for personal research. It is third-party data, not an official NBA feed.
No API key is used. The source has no venue flag; recent home/away is attached
only when independently verified against completed, non-neutral ESPN scoreboard events.
"""
from __future__ import annotations
import argparse, csv, io, json, re, urllib.request
from collections import defaultdict
from datetime import date, timedelta
import time
from pathlib import Path

RAW = "https://raw.githubusercontent.com/xtheredshirtx/fanduel-player-data/main/"
README = RAW + "NBA/README.md"
PATTERN = re.compile(r"NBA_players_game_log_(\d{4}-\d{2})_as_of_(\d{4}-\d{2}-\d{2})\.csv")
REQUIRED = {"Date","Player","Team","Opp","Points","Rebounds","Assists","Minutes"}
OPTIONAL_BOX = {"FGM":"fgm","FGA":"fga","3PM":"three_pm","3PA":"three_pa","FTA":"fta","Off Reb":"off_reb","Def Reb":"def_reb","Turnovers":"turnovers"}
OPTIONAL_PLAYER_BOX = {"Steals":"steals","Blocks":"blocks","Personal Fouls":"fouls"}
ALIASES = {"GSW":"GS","NOP":"NO","NYK":"NY","SAS":"SA","UTA":"UTAH","WAS":"WSH"}

def normalize_team(value):
    code=str(value or "").strip().upper()
    return ALIASES.get(code,code)

def _get(url, retries=5, timeout=45):
    """Fetch public data with bounded retries for transient upstream failures."""
    req=urllib.request.Request(url,headers={"User-Agent":"douglas-lamb-nba-historical-import/1.0","Accept":"text/plain"})
    last_error=None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req,timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            last_error=exc
            # Retry rate limits and transient server failures, not permanent 4xx errors.
            if exc.code not in (408,429,500,502,503,504) or attempt+1>=retries:
                raise
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last_error=exc
            if attempt+1>=retries:
                raise
        delay=min(30,2**attempt)
        print(f"Temporary historical-data fetch failure ({last_error}); retrying in {delay}s "
              f"(attempt {attempt+2}/{retries}).", flush=True)
        time.sleep(delay)
    raise RuntimeError(f"Historical-data fetch exhausted retries: {last_error}")

def discover_files():
    # Read the public README from raw.githubusercontent.com rather than the
    # GitHub REST API; this avoids unauthenticated API rate limits.
    readme=_get(README).decode("utf-8-sig")
    chosen={}
    for match in PATTERN.finditer(readme):
        season,stamp=match.groups()
        if season not in chosen or stamp>chosen[season][0]:
            filename=match.group(0)
            chosen[season]=(stamp,RAW+"NBA/csv/"+filename)
    if not chosen: raise RuntimeError("No NBA player game-log CSV exports were found in the public README.")
    return [{"season":s,"as_of":v[0],"url":v[1]} for s,v in sorted(chosen.items())]

def _venue_rows_for_day(day, events, event_parser):
    """Convert parsed completed, non-neutral events into team-side labels."""
    venue = {}
    for event in events:
        item = event_parser(event, day)
        if not item or not item.get("completed") or item.get("neutral_site"):
            continue
        home = normalize_team(item["home"]["abbreviation"])
        away = normalize_team(item["away"]["abbreviation"])
        venue[(day.isoformat(), home, away)] = {home: "true", away: "false"}
    return venue


def _fetch_venue_map(team_games, cutoff, lookback_days=120, scoreboard_fetcher=None, event_parser=None):
    """Use completed ESPN scoreboard events to verify recent home/away sides.

    Missing dates, neutral-site games and unmatched team pairs remain unknown.
    The venue lookup is optional because ESPN's scoreboard is an undocumented feed.
    """
    from nba.schedule import fetch_scoreboard, _event_row
    scoreboard_fetcher = scoreboard_fetcher or fetch_scoreboard
    event_parser = event_parser or _event_row
    lower = cutoff - timedelta(days=lookback_days)
    days = sorted({date.fromisoformat(row["game_date"]) for row in team_games
                   if lower <= date.fromisoformat(row["game_date"]) < cutoff})
    venue = {}
    failed = []
    for index, day in enumerate(days):
        try:
            events = scoreboard_fetcher(day, retries=1, timeout=8)
            venue.update(_venue_rows_for_day(day, events, event_parser))
        except (RuntimeError, OSError, ValueError) as exc:
            failed.append({"date": day.isoformat(), "error": str(exc)[:300]})
        if index + 1 < len(days):
            time.sleep(.20)
    return venue, {"status": "available" if venue else "unavailable",
                   "lookback_days": lookback_days, "dates_requested": len(days),
                   "dates_failed": failed, "verified_events": len(venue),
                   "source": "ESPN public NBA scoreboard",
                   "note": "Neutral-site, incomplete, failed and unmatched events are left without a venue label."}


def import_logs(output_dir="nba/data", as_of=None, min_player_games=1000, min_team_games=100, venue_splits=False):
    cutoff=date.fromisoformat(as_of) if as_of else date.today()
    out=Path(output_dir); out.mkdir(parents=True,exist_ok=True)
    player_path=out/"historical_player_games.csv"
    team_path=out/"historical_team_games.csv"
    source_files=discover_files()
    player_rows=[]
    seen={}
    for source in source_files:
        raw=_get(source["url"]).decode("utf-8-sig")
        reader=csv.DictReader(io.StringIO(raw))
        missing=REQUIRED-set(reader.fieldnames or [])
        if missing: raise ValueError(f"{source['url']} missing columns: {', '.join(sorted(missing))}")
        for line,row in enumerate(reader,2):
            try: game_date=date.fromisoformat(row["Date"][:10])
            except Exception: continue
            if game_date>=cutoff: continue
            name=(row.get("Player") or "").strip()
            team=normalize_team(row.get("Team"))
            opp=normalize_team(row.get("Opp"))
            if not name or not team or not opp or team==opp: continue
            try:
                values={k:float(row[k]) for k in ("Minutes","Points","Rebounds","Assists")}
            except (TypeError,ValueError): continue
            if any(v<0 for v in values.values()) or values["Minutes"]<=0 or values["Minutes"]>70: continue
            pid=(row.get("ID") or "").strip()
            identity=(game_date.isoformat(),pid or name.casefold(),team)
            record={"game_date":game_date.isoformat(),"player":name,"team":team,
                    "minutes":values["Minutes"],"points":values["Points"],
                    "rebounds":values["Rebounds"],"assists":values["Assists"]}
            for source_column, target_column in {**OPTIONAL_BOX, **OPTIONAL_PLAYER_BOX}.items():
                if source_column in (reader.fieldnames or []):
                    try:
                        record[target_column] = float(row[source_column])
                    except (TypeError, ValueError):
                        record[target_column] = None
                    if record[target_column] is not None and record[target_column] < 0:
                        raise ValueError(f"{source['url']}:{line}: negative box-score value for {source_column}")
            if all(record.get(key) is not None for key in ("fgm","fga","three_pm","three_pa")):
                if record["fgm"] > record["fga"] or record["three_pm"] > record["three_pa"] or record["three_pa"] > record["fga"]:
                    raise ValueError(f"{source['url']}:{line}: inconsistent field-goal box-score totals")
            if identity in seen:
                if seen[identity]!=record:
                    raise ValueError(f"Conflicting duplicate player-game row: {identity}")
                continue
            seen[identity]=record
            player_rows.append(record)
    # Derive team scores by summing player box-score points for each team-game.
    grouped=defaultdict(list)
    for row in player_rows:
        # Opponent is recovered from the matching source rows below.
        grouped[(row["game_date"],row["team"])].append(row)
    opponents={}
    # Re-read source exports to retain the team/opponent pairing per player-game.
    for source in source_files:
        reader=csv.DictReader(io.StringIO(_get(source["url"]).decode("utf-8-sig")))
        for row in reader:
            try: gd=date.fromisoformat(row["Date"][:10])
            except Exception: continue
            if gd>=cutoff: continue
            team=normalize_team(row.get("Team")); opp=normalize_team(row.get("Opp"))
            if team and opp and team!=opp: opponents[(gd.isoformat(),team)]=opp
    team_games=[]
    for (gd,team),rows in sorted(grouped.items()):
        opp=opponents.get((gd,team))
        if not opp or (gd,opp) not in grouped: continue
        opponent_rows = grouped[(gd,opp)]
        points_for = round(sum(r["points"] for r in rows),2)
        points_against = round(sum(r["points"] for r in opponent_rows),2)
        def box_totals(items):
            return {key: sum(float(row.get(key) or 0) for row in items)
                    for key in OPTIONAL_BOX.values()}
        own_box, opp_box = box_totals(rows), box_totals(opponent_rows)
        required_box_fields = tuple(OPTIONAL_BOX.values())
        box_complete = all(
            all(isinstance(row.get(field),(int,float)) for field in required_box_fields)
            for row in rows + opponent_rows
        )
        def safe_div(numerator, denominator):
            return numerator / denominator if denominator and denominator > 0 else None
        def advanced(box, opponent_box, pf, pa):
            fga, fta = box["fga"], box["fta"]
            possessions = fga - box["off_reb"] + box["turnovers"] + .44 * fta
            opp_possessions = (opponent_box["fga"] - opponent_box["off_reb"]
                               + opponent_box["turnovers"] + .44 * opponent_box["fta"])
            return {
                "possessions_est": possessions,
                "opp_possessions_est": opp_possessions,
                "pace_est": (possessions + opp_possessions) / 2 if possessions > 0 and opp_possessions > 0 else None,
                "off_rating": safe_div(pf * 100, possessions),
                "def_rating": safe_div(pa * 100, opp_possessions),
                "efg_pct": safe_div(box["fgm"] + .5 * box["three_pm"], fga),
                "tov_pct": safe_div(box["turnovers"], fga + .44 * fta + box["turnovers"]),
                "orb_pct": safe_div(box["off_reb"], box["off_reb"] + opponent_box["def_reb"]),
                "ft_rate": safe_div(fta, fga),
                "three_pa_rate": safe_div(box["three_pa"], fga),
                "fg3_pct": safe_div(box["three_pm"], box["three_pa"]),
                "opp_efg_pct": safe_div(opponent_box["fgm"] + .5 * opponent_box["three_pm"], opponent_box["fga"]),
                "opp_tov_pct": safe_div(opponent_box["turnovers"], opponent_box["fga"] + .44 * opponent_box["fta"] + opponent_box["turnovers"]),
                "opp_orb_pct": safe_div(opponent_box["off_reb"], opponent_box["off_reb"] + box["def_reb"]),
                "opp_ft_rate": safe_div(opponent_box["fta"], opponent_box["fga"]),
                "opp_three_pa_rate": safe_div(opponent_box["three_pa"], opponent_box["fga"]),
                "opp_fg3_pct": safe_div(opponent_box["three_pm"], opponent_box["three_pa"]),
            }
        advanced_metrics = (advanced(own_box, opp_box, points_for, points_against)
                           if box_complete else {key: None for key in (
                               "possessions_est","opp_possessions_est","pace_est","off_rating","def_rating",
                               "efg_pct","tov_pct","orb_pct","ft_rate","three_pa_rate","fg3_pct",
                               "opp_efg_pct","opp_tov_pct","opp_orb_pct","opp_ft_rate",
                               "opp_three_pa_rate","opp_fg3_pct")})
        team_games.append({"game_date":gd,"team":team,"opponent":opp,"is_home":"",
            "points_for":points_for,"points_against":points_against,**advanced_metrics})
    venue_map, venue_metadata = ({}, {"status":"disabled","verified_events":0})
    if venue_splits:
        venue_map, venue_metadata = _fetch_venue_map(team_games, cutoff)
        for row in team_games:
            key=(row["game_date"],row["team"],row["opponent"])
            reverse=(row["game_date"],row["opponent"],row["team"])
            row["is_home"] = (venue_map.get(key) or venue_map.get(reverse) or {}).get(row["team"], "")
    if len(player_rows)<min_player_games or len(team_games)<min_team_games:
        raise RuntimeError(f"Historical import failed quality floor: {len(player_rows)} player-games, {len(team_games)} team-games.")
    def write_csv(path,fields,rows):
        with path.open("w",newline="",encoding="utf-8") as f:
            writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader();writer.writerows(rows)
    player_fields=["game_date","player","team","minutes","points","rebounds","assists",*OPTIONAL_BOX.values(),*OPTIONAL_PLAYER_BOX.values()]
    team_fields=["game_date","team","opponent","is_home","points_for","points_against",
      "possessions_est","opp_possessions_est","pace_est","off_rating","def_rating","efg_pct","tov_pct",
      "orb_pct","ft_rate","three_pa_rate","fg3_pct","opp_efg_pct","opp_tov_pct","opp_orb_pct",
      "opp_ft_rate","opp_three_pa_rate","opp_fg3_pct"]
    write_csv(player_path,player_fields,player_rows)
    write_csv(team_path,team_fields,team_games)
    manifest={"status":"ready","source":"xtheredshirtx/fanduel-player-data NBA game-log CSV exports",
      "source_url":"https://github.com/xtheredshirtx/fanduel-player-data/tree/main/NBA/csv",
      "source_files":source_files,"imported_at":date.today().isoformat(),"as_of_exclusive":cutoff.isoformat(),
      "player_games":len(player_rows),"team_games":len(team_games),
      "home_away_splits":venue_metadata,
      "verified_venue_team_games":sum(bool(row.get("is_home")) for row in team_games),
      "advanced_box_score_metrics":"derived where the source supplies FGM/FGA/3PM/3PA/FTA/offensive rebounds/defensive rebounds/turnovers; possessions use FGA-ORB+TOV+0.44*FTA",
      "player_defensive_box_score_fields":"steals and blocks retained when present; they are descriptive box-score outcomes, not causal defensive impact estimates",
      "limitations":["Third-party public dataset; not an official NBA endpoint.",
        "Source is provided for personal research; review upstream terms before redistribution or commercial use.",
        "No sportsbook lines or odds are included; this cannot calculate historical line-hit rate, CLV, or ROI.",
        "Team totals are derived by summing player box-score points; games missing either team's player rows are omitted."]}
    (out/"historical_source_manifest.json").write_text(json.dumps(manifest,indent=2)+"\n",encoding="utf-8")
    return manifest

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output-dir",default="nba/data");p.add_argument("--as-of",default="");p.add_argument("--venue-splits",action="store_true",help="Verify recent home/away sides using completed ESPN scoreboard events")
    args=p.parse_args()
    result=import_logs(args.output_dir,args.as_of or None,venue_splits=args.venue_splits)
    print(json.dumps(result,indent=2))
if __name__=="__main__": main()
