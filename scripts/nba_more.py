"""Extra NBA tables built from the ESPN box scores already stored in data/nba_raw.csv
(plus tonight's scoreboard and referee crews from the same free ESPN feed).

Writes to the data folder:
  nba_with_without.csv  teammates' numbers with and without each injured rotation player
  nba_minutes.csv       minutes average, floor, swing, blowout drop and foul trouble per player
  nba_shot_share.csv    share of team shots and usage (season vs last 5)
  nba_team_context.csv  pace, turnovers, steals, rebound chances per team (season and last 10)
  nba_dvp.csv           what each defense allows to opposing starters by position (G, F, C)
  nba_refs.csv          referee tendencies (free throws, fouls, points vs league average)
  nba_tonight.csv       tonight's games: implied totals, pace, fatigue, road trip and referee crew
Every table is built separately, so one failing never blocks the others.
"""
import datetime as dt

import pandas as pd
import requests

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
HEADERS = {"User-Agent": "Mozilla/5.0 (personal stats sheet)"}
ALLSTAR = ["STARS", "STRIPES", "WORLD", "USA", "TEAM", "EAST", "WEST", "LEBRON", "GIANNIS", "DURANT",
           "STEPH", "CHUCK", "SHAQ", "KENNY", "CANDACE", "RISING", "FUTURE", "CELEB"]
STATS = ["MIN", "PTS", "REB", "AST", "3PM", "STL", "BLK", "FGA"]


def _get(url):
    try:
        r = requests.get(url, headers=HEADERS, timeout=40)
        return r.json() if r.status_code == 200 else None
    except Exception:
        return None


def _group(p):
    p = str(p).split("-")[0].upper()
    return "C" if p == "C" else ("G" if p in ("PG", "SG", "G") else "F")


def _season(raw):
    d = raw[~raw.team.isin(ALLSTAR)].copy()
    d = d[d.season == d.season.max()]
    d["date"] = pd.to_datetime(d.date)
    for c in ["FGM", "OREB", "DREB", "PF", "PM"]:
        if c not in d.columns:
            d[c] = None
        d[c] = pd.to_numeric(d[c], errors="coerce")
    return d


def _team_games(d):
    """One row per team per game with team totals."""
    agg = {c: "sum" for c in ["PTS", "REB", "AST", "3PM", "STL", "BLK", "TOV", "FGA", "FTA", "FG3A",
                              "FGM", "OREB", "DREB", "PF"]}
    t = d.groupby(["game_id", "date", "team", "opp", "home"]).agg(agg).reset_index()
    for c in ["FGM", "OREB", "DREB", "PF"]:   # blank when the stored games predate these fields
        has = d.groupby(["game_id", "team"])[c].apply(lambda x: x.notna().any()).reset_index(name="ok")
        t = t.merge(has.rename(columns={"ok": f"has_{c}"}), on=["game_id", "team"], how="left")
        t.loc[~t[f"has_{c}"], c] = None
        t = t.drop(columns=f"has_{c}")
    o = t.rename(columns={c: f"opp_{c}" for c in agg}).rename(columns={"team": "opp", "opp": "team"})
    t = t.merge(o[["game_id", "team"] + [f"opp_{c}" for c in agg]], on=["game_id", "team"])
    # possessions: FGA minus offensive rebounds plus turnovers plus 0.44 of free throws
    oreb = t.OREB.fillna(t.FGA * 0.25 * 0.45)   # rough fallback before offensive rebounds are stored
    oo = t.opp_OREB.fillna(t.opp_FGA * 0.25 * 0.45)
    t["poss"] = ((t.FGA - oreb + t.TOV + 0.44 * t.FTA) + (t.opp_FGA - oo + t.opp_TOV + 0.44 * t.opp_FTA)) / 2
    return t


