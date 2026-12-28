"""Doug's Elite NBA Simulator.

Team-level Monte Carlo engine. Outputs include moneyline, spread, and total picks.
No player-prop projections.
"""
from __future__ import annotations
import argparse, json, sys
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any
import numpy as np

LEAGUE={"efg_pct":.540,"tov_pct":.135,"orb_pct":.265,"ft_rate":.250,
        "opp_efg_pct":.540,"opp_tov_pct":.135,"opp_orb_pct":.265,"opp_ft_rate":.250}

# DunkAPI uses several legacy NBA abbreviations. Accept standard sportsbook/team codes too.
TEAM_CODE_ALIASES={"GSW":"GS","NOP":"NO","NYK":"NY","SAS":"SA","UTA":"UTAH","WAS":"WSH"}

@dataclass(frozen=True)
class TeamStats:
    abbreviation:str
    name:str
    games_played:int
    pace:float
    off_rating:float
    def_rating:float
    efg_pct:float
    tov_pct:float
    orb_pct:float
    ft_rate:float
    opp_efg_pct:float
    opp_tov_pct:float
    opp_orb_pct:float
    opp_ft_rate:float
    recent_pace:float|None=None
    recent_off_rating:float|None=None
    recent_def_rating:float|None=None
    home_off_rating:float|None=None
    home_def_rating:float|None=None
    road_off_rating:float|None=None
    road_def_rating:float|None=None
    score_sd:float=11.5
    three_pa_rate:float|None=None
    fg3_pct:float|None=None
    opp_three_pa_rate:float|None=None
    opp_fg3_pct:float|None=None

    @classmethod
    def from_dict(cls,code:str,raw:dict[str,Any]):
        keys=("pace","off_rating","def_rating","efg_pct","tov_pct","orb_pct","ft_rate",
              "opp_efg_pct","opp_tov_pct","opp_orb_pct","opp_ft_rate")
        missing=[k for k in keys if raw.get(k) is None]
        if missing: raise ValueError(f"{code} missing metrics: {', '.join(missing)}")
        v={k:float(raw[k]) for k in keys}
        for k in keys:
            if (k.endswith("_pct") or k.endswith("_rate")) and v[k]>1: v[k]/=100
        if not 70<=v["pace"]<=115: raise ValueError(f"{code} pace outside plausible range")
        for k in ("off_rating","def_rating"):
            if not 80<=v[k]<=140: raise ValueError(f"{code} {k} outside plausible range")
        for k in keys:
            if (k.endswith("_pct") or k.endswith("_rate")) and not 0<=v[k]<=1:
                raise ValueError(f"{code} {k} must be 0-1 or 0-100")
        optional={}
        for k in ("recent_pace","recent_off_rating","recent_def_rating","home_off_rating",
                  "home_def_rating","road_off_rating","road_def_rating","score_sd","three_pa_rate","fg3_pct","opp_three_pa_rate","opp_fg3_pct"):
            value=raw.get(k)
            optional[k]=float(value) if value is not None else None
        if optional["score_sd"] is None: optional["score_sd"]=11.5
        for k in ("three_pa_rate","fg3_pct","opp_three_pa_rate","opp_fg3_pct"):
            if optional[k] is not None and optional[k]>1: optional[k]/=100
            if optional[k] is not None and not 0<=optional[k]<=1: raise ValueError(f"{code} {k} must be 0-1 or 0-100")
        if not 7<=optional["score_sd"]<=18: raise ValueError(f"{code} score_sd outside supported range")
        gp=int(raw.get("games_played",raw.get("gp",0)))
        if gp<0: raise ValueError("games_played cannot be negative")
        return cls(code.upper(),str(raw.get("name",code.upper())),gp,**v,**optional)

def load_team_stats(path="nba/team_stats.json", historical_path="nba/historical_edges.json"):
    p=Path(path)
    if not p.exists(): raise FileNotFoundError(f"{p} missing. Run Update NBA Statistics first.")
    data=json.loads(p.read_text(encoding="utf-8")); raw=data.get("teams",{})
    if not isinstance(raw,dict) or len(raw)<30: raise ValueError("NBA data must contain all 30 teams")
    teams={k.upper():TeamStats.from_dict(k,v) for k,v in raw.items()}
    for standard,provider in TEAM_CODE_ALIASES.items():
        if provider in teams:
            source=teams[provider]
            teams[standard]=replace(source,abbreviation=standard)
    history_status={"status":"unavailable","reason":"historical feature file missing","teams_adjusted":0}
    try:
        historical=json.loads(Path(historical_path).read_text(encoding="utf-8"))
        as_of=datetime.fromisoformat(str(historical.get("as_of",""))).date()
        age=(datetime.now(timezone.utc).date()-as_of).days
        if historical.get("status") != "ready" or age < 0 or age > 14:
            history_status={"status":"stale_or_not_ready","as_of":historical.get("as_of"),"age_days":age,"teams_adjusted":0}
        else:
            adjusted=0
            venue_adjusted=0
            for code,team in list(teams.items()):
                summary=(historical.get("teams",{}).get(code) or {}).get("last_20") or {}
                sample=int(summary.get("advanced_metric_games") or 0)
                if sample < 8:
                    continue
                # Historical current-form features have a capped 20% blend.
                # They are descriptive rolling box-score rates, not a claimed edge.
                weight=min(.20, .20*sample/20)
                updates={}
                for field in ("efg_pct","tov_pct","orb_pct","ft_rate","opp_efg_pct","opp_tov_pct",
                              "opp_orb_pct","opp_ft_rate","three_pa_rate","fg3_pct",
                              "opp_three_pa_rate","opp_fg3_pct"):
                    observed=summary.get(field)
                    if isinstance(observed,(int,float)) and 0 <= observed <= 1:
                        baseline=getattr(team,field)
                        updates[field]=observed if baseline is None else (1-weight)*baseline+weight*observed
                for field in ("pace_est","off_rating","def_rating"):
                    observed=summary.get(field)
                    if isinstance(observed,(int,float)):
                        updates[{"pace_est":"recent_pace","off_rating":"recent_off_rating",
                                 "def_rating":"recent_def_rating"}[field]]=float(observed)
                team_history=(historical.get("teams",{}).get(code) or {})
                venue_updates={}
                for side, fields in (("home",("home_off_rating","home_def_rating")),
                                     ("away",("road_off_rating","road_def_rating"))):
                    venue_summary=team_history.get(side) or {}
                    venue_sample=int(venue_summary.get("advanced_metric_games") or 0)
                    if venue_sample < 5:
                        continue
                    venue_weight=min(.20,.20*venue_sample/15)
                    for source_field,target_field in zip(("off_rating","def_rating"),fields):
                        observed=venue_summary.get(source_field)
                        if isinstance(observed,(int,float)) and 80 <= observed <= 140:
                            baseline=getattr(team,target_field) or getattr(team,source_field)
                            venue_updates[target_field]=(1-venue_weight)*baseline+venue_weight*observed
                if venue_updates:
                    venue_adjusted+=1
                    updates.update(venue_updates)
                observed_sd=summary.get("score_sd")
                if isinstance(observed_sd,(int,float)) and 7 <= observed_sd <= 18:
                    updates["score_sd"]=.5*team.score_sd+.5*float(observed_sd)
                if updates:
                    teams[code]=replace(team,**updates)
                    adjusted+=1
            history_status={"status":"applied" if adjusted else "insufficient_sample",
                            "as_of":historical.get("as_of"),"age_days":age,
                            "teams_adjusted":adjusted,"venue_adjusted":venue_adjusted,
                            "maximum_blend_weight":.20,
                            "note":"Recent box-score features require at least eight valid games; verified home/road efficiency splits require at least five completed non-neutral ESPN schedule matches."}
    except (OSError,ValueError,TypeError,json.JSONDecodeError) as exc:
        history_status={"status":"unavailable","reason":str(exc),"teams_adjusted":0}
    data["historical_features"]=history_status
    return teams,data

