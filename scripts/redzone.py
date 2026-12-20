"""Extra NFL tables from free sources (nflverse play by play and schedule, Open-Meteo weather).

Writes these files to the data folder:
  nfl_redzone_players.csv  red zone carries, targets and TDs per player
  nfl_redzone_teams.csv    red zone TD rate on offense and allowed on defense
  nfl_pace.csv             plays per game and pass rate (all plays and close games), offense and defense
  nfl_team_qb.csv          which QB actually played each game (most pass attempts), plus listed starters for coming games
  nfl_implied.csv          implied team totals for the coming week from the spread and total
  nfl_weather.csv          kickoff forecast for coming outdoor games (temperature, wind, gusts, rain, snow)

Red zone = any play snapped at the opponent's 20 or closer.
Inside 10 = opponent's 10 or closer. Regular season, current season only.
"""
import io

import pandas as pd
import requests

PBP_URL = ("https://github.com/nflverse/nflverse-data/releases/download/"
           "pbp/play_by_play_{season}.csv.gz")
STATS_URL = ("https://github.com/nflverse/nflverse-data/releases/download/"
             "stats_player/stats_player_week_{season}.csv")
COLS = ["game_id", "season_type", "week", "game_date", "posteam", "defteam", "yardline_100",
        "play_type", "rush_attempt", "pass_attempt", "rusher_player_id", "receiver_player_id",
        "rush_touchdown", "pass_touchdown", "fixed_drive", "fixed_drive_result",
        "two_point_attempt", "qb_kneel", "qb_spike", "qtr", "score_differential",
        "passer_player_id", "home_team", "away_team"]
GAMES_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
RECENT_GAMES = 4   # player window
RECENT_TEAM = 5    # team window


def _get(url, **kw):
    r = requests.get(url, timeout=300)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    comp = "gzip" if url.endswith(".gz") else None
    return pd.read_csv(io.BytesIO(r.content), low_memory=False, compression=comp, **kw)


def _names(season):
    """gsis player id -> (display name, position, latest team) from the weekly stats file."""
    st = _get(STATS_URL.format(season=season))
    if st is None or not len(st):
        return {}
    st = st.sort_values("week")
    last = st.groupby("player_id").tail(1)
    return {r.player_id: (r.player_display_name, r.position, r.team) for r in last.itertuples()}