def with_without(d, injuries):
    """For each injured rotation player, his teammates' averages in games he played vs missed."""
    rows = []
    if injuries is None or not len(injuries):
        return pd.DataFrame()
    inj = injuries[injuries.Status.isin(["Out", "Doubtful", "Questionable"])]
    tg = d[["team", "game_id", "date"]].drop_duplicates()
    for r in inj.itertuples():
        me = d[(d.player == r.Player) & (d.team == r.Team)]
        if len(me) < 3 or me.MIN.mean() < 18:
            continue
        games = tg[(tg.team == r.Team) & (tg.date >= me.date.min())]
        played = set(me.game_id)
        missed = set(games.game_id) - played
        if len(missed) < 2:
            continue
        mates = d[(d.team == r.Team) & (d.player != r.Player) & d.game_id.isin(games.game_id)]
        for p, x in mates.groupby("player"):
            w, wo = x[x.game_id.isin(played)], x[x.game_id.isin(missed)]
            if len(wo) < 2 or len(w) < 2:
                continue
            row = {"Team": r.Team, "Injured": r.Player, "Status": r.Status, "Teammate": p,
                   "GP with": len(w), "GP without": len(wo)}
            for s in STATS:
                a, b = w[s].mean(), wo[s].mean()
                row[f"{s} with"], row[f"{s} without"] = round(a, 1), round(b, 1)
                row[f"{s} change"] = round(b - a, 1)
            rows.append(row)
    out = pd.DataFrame(rows)
    if len(out):
        out = out.sort_values(["Team", "Injured", "MIN change"], ascending=[True, True, False])
    return out


def minutes_table(d):
    rows = []
    for p, x in d.sort_values("date").groupby("player"):
        if len(x) < 5:
            continue
        m = x.MIN
        close, blow = x[(x.team_pts - x.opp_pts).abs() < 15], x[(x.team_pts - x.opp_pts).abs() >= 15]
        pf = x.PF.dropna()
        rows.append({
            "Player": p, "Team": x.team.iloc[-1], "Pos": x.pos.iloc[-1], "GP": len(x),
            "Starts L5": int(x.starter.tail(5).sum()),
            "MIN avg": round(m.mean(), 1), "MIN L5": round(m.tail(5).mean(), 1),
            "MIN floor (worst 10%)": round(m.quantile(0.1), 1), "MIN swing (std)": round(m.std(), 1),
            "Games 30+ MIN %": int((m >= 30).mean() * 100),
            "MIN close games": round(close.MIN.mean(), 1) if len(close) else None,
            "MIN blowouts 15+": round(blow.MIN.mean(), 1) if len(blow) else None,
            "Blowout games": len(blow),
            "Fouls per game": round(pf.mean(), 1) if len(pf) else None,
            "Games 5+ fouls %": int((pf >= 5).mean() * 100) if len(pf) else None,
            "Plus minus avg": round(x.PM.dropna().mean(), 1) if x.PM.notna().any() else None,
        })
    out = pd.DataFrame(rows)
    if len(out):
        out["Blowout MIN drop"] = (out["MIN close games"] - out["MIN blowouts 15+"]).round(1)
    return out.sort_values(["Team", "MIN avg"], ascending=[True, False]) if len(out) else out


def shot_share(d):
    tg = d.groupby(["game_id", "team"]).agg(tFGA=("FGA", "sum"), tFTA=("FTA", "sum"),
                                            tTOV=("TOV", "sum"), tFG3A=("FG3A", "sum")).reset_index()
    x = d.merge(tg, on=["game_id", "team"])
    x["use"] = x.FGA + 0.44 * x.FTA + x.TOV
    x["tuse"] = x.tFGA + 0.44 * x.tFTA + x.tTOV
    rows = []
    for p, y in x.sort_values("date").groupby("player"):
        if len(y) < 5:
            continue
        l5 = y.tail(5)

        def sh(a, b):
            return round(a.sum() / b.sum() * 100, 1) if b.sum() else None
        rows.append({"Player": p, "Team": y.team.iloc[-1], "GP": len(y),
                     "Shot share %": sh(y.FGA, y.tFGA), "Shot share L5 %": sh(l5.FGA, l5.tFGA),
                     "3PA share %": sh(y.FG3A, y.tFG3A), "3PA share L5 %": sh(l5.FG3A, l5.tFG3A),
                     "Usage %": sh(y.use, y.tuse), "Usage L5 %": sh(l5.use, l5.tuse)})
    out = pd.DataFrame(rows)
    if len(out):
        out["Usage change"] = (out["Usage L5 %"] - out["Usage %"]).round(1)
        out = out.sort_values(["Team", "Usage %"], ascending=[True, False])
    return out