def _team_profile(team):
    """Return a transparent team-vs-team analytics snapshot; None stays unknown."""
    percent_fields=("efg_pct","tov_pct","orb_pct","ft_rate","opp_efg_pct","opp_tov_pct",
                    "opp_orb_pct","opp_ft_rate","three_pa_rate","fg3_pct",
                    "opp_three_pa_rate","opp_fg3_pct")
    profile={
        "abbreviation":team.abbreviation,"name":team.name,"games_played":team.games_played,
        "pace":team.pace,"off_rating":team.off_rating,"def_rating":team.def_rating,
        "recent_pace":team.recent_pace,"recent_off_rating":team.recent_off_rating,
        "recent_def_rating":team.recent_def_rating,"home_off_rating":team.home_off_rating,
        "home_def_rating":team.home_def_rating,"road_off_rating":team.road_off_rating,
        "road_def_rating":team.road_def_rating,"score_sd":team.score_sd,
    }
    profile.update({field:(getattr(team,field)*100 if getattr(team,field) is not None else None)
                    for field in percent_fields})
    return profile


def team_comparison(home, away):
    """Expose source-backed team metrics without inventing unavailable rankings."""
    return {
        "home":_team_profile(home),
        "away":_team_profile(away),
        "units":{"ratings":"points per 100 possessions","pace":"possessions per 48 minutes",
                 "percentages":"percentage points","score_sd":"team points standard deviation"},
        "note":"Unavailable metrics remain null; this is a descriptive matchup comparison, not a ranking or betting edge by itself."
    }


def _shot_profile_adjustment(t,o):
    offense_pct=t.fg3_pct if t.fg3_pct is not None else .36
    defense_pct=o.opp_fg3_pct if o.opp_fg3_pct is not None else .36
    own_rate=t.three_pa_rate if t.three_pa_rate is not None else .39
    allowed_rate=o.opp_three_pa_rate if o.opp_three_pa_rate is not None else .39
    share=min(.60,max(.20,(own_rate+allowed_rate)/2))
    accuracy=(.5*(offense_pct+defense_pct)-.36)*300*share*.20
    volume=(allowed_rate-.39)*2.0
    return max(-1.5,min(1.5,accuracy+volume))

def _factor_adjustment(t,o):
    own=38*(t.efg_pct-LEAGUE["efg_pct"])-24*(t.tov_pct-LEAGUE["tov_pct"])+15*(t.orb_pct-LEAGUE["orb_pct"])+10*(t.ft_rate-LEAGUE["ft_rate"])
    opp=30*(o.opp_efg_pct-LEAGUE["opp_efg_pct"])-18*(o.opp_tov_pct-LEAGUE["opp_tov_pct"])+10*(o.opp_orb_pct-LEAGUE["opp_orb_pct"])+8*(o.opp_ft_rate-LEAGUE["opp_ft_rate"])
    return own+opp

def matchup_projection(home,away,home_rest=2,away_rest=2,home_travel=0,away_travel=0,
                       home_injury_points=0,away_injury_points=0,neutral_site=False):
    pace=(home.pace+away.pace)/2
    if home.recent_pace is not None or away.recent_pace is not None:
        recent_home=home.recent_pace if home.recent_pace is not None else home.pace
        recent_away=away.recent_pace if away.recent_pace is not None else away.pace
        pace=.8*pace+.2*(recent_home+recent_away)/2
    h_off=home.home_off_rating or home.off_rating
    h_def=home.home_def_rating or home.def_rating
    a_off=away.road_off_rating or away.off_rating
    a_def=away.road_def_rating or away.def_rating
    h_off=.85*h_off+.15*home.recent_off_rating if home.recent_off_rating is not None else h_off
    a_off=.85*a_off+.15*away.recent_off_rating if away.recent_off_rating is not None else a_off
    h_def=.85*h_def+.15*home.recent_def_rating if home.recent_def_rating is not None else h_def
    a_def=.85*a_def+.15*away.recent_def_rating if away.recent_def_rating is not None else a_def
    home_court=0.0 if neutral_site else 1.35
    he=(h_off+a_def)/2+_factor_adjustment(home,away)+_shot_profile_adjustment(home,away)+home_court
    ae=(a_off+h_def)/2+_factor_adjustment(away,home)+_shot_profile_adjustment(away,home)
    h_rest=max(0,min(3,home_rest-1))*.35
    a_rest=max(0,min(3,away_rest-1))*.35
    h_b2b=1.0 if home_rest<=0 else 0.0
    a_b2b=1.0 if away_rest<=0 else 0.0
    h_travel=min(max(home_travel,0)/1000,2)*.35
    a_travel=min(max(away_travel,0)/1000,2)*.35
    he += (h_rest-h_b2b-h_travel) * 100/pace
    ae += (a_rest-a_b2b-a_travel) * 100/pace
    hp=pace*he/100+home_injury_points
    ap=pace*ae/100+away_injury_points
    return {"pace":pace,"home_efficiency":he,"away_efficiency":ae,"home_points":hp,"away_points":ap,
            "home_margin":hp-ap,"home_court_points":home_court,"neutral_site":bool(neutral_site),"total_points":hp+ap,
            "home_rest_adjustment":h_rest-h_b2b-h_travel,"away_rest_adjustment":a_rest-a_b2b-a_travel}