def _player_table(p, names):
    """Count carries, targets and TDs per player, season and last RECENT_GAMES games."""
    runs = p[(p.rush_attempt == 1) & p.rusher_player_id.notna()]
    tgts = p[(p.pass_attempt == 1) & p.receiver_player_id.notna()]
    ev = pd.concat([
        pd.DataFrame({"pid": runs.rusher_player_id, "team": runs.posteam, "game_id": runs.game_id,
                      "date": runs.game_date, "yl": runs.yardline_100, "car": 1, "tgt": 0,
                      "td": runs.rush_touchdown.fillna(0)}),
        pd.DataFrame({"pid": tgts.receiver_player_id, "team": tgts.posteam, "game_id": tgts.game_id,
                      "date": tgts.game_date, "yl": tgts.yardline_100, "car": 0, "tgt": 1,
                      "td": tgts.pass_touchdown.fillna(0)}),
    ])
    rz = ev[ev.yl <= 20]
    if not len(rz):
        return pd.DataFrame()
    rz = rz.assign(car10=rz.car * (rz.yl <= 10), tgt10=rz.tgt * (rz.yl <= 10))
    # games played = games where the player touched the ball or was targeted anywhere on the field
    gp = ev.groupby("pid").game_id.nunique()
    recent_ids = (ev[["pid", "game_id", "date"]].drop_duplicates()
                  .sort_values("date").groupby("pid").tail(RECENT_GAMES))
    recent = rz.merge(recent_ids[["pid", "game_id"]], on=["pid", "game_id"])
    agg = dict(car="sum", tgt="sum", td="sum", car10="sum", tgt10="sum")
    s = rz.groupby("pid").agg(agg)
    r = recent.groupby("pid").agg(agg).add_prefix("L")
    out = s.join(r, how="left").fillna(0).astype(int)
    out["gp"] = gp.reindex(out.index).fillna(0).astype(int)
    # share of the team's red zone carries and targets (season)
    team_of = rz.sort_values("date").groupby("pid").team.last()
    out["team"] = team_of
    tc = rz.groupby("team").car.sum()
    tt = rz.groupby("team").tgt.sum()
    out["car_share"] = (out.car / out.team.map(tc)).fillna(0).mul(100).round(0).astype(int)
    out["tgt_share"] = (out.tgt / out.team.map(tt)).fillna(0).mul(100).round(0).astype(int)
    out = out.reset_index()
    out["player"] = out.pid.map(lambda i: names.get(i, (i, "", ""))[0])
    out["pos"] = out.pid.map(lambda i: names.get(i, ("", "", ""))[1])
    out = out[out.pos.isin(["QB", "RB", "WR", "TE", "FB"])]
    out = out.rename(columns={
        "team": "Team", "player": "Player", "pos": "Pos", "gp": "GP",
        "car": "RZ carries", "tgt": "RZ targets", "td": "RZ TDs",
        "car10": "Inside 10 carries", "tgt10": "Inside 10 targets",
        "car_share": "RZ carry share %", "tgt_share": "RZ target share %",
        "Lcar": f"RZ carries L{RECENT_GAMES}", "Ltgt": f"RZ targets L{RECENT_GAMES}",
        "Ltd": f"RZ TDs L{RECENT_GAMES}", "Lcar10": f"Inside 10 carries L{RECENT_GAMES}",
        "Ltgt10": f"Inside 10 targets L{RECENT_GAMES}"})
    keep = ["Team", "Player", "Pos", "GP", "RZ carries", "RZ targets", "RZ TDs",
            "Inside 10 carries", "Inside 10 targets", "RZ carry share %", "RZ target share %",
            f"RZ carries L{RECENT_GAMES}", f"RZ targets L{RECENT_GAMES}", f"RZ TDs L{RECENT_GAMES}",
            f"Inside 10 carries L{RECENT_GAMES}", f"Inside 10 targets L{RECENT_GAMES}"]
    out = out[keep]
    out = out[(out["RZ carries"] + out["RZ targets"]) > 0]
    return out.sort_values(["Team", "RZ carries", "RZ targets"], ascending=[True, False, False])


def _team_table(p):
    """Red zone trips and TD rate per drive, offense and defense, season and last RECENT_TEAM games."""
    d = p[p.posteam.notna() & p.fixed_drive.notna()]
    dr = (d.groupby(["game_id", "fixed_drive", "posteam", "defteam"])
           .agg(date=("game_date", "first"), best=("yardline_100", "min"),
                result=("fixed_drive_result", "first"))
           .reset_index())
    dr = dr[dr.best <= 20]
    dr["td"] = (dr.result == "Touchdown").astype(int)

    def rates(df, side):
        g = df.groupby(side).agg(trips=("td", "size"), tds=("td", "sum"),
                                 games=("game_id", "nunique"))
        g["pct"] = (g.tds / g.trips * 100).round(1)
        g["trips_pg"] = (g.trips / g.games).round(2)
        return g

    def recent(df, side):
        last = (df[[side, "game_id", "date"]].drop_duplicates()
                .sort_values("date").groupby(side).tail(RECENT_TEAM))
        return df.merge(last[[side, "game_id"]], on=[side, "game_id"])

    off, dfn = rates(dr, "posteam"), rates(dr, "defteam")
    off_r, dfn_r = rates(recent(dr, "posteam"), "posteam"), rates(recent(dr, "defteam"), "defteam")
    t = pd.DataFrame(index=sorted(set(off.index) | set(dfn.index)))
    t["Off RZ trips per game"] = off.trips_pg
    t["Off RZ TD %"] = off.pct
    t["Off RZ TD % rank"] = off.pct.rank(ascending=False, method="min")
    t[f"Off RZ TD % L{RECENT_TEAM}"] = off_r.pct
    t["Def RZ trips allowed per game"] = dfn.trips_pg
    t["Def RZ TD % allowed"] = dfn.pct
    # rank 1 = best defense (lowest TD rate allowed)
    t["Def RZ TD % rank"] = dfn.pct.rank(ascending=True, method="min")
    t[f"Def RZ TD % allowed L{RECENT_TEAM}"] = dfn_r.pct
    for c in ["Off RZ TD % rank", "Def RZ TD % rank"]:
        t[c] = t[c].astype("Int64")
    t.index.name = "Team"
    return t.reset_index()