def team_context(t):
    def summ(x):
        g = x.groupby("team")
        out = pd.DataFrame({
            "Pace": g.poss.mean().round(1),
            "TOV per game": g.TOV.mean().round(1),
            "Opp TOV forced": g.opp_TOV.mean().round(1),
            "STL per game": g.STL.mean().round(1),
            "Opp STL allowed": g.opp_STL.mean().round(1),
            "Missed FG per game": (g.FGA.mean() - g.FGM.mean()).round(1),
            "Opp missed FG per game": (g.opp_FGA.mean() - g.opp_FGM.mean()).round(1),
            "OREB %": (g.OREB.sum() / (g.OREB.sum() + g.opp_DREB.sum()) * 100).round(1),
            "DREB %": (g.DREB.sum() / (g.DREB.sum() + g.opp_OREB.sum()) * 100).round(1),
            "3PA per game": g.FG3A.mean().round(1),
            "Opp 3PA allowed": g.opp_FG3A.mean().round(1),
            "Fouls per game": g.PF.mean().round(1),
        })
        out["Rebound chances"] = out["Missed FG per game"] + out["Opp missed FG per game"]
        return out
    s = summ(t)
    last = summ(t.sort_values("date").groupby("team").tail(10)).add_suffix(" L10")
    s["Pace rank"] = s.Pace.rank(ascending=False, method="min")
    s["TOV rank (1 = most giveaways)"] = s["TOV per game"].rank(ascending=False, method="min")
    s["Rebound chances rank"] = s["Rebound chances"].rank(ascending=False, method="min")
    out = s.join(last[["Pace L10", "TOV per game L10", "Rebound chances L10"]])
    out.index.name = "Team"
    return out.reset_index()


def dvp(d):
    """Per game averages allowed to opposing starters by position group; rank 1 = most allowed (best matchup)."""
    st = d[d.starter == 1].copy()
    st["grp"] = st.pos.map(_group)
    per = st.groupby(["opp", "game_id", "date", "grp"])[["PTS", "REB", "AST", "3PM", "STL", "BLK"]].sum().reset_index()
    nst = st.groupby(["opp", "game_id", "grp"]).size().rename("n").reset_index()
    per = per.merge(nst, on=["opp", "game_id", "grp"])
    for c in ["PTS", "REB", "AST", "3PM", "STL", "BLK"]:
        per[c] = per[c] / per.n          # per starter at that spot
    rows = []
    for (team, grp), x in per.groupby(["opp", "grp"]):
        l10 = x.sort_values("date").tail(10)
        row = {"Defense": team, "Vs starting": grp, "Games": len(x)}
        for c in ["PTS", "REB", "AST", "3PM", "STL", "BLK"]:
            row[f"{c} allowed"] = round(x[c].mean(), 1)
            row[f"{c} allowed L10"] = round(l10[c].mean(), 1)
        rows.append(row)
    out = pd.DataFrame(rows)
    for c in ["PTS", "REB", "AST", "3PM"]:
        out[f"{c} rank"] = out.groupby("Vs starting")[f"{c} allowed"].rank(ascending=False, method="min").astype(int)
    return out.sort_values(["Vs starting", "PTS rank"])


def refs_table(refs, t):
    """Each referee's games vs league average: free throws, fouls and points per game (both teams)."""
    g = t[t.home == 1][["game_id", "FTA", "opp_FTA", "PF", "opp_PF", "PTS", "opp_PTS", "poss"]].copy()
    g["FTA_g"] = g.FTA + g.opp_FTA
    g["PF_g"] = g.PF + g.opp_PF
    g["PTS_g"] = g.PTS + g.opp_PTS
    lg = g[["FTA_g", "PF_g", "PTS_g", "poss"]].mean()
    x = refs.merge(g, on="game_id")
    out = x.groupby("ref").agg(Games=("game_id", "nunique"), FTA=("FTA_g", "mean"), PF=("PF_g", "mean"),
                               PTS=("PTS_g", "mean"), Pace=("poss", "mean"))
    out = out[out.Games >= 5]
    res = pd.DataFrame({"Games": out.Games,
                        "FTA per game vs avg": (out.FTA - lg.FTA_g).round(1),
                        "Fouls per game vs avg": (out.PF - lg.PF_g).round(1),
                        "Points per game vs avg": (out.PTS - lg.PTS_g).round(1),
                        "Pace vs avg": (out.Pace - lg.poss).round(1)})
    res.index.name = "Referee"
    return res.reset_index().sort_values("FTA per game vs avg", ascending=False)


def _spread_for(team, fav):
    """ESPN odds text like 'DEN -5.5' -> this team's spread."""
    try:
        side, num = str(fav).rsplit(" ", 1)
        v = float(num)
        return v if side == team else -v
    except Exception:
        return None


