"""Red zone tables from nflverse play by play (free).

Writes two files to the data folder:
  nfl_redzone_players.csv  red zone carries, targets and TDs per player
  nfl_redzone_teams.csv    red zone TD rate on offense and allowed on defense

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
        "two_point_attempt", "qb_kneel", "qb_spike"]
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


def build_redzone(season, data_dir):
    p = _get(PBP_URL.format(season=season), usecols=lambda c: c in COLS)
    if p is None or not len(p):
        print(f"red zone: no play by play for {season}")
        return
    p = p[(p.season_type == "REG") & (p.two_point_attempt.fillna(0) == 0)
          & (p.qb_kneel.fillna(0) == 0) & (p.qb_spike.fillna(0) == 0)]
    players = _player_table(p, _names(season))
    teams = _team_table(p)
    players.to_csv(data_dir / "nfl_redzone_players.csv", index=False)
    teams.to_csv(data_dir / "nfl_redzone_teams.csv", index=False)
    print(f"red zone: {len(players)} players, {len(teams)} teams, through {p.game_date.max()}")