# stadium coordinates by home team (for the weather forecast)
STADIUMS = {
    "ARI": (33.5276, -112.2626), "ATL": (33.7554, -84.4009), "BAL": (39.2780, -76.6227),
    "BUF": (42.7738, -78.7870), "CAR": (35.2258, -80.8528), "CHI": (41.8623, -87.6167),
    "CIN": (39.0955, -84.5161), "CLE": (41.5061, -81.6995), "DAL": (32.7473, -97.0945),
    "DEN": (39.7439, -105.0201), "DET": (42.3400, -83.0456), "GB": (44.5013, -88.0622),
    "HOU": (29.6847, -95.4107), "IND": (39.7601, -86.1639), "JAX": (30.3239, -81.6373),
    "KC": (39.0489, -94.4839), "LV": (36.0909, -115.1833), "LAC": (33.9535, -118.3392),
    "LA": (33.9535, -118.3392), "MIA": (25.9580, -80.2389), "MIN": (44.9737, -93.2581),
    "NE": (42.0909, -71.2643), "NO": (29.9511, -90.0812), "NYG": (40.8135, -74.0745),
    "NYJ": (40.8135, -74.0745), "PHI": (39.9008, -75.1675), "PIT": (40.4468, -80.0158),
    "SEA": (47.5952, -122.3316), "SF": (37.4030, -121.9700), "TB": (27.9759, -82.5033),
    "TEN": (36.1665, -86.7713), "WAS": (38.9076, -76.8645),
}
WEATHER_URL = ("https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}"
               "&hourly=temperature_2m,wind_speed_10m,wind_gusts_10m,precipitation_probability,"
               "precipitation,snowfall&temperature_unit=fahrenheit&wind_speed_unit=mph"
               "&precipitation_unit=inch&timezone=America%2FNew_York&forecast_days=16")


def _pace_table(p):
    """Plays per game and pass rate, offense and defense, season and last RECENT_TEAM games.
    Close games = score within 7 in quarters 1 to 3, which shows how a team calls plays when the score is not forcing it."""
    pl = p[p.play_type.isin(["pass", "run"]) & p.posteam.notna()].copy()
    pl["is_pass"] = (pl.play_type == "pass").astype(int)
    pl["close"] = ((pl.score_differential.abs() <= 7) & (pl.qtr <= 3)).astype(int)
    g = (pl.groupby(["game_id", "game_date", "posteam", "defteam"])
           .agg(plays=("is_pass", "size"), passes=("is_pass", "sum"),
                close_plays=("close", "sum"),
                close_passes=("is_pass", lambda x: int((x * pl.loc[x.index, "close"]).sum())))
           .reset_index())

    def summ(df, side):
        a = df.groupby(side).agg(games=("game_id", "nunique"), plays=("plays", "sum"), passes=("passes", "sum"),
                                 cp=("close_plays", "sum"), cpass=("close_passes", "sum"))
        return pd.DataFrame({"ppg": (a.plays / a.games).round(1),
                             "pass": (a.passes / a.plays * 100).round(1),
                             "close": (a.cpass / a.cp * 100).round(1)})

    def last(df, side):
        k = df.sort_values("game_date").groupby(side).tail(RECENT_TEAM)
        return summ(k, side)

    o, ol = summ(g, "posteam"), last(g, "posteam")
    d, dl = summ(g, "defteam"), last(g, "defteam")
    t = pd.DataFrame(index=sorted(set(o.index) | set(d.index)))
    t["Off plays per game"] = o.ppg
    t["Off plays rank"] = o.ppg.rank(ascending=False, method="min")
    t[f"Off plays per game L{RECENT_TEAM}"] = ol.ppg
    t["Pass rate %"] = o["pass"]
    t["Close game pass rate %"] = o.close
    t["Close game pass rate rank"] = o.close.rank(ascending=False, method="min")
    t[f"Close game pass rate % L{RECENT_TEAM}"] = ol.close
    t["Def plays faced per game"] = d.ppg
    t[f"Def plays faced per game L{RECENT_TEAM}"] = dl.ppg
    t["Opp pass rate faced %"] = d["pass"]
    for c in ["Off plays rank", "Close game pass rate rank"]:
        t[c] = t[c].astype("Int64")
    t.index.name = "Team"
    return t.reset_index()