def tonight(d, t, reftab, today):
    sb = _get(BASE + f"/scoreboard?dates={today.strftime('%Y%m%d')}&limit=100") or {}
    ctx = t.groupby("team").poss.mean()
    sched = d[["team", "date", "home"]].drop_duplicates().sort_values("date")
    rows = []
    ref_lookup = reftab.set_index("Referee") if reftab is not None and len(reftab) else None
    for ev in sb.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        cs = comp.get("competitors") or []
        if len(cs) != 2:
            continue
        odds = (comp.get("odds") or [{}])[0]
        fav, total = odds.get("details") or "", odds.get("overUnder")
        crew = []
        js = _get(BASE + f"/summary?event={ev['id']}") or {}
        for o in (js.get("gameInfo") or {}).get("officials") or []:
            if o.get("displayName"):
                crew.append(o["displayName"])
        crew_note = {}
        if crew and ref_lookup is not None:
            known = [c for c in crew if c in ref_lookup.index]
            if known:
                k = ref_lookup.loc[known]
                crew_note = {"Crew FTA vs avg": round(k["FTA per game vs avg"].mean(), 1),
                             "Crew points vs avg": round(k["Points per game vs avg"].mean(), 1)}
        for a, b in ((cs[0], cs[1]), (cs[1], cs[0])):
            team, opp = a["team"]["abbreviation"], b["team"]["abbreviation"]
            sp = _spread_for(team, fav)
            implied = round(float(total) / 2 - sp / 2, 1) if (sp is not None and total) else None
            ts = sched[sched.team == team]
            past = ts[ts.date < pd.Timestamp(today)]
            last7 = int((past.date >= pd.Timestamp(today) - pd.Timedelta(days=7)).sum())
            b2b = bool(len(past) and (pd.Timestamp(today) - past.date.max()).days == 1)
            in4 = int((past.date >= pd.Timestamp(today) - pd.Timedelta(days=3)).sum())
            in6 = int((past.date >= pd.Timestamp(today) - pd.Timedelta(days=5)).sum())
            home_now = a.get("homeAway") == "home"
            trip = 0
            if not home_now:
                trip = 1
                for h in past.home[::-1]:
                    if h == 0:
                        trip += 1
                    else:
                        break
            tags = (["B2B"] if b2b else []) + (["3 in 4"] if in4 >= 2 else []) + (["4 in 6"] if in6 >= 3 else [])
            rows.append({"Team": team, "Opp": opp, "Home": "Y" if home_now else "",
                         "Spread": sp, "Total": total, "Implied points": implied,
                         "Team pace": round(ctx.get(team, float("nan")), 1),
                         "Opp pace": round(ctx.get(opp, float("nan")), 1),
                         "Matchup pace": round((ctx.get(team, float("nan")) + ctx.get(opp, float("nan"))) / 2, 1),
                         "Fatigue": ", ".join(tags), "Games last 7 days": last7,
                         "Road trip game #": trip or "", "Referees": ", ".join(crew), **crew_note})
    out = pd.DataFrame(rows)
    if len(out) and out["Implied points"].notna().any():
        out["Implied rank"] = out["Implied points"].rank(ascending=False, method="min")
    return out


def build(raw, data_dir, today=None):
    today = today or dt.datetime.now(dt.timezone(dt.timedelta(hours=-5))).date()
    d = _season(raw)
    t = _team_games(d)
    try:
        inj = pd.read_csv(data_dir / "nba_injuries.csv")
    except Exception:
        inj = None
    refs_path = data_dir / "nba_refs_games.csv"
    refs = pd.read_csv(refs_path, dtype={"game_id": str}) if refs_path.exists() else None
    reftab = None
    if refs is not None and len(refs):
        try:
            reftab = refs_table(refs.assign(game_id=refs.game_id.astype(str)), t.assign(game_id=t.game_id.astype(str)))
            reftab.to_csv(data_dir / "nba_refs.csv", index=False)
            print(f"nba_refs.csv: {len(reftab)} rows")
        except Exception as exc:
            print(f"nba_refs.csv skipped: {exc!r}")
    jobs = [("nba_with_without.csv", lambda: with_without(d, inj)),
            ("nba_minutes.csv", lambda: minutes_table(d)),
            ("nba_shot_share.csv", lambda: shot_share(d)),
            ("nba_team_context.csv", lambda: team_context(t)),
            ("nba_dvp.csv", lambda: dvp(d)),
            ("nba_tonight.csv", lambda: tonight(d, t, reftab, today))]
    for fname, fn in jobs:
        try:
            out = fn()
            out.to_csv(data_dir / fname, index=False)
            print(f"{fname}: {len(out)} rows")
        except Exception as exc:
            print(f"{fname} skipped: {exc!r}")