def _wilson_interval(probability,trials,z=1.96):
    p=min(1.0,max(0.0,probability)); denom=1+z*z/trials
    center=(p+z*z/(2*trials))/denom
    radius=z*((p*(1-p)/trials+z*z/(4*trials*trials))**.5)/denom
    return [max(0.0,(center-radius)*100),min(100.0,(center+radius)*100)]

def _simulate_period(hmean,amean,pace,hsd,asd,trials,seed):
    rng=np.random.default_rng(seed); pace_shock=rng.normal(0,.025,trials)
    h=rng.normal(hmean*(1+pace_shock),hsd,trials); a=rng.normal(amean*(1+pace_shock),asd,trials)
    return np.maximum(0,np.rint(h)).astype(np.int16),np.maximum(0,np.rint(a)).astype(np.int16)

def _resolve_overtime(home_scores,away_scores,home_mean,away_mean,home_efficiency,away_efficiency,seed):
    tied=np.flatnonzero(home_scores==away_scores)
    if not tied.size: return home_scores,away_scores
    rng=np.random.default_rng(seed)
    for _ in range(10):
        still=tied[home_scores[tied]==away_scores[tied]]
        if not still.size: break
        home_ot=rng.poisson(max(.5,home_mean*5/48),still.size)
        away_ot=rng.poisson(max(.5,away_mean*5/48),still.size)
        home_scores[still]+=home_ot.astype(home_scores.dtype); away_scores[still]+=away_ot.astype(away_scores.dtype)
    still=np.flatnonzero(home_scores==away_scores)
    if still.size:
        home_win=rng.random(still.size)<home_efficiency/(home_efficiency+away_efficiency)
        home_scores[still]+=home_win.astype(home_scores.dtype); away_scores[still]+=(~home_win).astype(away_scores.dtype)
    return home_scores,away_scores

def simulate(home,away,trials=1_000_000,seed=42,spread=None,total=None,home_rest=2,away_rest=2,
             home_travel=0,away_travel=0,home_injury_points=0,away_injury_points=0,neutral_site=False):
    if trials<1: raise ValueError("trials must be positive")
    if home_rest<0 or away_rest<0: raise ValueError("rest days cannot be negative")
    if spread is not None and not -40<=spread<=40: raise ValueError("spread outside supported range")
    if total is not None and not 120<=total<=350: raise ValueError("total outside supported range")
    p=matchup_projection(home,away,home_rest,away_rest,home_travel,away_travel,home_injury_points,away_injury_points,neutral_site)
    hsd=max(8.,home.score_sd); asd=max(8.,away.score_sd)
    hs,aws=_simulate_period(p["home_points"],p["away_points"],p["pace"],hsd,asd,trials,seed)
    hs,aws=_resolve_overtime(hs,aws,p["home_points"],p["away_points"],p["home_efficiency"],p["away_efficiency"],seed+700)
    margin=hs-aws; combined=hs+aws; home_win_probability=float(np.mean(margin>0))
    r={**p,"trials":trials,"seed":seed,"home_win":home_win_probability*100,"away_win":float(np.mean(margin<0)*100),
       "win_tie":float(np.mean(margin==0)*100),"home_win_ci":_wilson_interval(home_win_probability,trials),
       "away_win_ci":_wilson_interval(float(np.mean(margin<0)),trials),"home_avg":float(np.mean(hs)),
       "away_avg":float(np.mean(aws)),"total_avg":float(np.mean(combined)),"margin_sd":float(np.std(margin,ddof=1))}
    if spread is not None:
        adj=margin+spread
        r.update({"spread":spread,"home_cover":float(np.mean(adj>0)*100),"away_cover":float(np.mean(adj<0)*100),
                  "spread_push":float(np.mean(adj==0)*100),"spread_edge_points":float(p["home_margin"]+spread),
                  "home_cover_ci":_wilson_interval(float(np.mean(adj>0)),trials),"away_cover_ci":_wilson_interval(float(np.mean(adj<0)),trials)})
    if total is not None:
        r.update({"total":total,"over":float(np.mean(combined>total)*100),"under":float(np.mean(combined<total)*100),
                  "total_push":float(np.mean(combined==total)*100),"total_edge_points":float(p["total_points"]-total),
                  "over_ci":_wilson_interval(float(np.mean(combined>total)),trials),"under_ci":_wilson_interval(float(np.mean(combined<total)),trials)})
    hh,ha=_simulate_period(p["home_points"]/2,p["away_points"]/2,p["pace"]/2,hsd/np.sqrt(2),asd/np.sqrt(2),trials,seed+1)
    hm=hh-ha; ht=hh+ha
    r["first_half"]={"home_cover":None,"away_cover":None,"home_avg":float(np.mean(hh)),"away_avg":float(np.mean(ha)),
                     "total_avg":float(np.mean(ht)),"home_win":float(np.mean(hm>0)*100),"away_win":float(np.mean(hm<0)*100),
                     "tie":float(np.mean(hm==0)*100),"home_win_ci":_wilson_interval(float(np.mean(hm>0)),trials),
                     "away_win_ci":_wilson_interval(float(np.mean(hm<0)),trials)}
    if spread is not None:
        fm=hm+spread/2
        r["first_half"].update({"home_cover":float(np.mean(fm>0)*100),"away_cover":float(np.mean(fm<0)*100),"spread_push":float(np.mean(fm==0)*100)})
    if total is not None:
        r["first_half"].update({"over":float(np.mean(ht>total/2)*100),"under":float(np.mean(ht<total/2)*100),"total_push":float(np.mean(ht==total/2)*100)})
    return r

def implied_probability(odds):
    odds=float(odds)
    if odds==0: raise ValueError("American odds cannot be zero")
    return 100/(odds+100) if odds>0 else abs(odds)/(abs(odds)+100)

def no_vig_probabilities(home_odds,away_odds):
    hp=implied_probability(home_odds); ap=implied_probability(away_odds); hold=hp+ap
    return {"home":hp/hold,"away":ap/hold,"market_hold":hold-1}