def _qb_table(p, names, games, season, today):
    """QB who threw the most passes for each team in each played game, plus the listed starter for coming games."""
    pa = p[(p.pass_attempt == 1) & p.passer_player_id.notna()]
    c = pa.groupby(["game_id", "game_date", "week", "posteam", "defteam", "passer_player_id"]).size().rename("att").reset_index()
    tot = c.groupby(["game_id", "posteam"]).att.transform("sum")
    c["share"] = (c.att / tot * 100).round(0)
    top = c.sort_values("att", ascending=False).groupby(["game_id", "posteam"]).head(1).copy()
    top["QB"] = top.passer_player_id.map(lambda i: names.get(i, (i, "", ""))[0])
    # a second QB who threw 25%+ of the passes means a benching or an injury mid game
    two = c[(c.share >= 25)].groupby(["game_id", "posteam"]).passer_player_id.nunique()
    top["Split game"] = top.set_index(["game_id", "posteam"]).index.map(lambda k: "Y" if two.get(k, 1) > 1 else "")
    out = pd.DataFrame({"Season": season, "Week": top.week.astype(int), "Date": top.game_date,
                        "Team": top.posteam, "Opp": top.defteam, "QB": top.QB,
                        "Pass att": top.att, "Share of team att %": top.share.astype(int),
                        "Split game": top["Split game"], "Played": "Y"})
    up = games[(games.season == season) & games.home_score.isna() & (games.gameday >= today.isoformat())]
    if len(up):
        wk = up[up.week == up.week.min()]
        rows = []
        for r in wk.itertuples():
            for team, opp, qb in ((r.home_team, r.away_team, r.home_qb_name), (r.away_team, r.home_team, r.away_qb_name)):
                rows.append(dict(Season=season, Week=int(r.week), Date=r.gameday, Team=team, Opp=opp,
                                 QB="" if pd.isna(qb) else qb, Played="listed, check news"))
        out = pd.concat([out, pd.DataFrame(rows)], ignore_index=True)
    return out.sort_values(["Team", "Date"])


def _upcoming(games, season, today):
    up = games[(games.season == season) & games.home_score.isna() & (games.gameday >= today.isoformat())]
    return up[up.week == up.week.min()] if len(up) else up


def _implied(games, season, today):
    """Implied points for each team in the coming week. nflverse spread_line is positive when the home team is favoured."""
    rows = []
    for r in _upcoming(games, season, today).itertuples():
        if pd.isna(r.total_line) or pd.isna(r.spread_line):
            continue
        home = r.total_line / 2 + r.spread_line / 2
        away = r.total_line - home
        for team, opp, pts, fav in ((r.home_team, r.away_team, home, r.spread_line), (r.away_team, r.home_team, away, -r.spread_line)):
            rows.append({"Date": r.gameday, "Time ET": r.gametime, "Team": team, "Opp": opp,
                         "Home": "Y" if team == r.home_team else "", "Spread": -fav, "Total": r.total_line,
                         "Implied points": round(pts, 1)})
    t = pd.DataFrame(rows)
    if len(t):
        t["Implied rank"] = t["Implied points"].rank(ascending=False, method="min").astype(int)
    return t


