"""Chronological walk-forward evaluation for imported NBA historical logs.

This measures descriptive forecasting error only. It does not calculate betting
ROI, closing-line value, or player prop hit rates because historical sportsbook
lines are not included in the public game-log source.
"""
from __future__ import annotations
import argparse, csv, json, random
from collections import defaultdict
from datetime import date
from pathlib import Path
from statistics import mean, stdev

def _rows(path):
    p=Path(path)
    if not p.exists(): return []
    with p.open(newline="",encoding="utf-8-sig") as f: return list(csv.DictReader(f))

def _float(row,key):
    try: return float(row[key])
    except (KeyError,TypeError,ValueError): return None

def _mae(pairs):
    return round(mean(abs(actual-pred) for actual,pred in pairs),3) if pairs else None

def _paired_mae_evidence(model_pairs, baseline_pairs, cluster_ids=None,
                          bootstrap_samples=4000, seed=42):
    """Paired MAE improvement with deterministic date-cluster bootstrap intervals.

    Whole clusters (normally game dates) are resampled to preserve within-date
    dependence. This is descriptive forecast evidence, not betting validation.
    """
    empty = {"samples": 0, "clusters": 0, "mean_mae_improvement": None,
             "ci95_low": None, "ci95_high": None, "ci95_excludes_zero": False,
             "interval_method": "date-cluster bootstrap percentile"}
    if not model_pairs or len(model_pairs) != len(baseline_pairs):
        return empty
    if any(model_actual != baseline_actual
           for (model_actual, _), (baseline_actual, _) in zip(model_pairs, baseline_pairs)):
        raise ValueError("model_pairs and baseline_pairs must contain the same actual outcomes in the same order")
    if cluster_ids is None:
        cluster_ids = list(range(len(model_pairs)))
    if len(cluster_ids) != len(model_pairs):
        raise ValueError("cluster_ids must match paired observation count")
    improvements = [
        abs(actual - baseline_pred) - abs(actual - model_pred)
        for (actual, model_pred), (_, baseline_pred)
        in zip(model_pairs, baseline_pairs)
    ]
    grouped = defaultdict(list)
    for cluster_id, improvement in zip(cluster_ids, improvements):
        grouped[str(cluster_id)].append(improvement)
    keys = sorted(grouped)
    avg = mean(improvements)
    low = high = None
    if len(keys) >= 2 and bootstrap_samples > 0:
        rng = random.Random(seed)
        draws = []
        for _ in range(bootstrap_samples):
            sampled = [rng.choice(keys) for _ in keys]
            draws.append(mean(value for key in sampled for value in grouped[key]))
        draws.sort()
        low = draws[int((len(draws) - 1) * 0.025)]
        high = draws[int((len(draws) - 1) * 0.975)]
    return {
        "samples": len(improvements), "clusters": len(keys),
        "mean_mae_improvement": round(avg, 4),
        "ci95_low": round(low, 4) if low is not None else None,
        "ci95_high": round(high, 4) if high is not None else None,
        "ci95_excludes_zero": bool(low > 0 or high < 0) if low is not None else False,
        "interval_method": "date-cluster bootstrap percentile; descriptive, not betting validation",
        "bootstrap_samples": bootstrap_samples if len(keys) >= 2 else 0,
        "bootstrap_seed": seed,
    }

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
    venue_pairs=[]; venue_baseline_pairs=[]; venue_cluster_ids=[]
    team_score_pairs=[]; team_score_cluster_ids=[]; team_margin_pairs=[]; baseline_score_pairs=[]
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
                team_score_cluster_ids.extend([day, day])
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
                venue_cluster_ids.append(r["date"])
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
        player_rows.append({**r,"date":d.isoformat(),**vals})
    # Keep each player-team stint separate. A midseason trade must not carry
    # the previous team's minutes or production into the new team's baseline.
    by_player=defaultdict(list)
    for r in player_rows:
        key=(str(r["team"]).strip().upper(), str(r["player"]).strip().casefold())
        by_player[key].append(r)
    player_metrics={}
    for stat in ("minutes","points","rebounds","assists"):
        rolling_pairs=[]; season_pairs=[]; player_cluster_ids=[]
        for rows in by_player.values():
            rows.sort(key=lambda x:x["date"])
            prior=[]
            # Score every row from a calendar day against history available
            # before that day. Only then add the day's outcomes, preventing
            # same-day duplicate/double-header rows from leaking into peers.
            by_day=defaultdict(list)
            for row in rows:
                by_day[row["date"]].append(row)
            for day in sorted(by_day):
                day_rows=by_day[day]
                if len(prior)>=min_history:
                    rolling=mean(x[stat] for x in prior[-10:])
                    season=mean(x[stat] for x in prior)
                    for row in day_rows:
                        rolling_pairs.append((row[stat],rolling))
                        season_pairs.append((row[stat],season))
                        player_cluster_ids.append(day)
                prior.extend(day_rows)
        player_metrics[stat]={
            "samples":len(rolling_pairs),"rolling_last_10_mae":_mae(rolling_pairs),
            "prior_season_to_date_mae":_mae(season_pairs),
            "rolling_beats_season_baseline":bool(rolling_pairs and _mae(rolling_pairs)<_mae(season_pairs)),
            "paired_mae_evidence":_paired_mae_evidence(rolling_pairs,season_pairs,player_cluster_ids)}
    report={
      "status":"ready" if team_score_pairs or any(v["samples"] for v in player_metrics.values()) else "insufficient_history",
      "as_of_exclusive":cutoff.isoformat(),"method":"chronological walk-forward; no same-day or future rows used",
      "minimum_prior_games":min_history,
      "venue_split":{"verified_samples":len(venue_pairs),"minimum_prior_venue_games":min_history,
        "venue_blended_score_mae":_mae(venue_pairs),"all_games_score_mae_on_same_sample":_mae(venue_baseline_pairs),
        "venue_blend_beats_all_games_baseline":bool(venue_pairs and _mae(venue_pairs)<_mae(venue_baseline_pairs)),
        "paired_mae_evidence":_paired_mae_evidence(venue_pairs,venue_baseline_pairs,venue_cluster_ids),
        "method":"70% prior same-venue scoring mean + 30% prior all-venue scoring mean; evaluated only on verified venue rows"},
      "team":{"score_samples":len(team_score_pairs),"rolling_score_mae":_mae(team_score_pairs),
        "league_average_score_baseline_mae":_mae(baseline_score_pairs),
        "rolling_score_beats_baseline":bool(team_score_pairs and _mae(team_score_pairs)<_mae(baseline_score_pairs)),
        "paired_mae_evidence":_paired_mae_evidence(team_score_pairs,baseline_score_pairs,team_score_cluster_ids),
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
