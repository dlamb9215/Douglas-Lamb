"""Free, offline NBA historical-edge engine.

Input CSVs are user-supplied/downloaded public game logs; no API key or network
request is required. No data is fabricated: missing files produce a clear
not-ready report. Historical features are shrunk toward zero and capped before
they can influence the team simulation.
"""
from __future__ import annotations
import argparse, csv, json, re
from collections import defaultdict
from datetime import date
from pathlib import Path
from statistics import mean, stdev

TEAM_FIELDS={"game_date","team","opponent","is_home","points_for","points_against"}
PLAYER_FIELDS={"game_date","player","team","minutes","points","rebounds","assists"}

def _name_key(value):
    tokens=re.findall(r"[a-z0-9]+",str(value).casefold())
    while tokens and tokens[-1] in {"jr","sr","ii","iii","iv"}: tokens.pop()
    return " ".join(tokens)

def _read(path, required):
    p=Path(path)
    if not p.exists(): return []
    with p.open(newline="",encoding="utf-8-sig") as f:
        reader=csv.DictReader(f)
        missing=required-set(reader.fieldnames or [])
        if missing: raise ValueError(f"{p}: missing columns: {', '.join(sorted(missing))}")
        rows=[]
        for n,row in enumerate(reader,2):
            try:
                date.fromisoformat(row["game_date"][:10])
                rows.append(row)
            except Exception as exc: raise ValueError(f"{p}:{n}: invalid game_date") from exc
    return rows

def _num(row,key):
    try: return float(row.get(key,""))
    except (TypeError,ValueError): return None

def build(team_csv="nba/data/historical_team_games.csv",
          player_csv="nba/data/historical_player_games.csv",
          output="nba/historical_edges.json", as_of=None):
    cutoff=date.fromisoformat(as_of) if as_of else date.today()
    team_rows=[r for r in _read(team_csv,TEAM_FIELDS) if date.fromisoformat(r["game_date"][:10]) < cutoff]
    player_rows=[r for r in _read(player_csv,PLAYER_FIELDS) if date.fromisoformat(r["game_date"][:10]) < cutoff]
    by_team=defaultdict(list)
    for r in team_rows:
        pf,pa=_num(r,"points_for"),_num(r,"points_against")
        if pf is None or pa is None: continue
        by_team[r["team"].strip().upper()].append({**r,"margin":pf-pa,"total":pf+pa})
    teams={}
    for code,rows in by_team.items():
        rows.sort(key=lambda x:x["game_date"],reverse=True)
        home=[r for r in rows if str(r["is_home"]).strip().lower() in {"1","true","yes","home"}]
        road=[r for r in rows if str(r["is_home"]).strip().lower() in {"0","false","no","away"}]
        recent=rows[:20]
        # Shrink small samples toward league-neutral zero; never extrapolate raw rates.
        def summary(items):
            n=len(items)
            if not n:return {"games":0,"win_pct":None,"avg_margin":None,"avg_points_for":None,"avg_points_against":None}
            wins=sum(1 for r in items if r["margin"]>0)
            shrink=n/(n+12)
            result = {"games":n,"win_pct":round((wins/n*.5+.5*(1-shrink))*100,2),
                    "avg_margin":round(mean(r["margin"] for r in items)*shrink,3),
                    "avg_points_for":round(mean(float(r["points_for"]) for r in items),2),
                    "avg_points_against":round(mean(float(r["points_against"]) for r in items),2)}
            for field in ("pace_est","off_rating","def_rating","efg_pct","tov_pct","orb_pct",
                          "ft_rate","three_pa_rate","fg3_pct","opp_efg_pct","opp_tov_pct",
                          "opp_orb_pct","opp_ft_rate","opp_three_pa_rate","opp_fg3_pct"):
                values=[_num(row,field) for row in items]
                values=[value for value in values if value is not None]
                result[field] = round(mean(values),4) if values else None
            result["advanced_metric_games"] = sum(_num(row,"pace_est") is not None for row in items)
            scores=[_num(row,"points_for") for row in items]
            scores=[value for value in scores if value is not None]
            result["score_sd"] = round(stdev(scores),3) if len(scores) >= 5 else None
            return result
        teams[code]={"all":summary(rows),"home":summary(home),"away":summary(road),
                     "last_20":summary(recent),"source_rows":len(rows)}
    by_player=defaultdict(list)
    for r in player_rows:
        vals={k:_num(r,k) for k in ("minutes","points","rebounds","assists")}
        if any(v is None for v in vals.values()): continue
        for optional in ("steals","blocks","turnovers","three_pm"):
            vals[optional]=_num(r,optional)
        by_player[(_name_key(r["player"]),r["team"].strip().upper())].append({**r,**vals})
    players={}
    for (name,team),rows in by_player.items():
        rows.sort(key=lambda x:x["game_date"],reverse=True)
        sample=rows[:20]
        def stat(k):
            vals=[x[k] for x in sample]
            return round(mean(vals),2) if vals else None
        players[f"{team}:{name}"]={"team":team,"player":sample[0]["player"],"games":len(sample),
            "last_10":{k:(round(mean(x[k] for x in sample[:10] if x.get(k) is not None),2) if any(x.get(k) is not None for x in sample[:10]) else None) for k in ("minutes","points","rebounds","assists","steals","blocks","turnovers","three_pm")},
            "last_20":{k:(stat(k) if k in ("minutes","points","rebounds","assists") else (round(mean(x[k] for x in sample if x.get(k) is not None),2) if any(x.get(k) is not None for x in sample) else None)) for k in ("minutes","points","rebounds","assists","steals","blocks","turnovers","three_pm")},
            "sample_dates":[x["game_date"] for x in sample],
            "last_10_per36":{k:(round(36*sum(x[k] for x in sample[:10] if x.get(k) is not None)/sum(x["minutes"] for x in sample[:10] if x.get(k) is not None),3) if any(x.get(k) is not None for x in sample[:10]) and sum(x["minutes"] for x in sample[:10] if x.get(k) is not None)>0 else None) for k in ("steals","blocks","turnovers","three_pm")},
            "last_20_per36":{k:(round(36*sum(x[k] for x in sample if x.get(k) is not None)/sum(x["minutes"] for x in sample if x.get(k) is not None),3) if any(x.get(k) is not None for x in sample) and sum(x["minutes"] for x in sample if x.get(k) is not None)>0 else None) for k in ("steals","blocks","turnovers","three_pm")}}
    manifest_path=Path("nba/data/historical_source_manifest.json")
    try: source_metadata=json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError,ValueError,json.JSONDecodeError): source_metadata={"status":"not_imported"}
    payload={"schema_version":1,"as_of":cutoff.isoformat(),"source":"local public historical CSV files",
             "api_key_required":False,"team_games":len(team_rows),"player_games":len(player_rows),
             "teams_count":len(teams),"players_count":len(players),
             "team_home_away_status":"available" if any(t["home"]["games"] or t["away"]["games"] for t in teams.values()) else "unavailable",
             "source_metadata":source_metadata,"teams":teams,"players":players,
             "status":"ready" if team_rows else "no_historical_team_data",
             "limitations":["No sportsbook closing lines are inferred.","Player hit rates vs betting lines require historical line data.",
             "Features are descriptive and are not proof of betting edge."]}
    p=Path(output);p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(payload,indent=2)+"\n",encoding="utf-8")
    return payload

