"""Chronological walk-forward evaluation for imported NBA historical logs.

This measures descriptive forecasting error only. It does not calculate betting
ROI, closing-line value, or player prop hit rates because historical sportsbook
lines are not included in the public game-log source.
"""
from __future__ import annotations
import argparse, csv, json
from collections import defaultdict
from datetime import date
from pathlib import Path
from statistics import mean

def _rows(path):
    p=Path(path)
    if not p.exists(): return []
    with p.open(newline="",encoding="utf-8-sig") as f: return list(csv.DictReader(f))

def _float(row,key):
    try: return float(row[key])
    except (KeyError,TypeError,ValueError): return None

def _mae(pairs):
    return round(mean(abs(actual-pred) for actual,pred in pairs),3) if pairs else None

def run(team_csv="nba/data/historical_team_games.csv",
        player_csv="nba/data/historical_player_games.csv",
        output="nba/historical_backtest.json", as_of=None, min_history=5):
    cutoff=date.fromisoformat(as_of) if as_of else date.today()
    team_rows=[]
    for r in _rows(team_csv):
        try: d=date.fromisoformat(r["game_date"][:10])
        except (KeyError,ValueError): continue
        if d>=cutoff: continue
        pf,pa=_float(r,"points_for"),_float(r,"points_against")
        if pf is None or pa is None: continue
        team_rows.append({**r,"date":d.isoformat(),"points_for":pf,"points_against":pa,"margin":pf-pa})
    by_date=defaultdict(list)
    for r in team_rows: by_date[r["date"]].append(r)
    history=defaultdict(list)
    team_score_pairs=[]; team_margin_pairs=[]; baseline_score_pairs=[]
    league_scores=[]
    for day in sorted(by_date):
        day_rows=by_date[day]
        index={(r["team"].upper(),r["opponent"].upper()):r for r in day_rows}
        seen=set()
        for r in day_rows:
            a,b=r["team"].upper(),r["opponent"].upper()
            pair=tuple(sorted((a,b)))
            if pair in seen: continue
            ra=index.get((a,b)); rb=index.get((b,a))
            if not ra or not rb: continue
            seen.add(pair)
            ha,hb=history[a],history[b]
            if len(ha)>=min_history and len(hb)>=min_history and league_scores:
                a_recent=ha[-10:]; b_recent=hb[-10:]
                pred_a=(mean(x["points_for"] for x in a_recent)+mean(x["points_against"] for x in b_recent))/2
                pred_b=(mean(x["points_for"] for x in b_recent)+mean(x["points_against"] for x in a_recent))/2
                baseline=mean(league_scores)
                team_score_pairs.extend([(ra["points_for"],pred_a),(rb["points_for"],pred_b)])
                baseline_score_pairs.extend([(ra["points_for"],baseline),(rb["points_for"],baseline)])
                team_margin_pairs.append((ra["margin"],pred_a-pred_b))
        # Update only after all games on this date have been forecast.
        for r in day_rows:
            history[r["team"].upper()].append({
                "date":r["date"],"points_for":float(r["points_for"]),
                "points_against":float(r["points_against"]),"margin":r["margin"]})
            league_scores.append(float(r["points_for"]))
    player_rows=[]
    for r in _rows(player_csv):
        try: d=date.fromisoformat(r["game_date"][:10])
        except (KeyError,ValueError): continue
        if d>=cutoff: continue
        vals={k:_float(r,k) for k in ("minutes","points","rebounds","assists")}
        if any(v is None for v in vals.values()): continue
        player_rows.append({**r,"date":d.isoformat(),**vals})
    by_player=defaultdict(list)
    for r in player_rows: by_player[str(r["player"]).strip().casefold()].append(r)
    player_metrics={}
    for stat in ("minutes","points","rebounds","assists"):
        rolling_pairs=[]; season_pairs=[]
        for rows in by_player.values():
            rows.sort(key=lambda x:x["date"])
            prior=[]
            for row in rows:
                if len(prior)>=min_history:
                    rolling=mean(x[stat] for x in prior[-10:])
                    season=mean(x[stat] for x in prior)
                    rolling_pairs.append((row[stat],rolling))
                    season_pairs.append((row[stat],season))
                prior.append(row)
        player_metrics[stat]={
            "samples":len(rolling_pairs),"rolling_last_10_mae":_mae(rolling_pairs),
            "prior_season_to_date_mae":_mae(season_pairs),
            "rolling_beats_season_baseline":bool(rolling_pairs and _mae(rolling_pairs)<_mae(season_pairs))}
    report={
      "status":"ready" if team_score_pairs or any(v["samples"] for v in player_metrics.values()) else "insufficient_history",
      "as_of_exclusive":cutoff.isoformat(),"method":"chronological walk-forward; no same-day or future rows used",
      "minimum_prior_games":min_history,
      "team":{"score_samples":len(team_score_pairs),"rolling_score_mae":_mae(team_score_pairs),
        "league_average_score_baseline_mae":_mae(baseline_score_pairs),
        "rolling_score_beats_baseline":bool(team_score_pairs and _mae(team_score_pairs)<_mae(baseline_score_pairs)),
        "margin_samples":len(team_margin_pairs),"rolling_margin_mae":_mae(team_margin_pairs)},
      "players":player_metrics,
      "limitations":["No historical sportsbook lines/odds: no prop line hit rates, CLV, or ROI.",
        "This backtest does not yet score home/road-specific forecast error; verified recent venue splits are applied by the live model when available.",
        "Walk-forward forecast error is not proof of a profitable betting edge.",
        "Team score forecasts use recent team scoring/allowance averages, not a fully adjusted lineup model."]}
    Path(output).parent.mkdir(parents=True,exist_ok=True)
    Path(output).write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--team-csv",default="nba/data/historical_team_games.csv")
    p.add_argument("--player-csv",default="nba/data/historical_player_games.csv")
    p.add_argument("--output",default="nba/historical_backtest.json")
    p.add_argument("--as-of",default="")
    p.add_argument("--min-history",type=int,default=5)
    a=p.parse_args()
    print(json.dumps(run(a.team_csv,a.player_csv,a.output,a.as_of or None,a.min_history),indent=2))
if __name__=="__main__": main()
