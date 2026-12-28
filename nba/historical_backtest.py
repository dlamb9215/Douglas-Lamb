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
    venue_history=defaultdict(lambda: {"home":[],"away":[]})
    venue_pairs=[]; venue_baseline_pairs=[]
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
        # Evaluate venue-specific scoring only from verified venue labels and
        # prior games; no same-day game may enter its own baseline.
        for r in day_rows:
            side_value=str(r.get("is_home","")).strip().lower()
            side="home" if side_value in {"true","1","home"} else "away" if side_value in {"false","0","away"} else None
            team=r["team"].upper()
            prior_all=history[team]
            prior_venue=venue_history[team][side] if side else []
            if side and len(prior_all)>=min_history and len(prior_venue)>=min_history:
                all_mean=mean(x["points_for"] for x in prior_all[-10:])
                venue_mean=mean(x["points_for"] for x in prior_venue[-10:])
                venue_prediction=.70*venue_mean+.30*all_mean
                venue_pairs.append((float(r["points_for"]),venue_prediction))
                venue_baseline_pairs.append((float(r["points_for"]),all_mean))
        # Update only after all games on this date have been forecast.
        for r in day_rows:
            team=r["team"].upper()
            history[team].append({
                "date":r["date"],"points_for":float(r["points_for"]),
                "points_against":float(r["points_against"]),"margin":r["margin"]})
            side_value=str(r.get("is_home","")).strip().lower()
            if side_value in {"true","1","home"}:
                venue_history[team]["home"].append({"points_for":float(r["points_for"])})
            elif side_value in {"false","0","away"}:
                venue_history[team]["away"].append({"points_for":float(r["points_for"])})
            league_scores.append(float(r["points_for"]))
    player_rows=[]
    for r in _rows(player_csv):
        try: d=date.fromisoformat(r["game_date"][:10])
        except (KeyError,ValueError): continue
        if d>=cutoff: continue
        vals={k:_float(r,k) for k in ("minutes","points","rebounds","assists")}
        if any(v is None for v in vals.values()): continue
        for optional in ("steals","blocks","turnovers","three_pm"):
            vals[optional]=_float(r,optional)
        player_rows.append({**r,"date":d.isoformat(),**vals})
    by_player=defaultdict(list)
    for r in player_rows: by_player[str(r["player"]).strip().casefold()].append(r)
    player_metrics={}
    for stat in ("minutes","points","rebounds","assists","steals","blocks","turnovers","three_pm"):
        rolling_pairs=[]; season_pairs=[]; live_blend_pairs=[]
        for rows in by_player.values():
            rows.sort(key=lambda x:x["date"])
            valid_prior=[]
            prior_rows=[]
            prior_stat_sum=0.0
            prior_minutes_sum=0.0
            for row_index,row in enumerate(rows):
                if row.get(stat) is not None and len(valid_prior)>=min_history:
                    recent10=valid_prior[-10:]
                    rolling=mean(x[stat] for x in recent10)
                    season=prior_stat_sum/len(valid_prior)
                    rolling_pairs.append((row[stat],rolling))
                    season_pairs.append((row[stat],season))
                    if stat == "minutes":
                        recent5=valid_prior[-5:]
                        live_prediction=.65*season+.35*mean(x["minutes"] for x in recent5)
                    else:
                        recent_rows=prior_rows[-5:]
                        recent5=[x for x in recent_rows if x.get(stat) is not None]
                        season_rate=prior_stat_sum/max(1e-9,prior_minutes_sum)
                        recent_minutes=sum(float(x["minutes"]) for x in recent5)
                        recent_rate=sum(float(x[stat]) for x in recent5)/max(1e-9,recent_minutes)
                        shrunk_rate=(season_rate*8+recent_rate*len(recent5))/(8+len(recent5))
                        projected_minutes=.65*(prior_minutes_sum/len(valid_prior))+.35*mean(x["minutes"] for x in recent_rows)
                        live_prediction=shrunk_rate*projected_minutes if recent_minutes>0 else None
                    if live_prediction is not None:
                        live_blend_pairs.append((row[stat],live_prediction))
                if row.get(stat) is not None:
                    valid_prior.append(row)
                    prior_stat_sum+=float(row[stat])
                    prior_minutes_sum+=float(row["minutes"])
                prior_rows.append(row)
        rolling_mae = _mae(rolling_pairs)
        season_mae = _mae(season_pairs)
        live_blend_mae = _mae(live_blend_pairs)
        rolling_wins = bool(rolling_pairs and rolling_mae is not None
                            and season_mae is not None and rolling_mae < season_mae)
        live_blend_wins = bool(
            live_blend_pairs and live_blend_mae is not None
            and (season_mae is None or live_blend_mae < season_mae)
            and (rolling_mae is None or live_blend_mae < rolling_mae)
        )
        player_metrics[stat]={
            "samples":len(rolling_pairs),
            "rolling_last_10_mae":rolling_mae,
            "prior_season_to_date_mae":season_mae,
            "live_minutes_and_rate_blend_mae":live_blend_mae,
            "live_blend_samples":len(live_blend_pairs),
            "live_blend_beats_both_baselines":live_blend_wins,
            "rolling_beats_season_baseline":rolling_wins,
            "recommended_baseline":(
                "live_minutes_and_rate_blend" if live_blend_wins else
                "rolling_last_10" if rolling_wins else
                "prior_season_to_date" if season_mae is not None else
                "insufficient_history"
            ),
            "selected_baseline_mae":(
                live_blend_mae if live_blend_wins else
                rolling_mae if rolling_wins else season_mae
            ),
            "selection_note":(
                "Current live minutes/rate blend beats both simple baselines on chronological rows; diagnostic only." if live_blend_wins else
                "Recent form wins on chronological holdout." if rolling_wins else
                "Live blend and recent form did not beat the season-to-date baseline; retain season baseline." if season_mae is not None else
                "Insufficient prior samples to select a baseline."
            ),
        }
    report={
      "status":"ready" if team_score_pairs or any(v["samples"] for v in player_metrics.values()) else "insufficient_history",
      "as_of_exclusive":cutoff.isoformat(),"method":"chronological walk-forward; no same-day or future rows used",
      "minimum_prior_games":min_history,
      "venue_split":{"verified_samples":len(venue_pairs),"minimum_prior_venue_games":min_history,
        "venue_blended_score_mae":_mae(venue_pairs),"all_games_score_mae_on_same_sample":_mae(venue_baseline_pairs),
        "venue_blend_beats_all_games_baseline":bool(venue_pairs and _mae(venue_pairs)<_mae(venue_baseline_pairs)),
        "method":"70% prior same-venue scoring mean + 30% prior all-venue scoring mean; evaluated only on verified venue rows"},
      "team":{"score_samples":len(team_score_pairs),"rolling_score_mae":_mae(team_score_pairs),
        "league_average_score_baseline_mae":_mae(baseline_score_pairs),
        "rolling_score_beats_baseline":bool(team_score_pairs and _mae(team_score_pairs)<_mae(baseline_score_pairs)),
        "margin_samples":len(team_margin_pairs),"rolling_margin_mae":_mae(team_margin_pairs)},
      "players":player_metrics,
      "limitations":["No historical sportsbook lines/odds: no prop line hit rates, CLV, or ROI.",
        "Venue split baseline is reported separately on verified venue rows; it is not the full live model and is not a betting edge.",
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