def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--team-csv",default="nba/data/historical_team_games.csv")
    ap.add_argument("--player-csv",default="nba/data/historical_player_games.csv")
    ap.add_argument("--output",default="nba/historical_edges.json")
    ap.add_argument("--as-of",default="")
    a=ap.parse_args()
    result=build(a.team_csv,a.player_csv,a.output,a.as_of or None)
    print(json.dumps({k:result[k] for k in ("status","as_of","team_games","player_games","teams_count","players_count","team_home_away_status") if k in result},indent=2))
if __name__=="__main__": main()

def attach_player_profiles(projection_payload, historical_path="nba/historical_edges.json"):
    """Attach descriptive past-game profiles; never changes prop probabilities."""
    try:
        history=json.loads(Path(historical_path).read_text(encoding="utf-8"))
    except (OSError,ValueError,json.JSONDecodeError):
        projection_payload["historical_player_context"]={"status":"unavailable","players_matched":0}
        return projection_payload
    profiles=history.get("players",{})
    matched=0
    for team,players in (projection_payload.get("teams") or {}).items():
        for player in players or []:
            name_key=_name_key(player.get("player",""))
            key=f"{str(team).upper()}:{name_key}"
            profile=profiles.get(key)
            if profile is None and name_key:
                candidates=[v for v in profiles.values() if _name_key(v.get("player",""))==name_key]
                if len(candidates)==1: profile=candidates[0]
            if profile:
                player["historical_context"]=profile
                matched+=1
    projection_payload["historical_player_context"]={
        "status":history.get("status","unknown"),"as_of":history.get("as_of"),
        "players_matched":matched,"model_adjustment_applied":False,
        "note":"Descriptive historical game-log context only; does not alter projected probabilities or establish sportsbook-line hit rates."
    }
    return projection_payload