def expected_value_per_100(probability,american_odds,push_probability=0.):
    p=float(probability); push=float(push_probability); odds=float(american_odds)
    if odds==0: raise ValueError("American odds cannot be zero")
    if not 0<=p<=1 or not 0<=push<=1 or p+push>1+1e-12: raise ValueError("win and push probabilities must be valid and sum to at most 1")
    profit=odds if odds>0 else 10000/abs(odds); loss=1-p-push
    return p*profit-loss*100

def _decision(prob,edge,threshold=55.,min_edge=1.5):
    if prob is None: return "NO LINE"
    if prob>=threshold and edge>=min_edge: return "LEAN"
    return "PASS"

def quarantine_untrusted_injury_rows(injury_context: dict[str, Any], home: str, away: str) -> dict[str, Any]:
    """Remove PDF rows that do not belong to the stated team's live roster.

    The NBA PDF is multi-column; a text extractor can attach a neighboring
    game's players to the wrong team. Such rows must never flow into the
    simulator or satisfy its official-injury readiness gate.
    """
    if not isinstance(injury_context, dict):
        return injury_context
    from nba.data_hub import validate_injury_roster_consistency, _person_key
    aliases = {"GSW": "GS", "NOP": "NO", "NYK": "NY", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH"}
    team_codes = (aliases.get(home.upper(), home.upper()), aliases.get(away.upper(), away.upper()))
    rows = list(injury_context.get("player_statuses", []))
    try:
        validation = validate_injury_roster_consistency(rows, team_codes)
    except Exception as exc:
        validation = {"status": "unavailable", "mismatches": [], "error": str(exc)}
    mismatch_keys = {
        (str(row.get("team", "")).upper(), _person_key(row.get("player", "")))
        for row in validation.get("mismatches", [])
    }
    trusted = [
        row for row in rows
        if (str(row.get("team", "")).upper(), _person_key(row.get("player", ""))) not in mismatch_keys
        and str(row.get("team", "")).upper() in team_codes
    ]
    quarantined = [row for row in rows if row not in trusted]
    result = dict(injury_context)
    result["player_statuses"] = trusted
    result["roster_validation"] = validation
    if quarantined:
        result["untrusted_player_statuses"] = quarantined
        result["status"] = "incomplete"
        result.setdefault("warnings", []).append(
            "Rows failing current-team roster validation were quarantined; official injury readiness is false."
        )
    return result


def _optional_matchup_odds(home_name: str, away_name: str) -> dict[str, Any]:
    """Return a no-odds status instead of aborting a valid matchup when a book has not posted it."""
    from nba.odds import matchup_odds
    try:
        return matchup_odds(home_name, away_name)
    except (RuntimeError, OSError, ValueError) as exc:
        return {
            "source": "The Odds API v4",
            "status": "unavailable",
            "error": str(exc),
            "warning": "No verified sportsbook market was available; model probabilities remain simulation-only.",
        }


def main():
    ap=argparse.ArgumentParser(description="Doug's Elite NBA Simulator")
    ap.add_argument("--home",required=True); ap.add_argument("--away",required=True); ap.add_argument("--data",default="nba/team_stats.json")
    ap.add_argument("--spread",type=float,help="Home spread, e.g. -4.5"); ap.add_argument("--total",type=float)
    ap.add_argument("--home-ml-odds",type=float); ap.add_argument("--away-ml-odds",type=float)
    ap.add_argument("--spread-odds",type=float); ap.add_argument("--total-odds",type=float)
    ap.add_argument("--odds-source",default=""); ap.add_argument("--odds-checked-at",default="")
    ap.add_argument("--lineups-json",default="",help="Fresh confirmed lineups; requires five confirmed available starters per team")
    ap.add_argument("--home-spread-odds",type=float); ap.add_argument("--away-spread-odds",type=float)
    ap.add_argument("--over-odds",type=float); ap.add_argument("--under-odds",type=float)
    ap.add_argument("--auto-odds",action="store_true",help="Fetch consensus NBA odds from The Odds API using ODDS_API_KEY")
    ap.add_argument("--espn-bet-odds",action="store_true",help="Fetch ESPN BET current and opening NBA lines from ESPN Core API (provider 68)")
    ap.add_argument("--home-rest",type=float,default=2); ap.add_argument("--away-rest",type=float,default=2)
    ap.add_argument("--home-travel",type=float,default=0); ap.add_argument("--away-travel",type=float,default=0)
    ap.add_argument("--home-injury-points",type=float,default=0); ap.add_argument("--away-injury-points",type=float,default=0)
    ap.add_argument("--availability-impact-json",default="",help="Fresh calibrated player points-above-replacement payload; applies evidence-based injury deltas before simulation")
    ap.add_argument("--game-date",default="",help="YYYY-MM-DD; fetch ESPN schedule and override rest/neutral-site context")
    ap.add_argument("--auto-injuries",action="store_true",help="Fetch the latest official NBA injury report PDF for the matchup date")
    ap.add_argument("--trials",type=int,default=1_000_000); ap.add_argument("--max-trials",type=int,default=5_000_000)
    ap.add_argument("--seed",type=int,default=42); ap.add_argument("--no-auto-refine",action="store_true"); ap.add_argument("--json-output",default=""); ap.add_argument("--historical-edges",default="nba/historical_edges.json",help="Optional offline historical context JSON")
    a=ap.parse_args()
    if a.trials<1 or a.max_trials<a.trials: ap.error("Invalid trial counts")
    if a.home.upper()==a.away.upper(): ap.error("Home and away teams must differ")
    if (a.home_ml_odds is None)!=(a.away_ml_odds is None): ap.error("Supply both moneyline prices or neither")
    if a.auto_odds and a.espn_bet_odds: ap.error("Choose ESPN BET odds or The Odds API, not both")
    if a.espn_bet_odds and not a.game_date: ap.error("--espn-bet-odds requires --game-date")
    supplied_prices=[a.spread_odds,a.total_odds,a.home_spread_odds,a.away_spread_odds,a.over_odds,a.under_odds,a.home_ml_odds,a.away_ml_odds]
    if any(price==0 for price in supplied_prices if price is not None): ap.error("American odds cannot be zero")
    teams,meta=load_team_stats(a.data)
    if a.home.upper() not in teams or a.away.upper() not in teams: ap.error("Team abbreviation missing from NBA data")
    h,w=teams[a.home.upper()],teams[a.away.upper()]; odds_context=None
    matchup_team_comparison=team_comparison(h,w)
    if a.auto_odds:
        odds_context=_optional_matchup_odds(h.name,w.name)
        if odds_context.get("status") == "unavailable":
            print("WARNING: sportsbook odds unavailable; continuing with the team model and no market-edge claims: " + odds_context.get("error", "unknown provider error"), file=sys.stderr)
        fetched_spread=odds_context.get("home_spread"); fetched_total=odds_context.get("total")
        spread_line_matches=a.spread is None or (fetched_spread is not None and abs(a.spread-fetched_spread)<.001)
        total_line_matches=a.total is None or (fetched_total is not None and abs(a.total-fetched_total)<.001)
        if a.spread is None: a.spread=fetched_spread
        if a.total is None: a.total=fetched_total
        if a.home_ml_odds is None: a.home_ml_odds=odds_context.get("home_ml_odds")
        if a.away_ml_odds is None: a.away_ml_odds=odds_context.get("away_ml_odds")
        if spread_line_matches:
            if a.home_spread_odds is None: a.home_spread_odds=odds_context.get("home_spread_odds")
            if a.away_spread_odds is None: a.away_spread_odds=odds_context.get("away_spread_odds")
        if total_line_matches:
            if a.over_odds is None: a.over_odds=odds_context.get("over_odds")
            if a.under_odds is None: a.under_odds=odds_context.get("under_odds")
        if (a.home_ml_odds is None)!=(a.away_ml_odds is None): a.home_ml_odds=a.away_ml_odds=None
    home_spread_price=a.home_spread_odds if a.home_spread_odds is not None else a.spread_odds
    away_spread_price=a.away_spread_odds if a.away_spread_odds is not None else a.spread_odds
    over_price=a.over_odds if a.over_odds is not None else a.total_odds
    under_price=a.under_odds if a.under_odds is not None else a.total_odds
    kwargs=dict(home_rest=a.home_rest,away_rest=a.away_rest,home_travel=a.home_travel,away_travel=a.away_travel,
                home_injury_points=a.home_injury_points,away_injury_points=a.away_injury_points)
    schedule_context=None; injury_context=None
    if a.game_date:
        from datetime import date
        from nba.schedule import build_context
        schedule_context=build_context(a.home,a.away,date.fromisoformat(a.game_date))
        if schedule_context["home_rest_days"] is not None: kwargs["home_rest"]=schedule_context["home_rest_days"]
        if schedule_context["away_rest_days"] is not None: kwargs["away_rest"]=schedule_context["away_rest_days"]
        if schedule_context.get("home_travel_miles") is not None: kwargs["home_travel"]=schedule_context["home_travel_miles"]
        if schedule_context.get("away_travel_miles") is not None: kwargs["away_travel"]=schedule_context["away_travel_miles"]
        kwargs["neutral_site"]=schedule_context["event"]["neutral_site"]
    if a.espn_bet_odds:
        from nba.espn_odds import fetch_espn_bet_odds
        try: odds_context=fetch_espn_bet_odds(schedule_context["event"]["event_id"])
        except (RuntimeError,OSError,ValueError) as exc:
            odds_context={"source":"ESPN BET via ESPN Core API","status":"unavailable","error":str(exc),"provider_id":68}
            print(f"WARNING: {exc}",file=sys.stderr)
            print("Continuing with the NBA model only. No sportsbook edge or expected value will be reported without verified ESPN BET lines.",file=sys.stderr)
        if odds_context.get("home_spread") is not None: a.spread=odds_context["home_spread"]
        if odds_context.get("total") is not None: a.total=odds_context["total"]
        if odds_context.get("home_ml_odds") is not None and odds_context.get("away_ml_odds") is not None:
            a.home_ml_odds=odds_context["home_ml_odds"]; a.away_ml_odds=odds_context["away_ml_odds"]
        if odds_context.get("home_spread_odds") is not None: a.home_spread_odds=odds_context["home_spread_odds"]
        if odds_context.get("away_spread_odds") is not None: a.away_spread_odds=odds_context["away_spread_odds"]
        if odds_context.get("over_odds") is not None: a.over_odds=odds_context["over_odds"]
        if odds_context.get("under_odds") is not None: a.under_odds=odds_context["under_odds"]
    if a.auto_injuries:
        if not a.game_date: ap.error("--auto-injuries requires --game-date")
        from datetime import date
        from nba.injuries import fetch_official_injuries
        try:
            injury_context=fetch_official_injuries(date.fromisoformat(a.game_date),a.home,a.away,meta.get("season",2027))
            injury_context=quarantine_untrusted_injury_rows(injury_context,a.home,a.away)
        except (RuntimeError,OSError,ValueError) as exc:
            injury_context={"source":"NBA official injury report","status":"unavailable","error":str(exc),"warnings":["Official injury data could not be retrieved; no automatic player availability or injury-point adjustment was applied. Verify injuries independently before betting."]}
            print(f"INJURY DATA WARNING: official report unavailable: {exc}")
    availability_impact = None
    if a.availability_impact_json:
        if a.home_injury_points != 0 or a.away_injury_points != 0:
            ap.error("Do not combine manual injury-point overrides with --availability-impact-json.")
        try:
            impact_payload=json.loads(Path(a.availability_impact_json).read_text(encoding="utf-8"))
            from betting_engine.availability_impact import calculate_game_adjustments
            aliases={"GSW":"GS","NOP":"NO","NYK":"NY","SAS":"SA","UTA":"UTAH","WAS":"WSH"}
            home_key=aliases.get(a.home.upper(),a.home.upper())
            away_key=aliases.get(a.away.upper(),a.away.upper())
            availability_impact=calculate_game_adjustments(impact_payload,home_key,away_key)
            kwargs["home_injury_points"] += availability_impact["home_points_delta"]
            kwargs["away_injury_points"] += availability_impact["away_points_delta"]
            print("\nCALIBRATED PLAYER AVAILABILITY ADJUSTMENTS")
            print("==========================================")
            print(f"{home_key} scoring delta: {availability_impact['home_points_delta']:+.2f}")
            print(f"{away_key} scoring delta: {availability_impact['away_points_delta']:+.2f}")
            print(f"Impact source: {availability_impact['source']} | as of {availability_impact['as_of']}")
        except (OSError,ValueError,TypeError,json.JSONDecodeError) as exc:
            ap.error(f"Invalid availability-impact payload; simulation stopped: {exc}")
    elif a.home_injury_points != 0 or a.away_injury_points != 0:
        print("\nMANUAL INJURY POINT OVERRIDES APPLIED — NOT CALIBRATED")
        print(f"Manual home adjustment: {a.home_injury_points:+.2f} | manual away adjustment: {a.away_injury_points:+.2f}")
    else:
        print("\nTEAM-SCORE INJURY ADJUSTMENT: NOT APPLIED")
        print("Official injury designations are used for availability checks, but do not change team scoring without a calibrated player-impact payload.")
    r=simulate(h,w,a.trials,a.seed,a.spread,a.total,**kwargs)
    historical_context={"status":"unavailable","reason":"historical edge file not found"}
    try:
        historical_payload=json.loads(Path(a.historical_edges).read_text(encoding="utf-8"))
        team_edges=historical_payload.get("teams",{})
        historical_context={
            "status":historical_payload.get("status","unknown"),
            "as_of":historical_payload.get("as_of"),
            "team_games":historical_payload.get("team_games",0),
            "home_team":team_edges.get(a.home.upper(),{}),
            "away_team":team_edges.get(a.away.upper(),{}),
            "model_adjustment_applied":meta.get("historical_features",{}).get("status") == "applied",
            "applied_features":meta.get("historical_features",{}),
            "note":"When at least eight valid recent box-score games exist, rolling Four Factors, pace, efficiency and score variance are blended with a maximum 20% weight; no venue effect is inferred."
        }
    except (OSError,ValueError,json.JSONDecodeError) as exc:
        historical_context={"status":"unavailable","reason":str(exc),"model_adjustment_applied":False,"applied_features":meta.get("historical_features",{})}
    close=abs(r["home_margin"]+(a.spread or 0))<=3
    if a.spread is not None: close=close or 47<=r["home_cover"]<=53
    if a.total is not None: close=close or 47<=r["over"]<=53
    if close and not a.no_auto_refine and a.max_trials>a.trials: r=simulate(h,w,a.max_trials,a.seed,a.spread,a.total,**kwargs)
    lineup_context=None
    availability_confirmed=False
    availability_reason="no fresh five-starter confirmation supplied"
    if a.lineups_json:
        try:
            lineup_context=json.loads(Path(a.lineups_json).read_text(encoding="utf-8"))
            from nba.player_props import validate_game_availability
            team_codes=[{"GSW":"GS","NOP":"NO","NYK":"NY","SAS":"SA","UTA":"UTAH","WAS":"WSH"}.get(code.upper(),code.upper()) for code in (a.home,a.away)]
            availability_confirmed,availability_reason=validate_game_availability(lineup_context,team_codes)
        except (OSError,ValueError,json.JSONDecodeError) as exc:
            availability_reason=f"confirmed lineup file invalid: {exc}"
    injury_team_codes=[{"GSW":"GS","NOP":"NO","NYK":"NY","SAS":"SA","UTA":"UTAH","WAS":"WSH"}.get(code.upper(),code.upper()) for code in (a.home,a.away)]
    official_injury_ready=bool(
        injury_context and injury_context.get("report_url")
        and all(injury_context.get("team_submission",{}).get(code) == "SUBMITTED"
                for code in injury_team_codes)
        and injury_context.get("roster_validation",{}).get("status") == "passed"
        and not injury_context.get("untrusted_player_statuses")
    )
    availability_confirmed=bool(availability_confirmed and official_injury_ready)
    if not official_injury_ready:
        availability_reason += "; current official injury report/submission is not verified for both teams"
    try:
        refreshed=datetime.fromisoformat(str(meta.get("updated_at","")).replace("Z","+00:00"))
        data_age=datetime.now(timezone.utc)-refreshed.astimezone(timezone.utc)
        data_ready=bool(refreshed.tzinfo and timedelta(minutes=-5)<=data_age<=timedelta(hours=72)
                        and h.games_played>=5 and w.games_played>=5)
    except (TypeError,ValueError):
        data_ready=False
    quote_source=a.odds_source
    quote_time=a.odds_checked_at
    ml_source=spread_source=total_source=quote_source
    ml_time=spread_time=total_time=quote_time
    if odds_context and odds_context.get("status")!="unavailable":
        provider=odds_context.get("source") or odds_context.get("provider_name") or quote_source
        ml_book=odds_context.get("moneyline_bookmaker")
        spread_book=odds_context.get("spread_bookmaker")
        total_book=odds_context.get("total_bookmaker")
        ml_source=f"{provider} ({ml_book})" if ml_book else provider
        spread_source=f"{provider} ({spread_book})" if spread_book else provider
        total_source=f"{provider} ({total_book})" if total_book else provider
        ml_time=odds_context.get("moneyline_last_updated")
        spread_time=odds_context.get("spread_last_updated")
        total_time=odds_context.get("total_last_updated")
    from betting_engine.integrations import evaluate_two_way_market,evaluate_market_set
    calibration_ready=False  # No qualified, time-ordered NBA market calibration ledger is currently certified.
    shared_decisions=evaluate_market_set([
        evaluate_two_way_market(
            sport="NBA",event=f"{w.name} at {h.name}",market="moneyline",line=None,
            selection_a=f"{h.name} moneyline",probability_a=r["home_win"]/100,odds_a=a.home_ml_odds,
            selection_b=f"{w.name} moneyline",probability_b=r["away_win"]/100,odds_b=a.away_ml_odds,
            sportsbook=ml_source,quoted_at=ml_time,data_ready=data_ready,
            availability_confirmed=availability_confirmed,calibration_ready=calibration_ready,
            notes=availability_reason,
        ),
        evaluate_two_way_market(
            sport="NBA",event=f"{w.name} at {h.name}",market="spread",line=a.spread,
            selection_a=f"{h.name} {a.spread:+g}" if a.spread is not None else f"{h.name} spread",
            probability_a=r["home_cover"]/100,odds_a=home_spread_price,
            selection_b=f"{w.name} {-a.spread:+g}" if a.spread is not None else f"{w.name} spread",
            probability_b=r["away_cover"]/100,odds_b=away_spread_price,
            push_probability=r["spread_push"]/100,sportsbook=spread_source,quoted_at=spread_time,
            data_ready=data_ready,availability_confirmed=availability_confirmed,
            calibration_ready=calibration_ready,notes=availability_reason,
        ) if a.spread is not None else None,
        evaluate_two_way_market(
            sport="NBA",event=f"{w.name} at {h.name}",market="total",line=a.total,
            selection_a="Over",probability_a=r["over"]/100,odds_a=over_price,
            selection_b="Under",probability_b=r["under"]/100,odds_b=under_price,
            push_probability=r["total_push"]/100,sportsbook=total_source,quoted_at=total_time,
            data_ready=data_ready,availability_confirmed=availability_confirmed,
            calibration_ready=calibration_ready,notes=availability_reason,
        ) if a.total is not None else None,
    ])
    print("\nSHARED BETTING ENGINE — NBA BET/PASS GATES")
    print(json.dumps(shared_decisions,indent=2))

    print("\nDOUG'S ELITE NBA SIMULATOR\n========================="); print(f"{w.name} at {h.name}")
    for t in (h,w): print(f"{t.name}: GP {t.games_played} | Pace {t.pace:.1f} | ORtg {t.off_rating:.1f} | DRtg {t.def_rating:.1f} | eFG {t.efg_pct:.3f} | TOV {t.tov_pct:.3f} | ORB {t.orb_pct:.3f} | FT rate {t.ft_rate:.3f} | 3PA rate {t.three_pa_rate if t.three_pa_rate is not None else float('nan'):.3f}")
    print(f"Projected pace {r['pace']:.1f} | Score {h.name} {r['home_points']:.1f} - {w.name} {r['away_points']:.1f}")
    print(f"Projected total {r['total_points']:.1f} | Home margin {r['home_margin']:+.1f}")
    print(f"Trials {r['trials']:,} | Seed {r['seed']} | Margin SD {r['margin_sd']:.1f}")
    print(f"Schedule adjustments: home {r['home_rest_adjustment']:+.2f} pts | away {r['away_rest_adjustment']:+.2f} pts | home court {r['home_court_points']:+.2f} pts")
    if schedule_context: print(f"ESPN schedule: event {schedule_context['event']['event_id']} | {schedule_context['event']['date']} | neutral site {schedule_context['event']['neutral_site']}")
    if odds_context and odds_context.get("status")=="unavailable": print("ESPN BET comparison: UNAVAILABLE — no verified ESPN BET market was posted; model-only probabilities follow.")
    if odds_context and odds_context.get("source")=="ESPN BET via ESPN Core API" and odds_context.get("status")!="unavailable":
        print(f"ESPN BET odds snapshot: {odds_context.get('retrieved_at')} | provider {odds_context.get('provider_name')} ({odds_context.get('provider_id')})")
        print(f"ESPN BET opening lines: home spread {odds_context.get('opening_home_spread')} | total {odds_context.get('opening_total')} | home ML {odds_context.get('opening_home_ml_odds')} | away ML {odds_context.get('opening_away_ml_odds')}")
        print(f"ESPN BET current lines: home spread {odds_context.get('home_spread')} | total {odds_context.get('total')} | home ML {odds_context.get('home_ml_odds')} | away ML {odds_context.get('away_ml_odds')}")
        print(f"Automatic rest: home {schedule_context['home_rest_days']} days | away {schedule_context['away_rest_days']} days")
        if schedule_context.get("home_travel_miles") is not None or schedule_context.get("away_travel_miles") is not None:
            print(f"Approximate arena travel: home {schedule_context.get('home_travel_miles', 'n/a')} miles | away {schedule_context.get('away_travel_miles', 'n/a')} miles")
        for warning in schedule_context["warnings"]: print(f"DATA WARNING: {warning}")
    if injury_context and injury_context.get("report_url"):
        print(f"Official NBA injury report: {injury_context['report_url']}")
        for team_code in injury_context["teams"]:
            listed=[row for row in injury_context["player_statuses"] if row["team"]==team_code]; counts={}
            for row in listed: counts[row["status"]]=counts.get(row["status"],0)+1
            print(f"Injury report {team_code}: {len(listed)} player rows | {counts or 'no player rows listed'}")
        for team_code,status in injury_context["team_submission"].items(): print(f"INJURY WARNING: {team_code} report status: {status}")
        for row in injury_context["player_statuses"]:
            if row["status"] in ("Questionable","Doubtful"): print(f"AVAILABILITY WARNING: {row['team']} {row['player']} — {row['status']} ({row['reason']})")
        for warning in injury_context["warnings"]: print(f"INJURY NOTE: {warning}")
    ml_pick=h.name if r["home_win"]>=55 else (w.name if r["away_win"]>=55 else "PASS — no 55% win-probability edge")
    print(f"\nMONEYLINE: {h.name} win {r['home_win']:.2f}% | {w.name} win {r['away_win']:.2f}% | tie after OT {r['win_tie']:.2f}%")
    print(f"95% Monte Carlo interval: home {r['home_win_ci'][0]:.2f}-{r['home_win_ci'][1]:.2f}% | away {r['away_win_ci'][0]:.2f}-{r['away_win_ci'][1]:.2f}%")
    print(f"Moneyline pick: {ml_pick}")
    if a.home_ml_odds is not None:
        market=no_vig_probabilities(a.home_ml_odds,a.away_ml_odds)
        print("No-vig moneyline market: home {0:.2f}% | away {1:.2f}% | hold {2:.2f}%".format(market["home"]*100,market["away"]*100,market["market_hold"]*100))
        print("Model minus ESPN BET no-vig edge: home {0:+.2f} pp | away {1:+.2f} pp".format(r["home_win"]-market["home"]*100,r["away_win"]-market["away"]*100))
        print("Moneyline EV per $100 risked: home {0:+.2f} | away {1:+.2f}".format(expected_value_per_100(r["home_win"]/100,a.home_ml_odds),expected_value_per_100(r["away_win"]/100,a.away_ml_odds)))
    if a.spread is not None:
        hp=_decision(r["home_cover"],r["spread_edge_points"]); apick=_decision(r["away_cover"],-r["spread_edge_points"])
        print(f"\nSPREAD {a.spread:+.1f}: {h.name} cover {r['home_cover']:.2f}% | {w.name} cover {r['away_cover']:.2f}% | push {r['spread_push']:.2f}%")
        print(f"Home spread edge {r['spread_edge_points']:+.1f} pts | {h.name}: {hp} | {w.name}: {apick}")
        print(f"95% Monte Carlo interval: home {r['home_cover_ci'][0]:.2f}-{r['home_cover_ci'][1]:.2f}% | away {r['away_cover_ci'][0]:.2f}-{r['away_cover_ci'][1]:.2f}%")
        if home_spread_price is not None and away_spread_price is not None:
            spread_market=no_vig_probabilities(home_spread_price,away_spread_price)
            print("No-vig spread market: home {0:.2f}% | away {1:.2f}% | hold {2:.2f}%".format(spread_market["home"]*100,spread_market["away"]*100,spread_market["market_hold"]*100))
            print("Model minus sportsbook no-vig edge: home {0:+.2f} pp | away {1:+.2f} pp".format(r["home_cover"]-spread_market["home"]*100,r["away_cover"]-spread_market["away"]*100))
            print("Spread EV per $100 risked: home {0:+.2f} | away {1:+.2f}".format(expected_value_per_100(r["home_cover"]/100,home_spread_price,r["spread_push"]/100),expected_value_per_100(r["away_cover"]/100,away_spread_price,r["spread_push"]/100)))
        else:
            print("Spread price comparison: unavailable — enter or fetch both current side prices.")
    if a.total is not None:
        over_dec=_decision(r["over"],r["total_edge_points"]); under_dec=_decision(r["under"],-r["total_edge_points"])
        print(f"\nTOTAL {a.total:.1f}: Over {r['over']:.2f}% | Under {r['under']:.2f}% | push {r['total_push']:.2f}%")
        print(f"Model total edge {r['total_edge_points']:+.1f} pts | Over: {over_dec} | Under: {under_dec}")
        print(f"95% Monte Carlo interval: over {r['over_ci'][0]:.2f}-{r['over_ci'][1]:.2f}% | under {r['under_ci'][0]:.2f}-{r['under_ci'][1]:.2f}%")
        if over_price is not None and under_price is not None:
            total_market=no_vig_probabilities(over_price,under_price)
            print("No-vig total market: over {0:.2f}% | under {1:.2f}% | hold {2:.2f}%".format(total_market["home"]*100,total_market["away"]*100,total_market["market_hold"]*100))
            print("Model minus sportsbook no-vig edge: over {0:+.2f} pp | under {1:+.2f} pp".format(r["over"]-total_market["home"]*100,r["under"]-total_market["away"]*100))
            print("Total EV per $100 risked: over {0:+.2f} | under {1:+.2f}".format(expected_value_per_100(r["over"]/100,over_price,r["total_push"]/100),expected_value_per_100(r["under"]/100,under_price,r["total_push"]/100)))
        else:
            print("Total price comparison: unavailable — enter or fetch both current side prices.")
    f=r["first_half"]
    print(f"\nFIRST HALF projected score: {h.name} {f['home_avg']:.1f} - {w.name} {f['away_avg']:.1f} | Total {f['total_avg']:.1f}")
    print(f"First-half moneyline: {h.name} {f['home_win']:.2f}% (95% CI {f['home_win_ci'][0]:.2f}-{f['home_win_ci'][1]:.2f}%) | {w.name} {f['away_win']:.2f}% (95% CI {f['away_win_ci'][0]:.2f}-{f['away_win_ci'][1]:.2f}%) | tie {f['tie']:.2f}%")
    if a.spread is not None: print(f"First-half spread cover: home {f['home_cover']:.2f}% | away {f['away_cover']:.2f}% | push {f['spread_push']:.2f}%")
    if a.total is not None: print(f"First-half total: over {f['over']:.2f}% | under {f['under']:.2f}% | push {f['total_push']:.2f}%")
    print(f"\nTEAM COMPARISON: {h.name} vs {w.name}")
    for field,label in (("pace","Pace"),("off_rating","Offensive rating"),("def_rating","Defensive rating"),
                        ("efg_pct","eFG%"),("tov_pct","Turnover%"),("orb_pct","Offensive rebound%"),
                        ("ft_rate","Free-throw rate"),("three_pa_rate","3PA rate"),("fg3_pct","3P%"),
                        ("opp_efg_pct","Opponent eFG%"),("opp_tov_pct","Opponent turnover%"),
                        ("opp_orb_pct","Opponent ORB% allowed"),("opp_ft_rate","Opponent FT rate")):
        home_value=matchup_team_comparison["home"].get(field)
        away_value=matchup_team_comparison["away"].get(field)
        if home_value is not None and away_value is not None:
            suffix="%" if field.endswith("_pct") or field.endswith("_rate") else ""
            print(f"{label}: {h.abbreviation} {home_value:.1f}{suffix} | {w.abbreviation} {away_value:.1f}{suffix}")
    print(f"\nDATA: {meta.get('season','unknown')} | updated {meta.get('updated_at','unknown')}")
    historical_status=meta.get("historical_features",{})
    if historical_status.get("status") == "applied":
        print(f"HISTORICAL FEATURES: applied to {historical_status.get('teams_adjusted',0)} teams | as of {historical_status.get('as_of')} | max blend {historical_status.get('maximum_blend_weight',0)*100:.0f}%")
    else:
        print(f"HISTORICAL FEATURES: {historical_status.get('status','unavailable')} — {historical_status.get('reason','insufficient recent validated sample')}")
    print("Injury adjustment is manual unless an independently verified report is supplied.")
    print("Model status: estimates require out-of-sample backtesting before being treated as betting edges.")
    if a.json_output:
        payload={"team_comparison":matchup_team_comparison,"historical_context":historical_context,"home_team":h.abbreviation,"away_team":w.abbreviation,"game_date":a.game_date or (schedule_context or {}).get("event",{}).get("date",""),"season":meta.get("season"),"data_updated_at":meta.get("updated_at"),"spread_line":a.spread,"total_line":a.total,"home_rest":kwargs["home_rest"],"away_rest":kwargs["away_rest"],"home_travel_miles":kwargs["home_travel"],"away_travel_miles":kwargs["away_travel"],"home_injury_points":a.home_injury_points,"away_injury_points":a.away_injury_points,"schedule_context":schedule_context,"injury_context":injury_context,"odds_context":odds_context,"moneyline_pick":ml_pick,"home_ml_odds":a.home_ml_odds,"away_ml_odds":a.away_ml_odds,"spread_odds":a.spread_odds,"total_odds":a.total_odds,"home_spread_odds":home_spread_price,"away_spread_odds":away_spread_price,"over_odds":over_price,"under_odds":under_price,"result":r,"shared_betting_engine":shared_decisions,"availability_confirmed":availability_confirmed,"availability_reason":availability_reason,"availability_impact":availability_impact,"team_score_injury_adjustment_applied":availability_impact is not None or a.home_injury_points != 0 or a.away_injury_points != 0,"calibrated_availability_impact_applied":availability_impact is not None,"manual_injury_point_override_applied":a.home_injury_points != 0 or a.away_injury_points != 0,"data_ready":data_ready,"calibration_ready":calibration_ready}
        Path(a.json_output).write_text(json.dumps(payload,indent=2)+"\n",encoding="utf-8")
if __name__=="__main__": main()