def _weather(games, season, today):
    """Kickoff window forecast (kickoff to 3 hours after) for coming outdoor games, from Open-Meteo (free, no key)."""
    rows = []
    for r in _upcoming(games, season, today).itertuples():
        roof = "" if pd.isna(r.roof) else str(r.roof)
        base = {"Date": r.gameday, "Time ET": r.gametime, "Away": r.away_team, "Home": r.home_team,
                "Stadium": r.stadium, "Roof": roof or "retractable"}
        if roof in ("dome", "closed", "") or r.home_team not in STADIUMS or getattr(r, "location", "Home") == "Neutral":
            base["Impact"] = "Indoors or roof, no weather" if roof in ("dome", "closed", "") else "Neutral site, check manually"
            rows.append(base)
            continue
        lat, lon = STADIUMS[r.home_team]
        try:
            j = requests.get(WEATHER_URL.format(lat=lat, lon=lon), timeout=60).json()["hourly"]
            h = pd.DataFrame(j)
            h["time"] = pd.to_datetime(h.time)
            start = pd.Timestamp(f"{r.gameday} {r.gametime}")
            w = h[(h.time >= start.floor("h")) & (h.time <= start + pd.Timedelta(hours=3))]
            if not len(w):
                base["Impact"] = "Forecast not out yet"
                rows.append(base)
                continue
            temp, wind, gust = w.temperature_2m.min(), w.wind_speed_10m.max(), w.wind_gusts_10m.max()
            rain, pop, snow = w.precipitation.sum(), w.precipitation_probability.max(), w.snowfall.sum()
            flags = []
            if wind >= 15 or gust >= 25:
                flags.append("windy, hurts passing and kicking")
            if snow >= 0.5:
                flags.append("snow")
            elif rain >= 0.1 and pop >= 50:
                flags.append("rain")
            if temp <= 25:
                flags.append("very cold")
            base.update({"Temp F": round(temp), "Wind mph": round(wind), "Gusts mph": round(gust),
                         "Rain chance %": int(pop), "Rain inches": round(rain, 2), "Snow inches": round(snow, 1),
                         "Impact": ", ".join(flags) if flags else "minimal"})
        except Exception as exc:
            base["Impact"] = f"forecast failed: {exc.__class__.__name__}"
        rows.append(base)
    return pd.DataFrame(rows)


def build_redzone(season, data_dir):
    import datetime as dt
    today = dt.date.today()
    p = _get(PBP_URL.format(season=season), usecols=lambda c: c in COLS)
    if p is None or not len(p):
        print(f"red zone: no play by play for {season}")
        return
    p = p[(p.season_type == "REG") & (p.two_point_attempt.fillna(0) == 0)
          & (p.qb_kneel.fillna(0) == 0) & (p.qb_spike.fillna(0) == 0)]
    names = _names(season)
    players = _player_table(p, names)
    teams = _team_table(p)
    players.to_csv(data_dir / "nfl_redzone_players.csv", index=False)
    teams.to_csv(data_dir / "nfl_redzone_teams.csv", index=False)
    print(f"red zone: {len(players)} players, {len(teams)} teams, through {p.game_date.max()}")
    games = _get(GAMES_URL)
    # each extra table is separate so one failing never blocks the others
    jobs = [("nfl_pace.csv", lambda: _pace_table(p)),
            ("nfl_team_qb.csv", lambda: _qb_table(p, names, games, season, today)),
            ("nfl_implied.csv", lambda: _implied(games, season, today)),
            ("nfl_weather.csv", lambda: _weather(games, season, today))]
    for fname, fn in jobs:
        try:
            t = fn()
            t.to_csv(data_dir / fname, index=False)
            print(f"{fname}: {len(t)} rows")
        except Exception as exc:
            print(f"{fname} skipped: {exc!r}")
