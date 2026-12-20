"""Props boards: every FanDuel prop line next to the player's hit rates and role flags.

Writes data/nfl_board.csv and data/nba_board.csv. Run after odds.py.
Flags are prompts to check, not verdicts: they point at role changes that
hit rates alone can hide (falling targets, lost snaps, a teammate just ruled out).
"""
import re
import warnings
warnings.filterwarnings("ignore", category=RuntimeWarning)
from pathlib import Path

import numpy as np
import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "data"

NFL_STATS = {"player_receptions": "REC", "player_receiving_yards": "REC_YDS",
             "player_rushing_yards": "RUSH_YDS", "player_passing_yards": "PASS_YDS",
             "player_rush_rec_yards": "RR_YDS", "player_passing_tds": "PASS_TD"}
NBA_STATS = {"player_points": "PTS", "player_rebounds": "REB", "player_assists": "AST",
             "player_threes": "3PM", "player_steals": "STL", "player_blocks": "BLK"}
# FanDuel Ontario NBA ladders
NBA_LADDER = {"PTS": [5, 10, 15, 20, 25, 30, 35, 40], "REB": [4, 6, 8, 10, 12, 14, 16],
              "AST": [2, 4, 6, 8, 10, 12, 14], "3PM": [1, 2, 3, 4, 5, 6],
              "STL": [1, 2, 3], "BLK": [1, 2, 3]}
NBA_TEAM = {"UTA": "UTAH", "SAS": "SA", "NOP": "NO", "GSW": "GS", "NYK": "NY", "WAS": "WSH"}


def key(name):
    s = str(name).lower()
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b\.?", "", s)
    return re.sub(r"[^a-z]", "", s)


def rates(vals, line):
    v = np.asarray(vals, dtype=float)
    v = v[~np.isnan(v)]
    n = len(v)
    if n == 0:
        return {}
    h = v >= line
    return {"L6": f"{int(h[:6].sum())}/{min(6, n)}", "L10": f"{int(h[:10].sum())}/{min(10, n)}",
            "Season": f"{int(h.sum())}/{n}", "Season %": round(h.mean() * 100),
            "L6 %": round(h[:6].mean() * 100), "Worst L10": float(v[:10].min()),
            "Last 6": " ".join(str(int(x)) for x in v[:6])}


def load_props(league):
    p = pd.read_csv(DATA / "fd_props.csv")
    p = p[(p.league == league) & (p.side == "over") & (p.period == "game")].copy()
    p["k"] = p.player.map(key)
    return p


def injured(path, team_col, name_col):
    try:
        inj = pd.read_csv(path)
    except Exception:
        return pd.DataFrame(columns=["team", "player"])
    inj = inj[inj.Status.astype(str).str.contains("Out|Doubtful", case=False)]
    return inj.rename(columns={team_col: "team", name_col: "player"})


# ---------------------------------------------------------------- NFL
FD_TO_NFL = {"LAR": "LA", "WSH": "WAS", "JAC": "JAX"}


def opponent(game, team):
    a, h = [FD_TO_NFL.get(x, x) for x in str(game).split(" @ ")]
    return h if a == team else a


def nfl_dvp(logs):
    """Per defense and position: average REC, REC_YDS, RUSH_YDS, RR_YDS allowed per game, last 6 games."""
    out, rows = {}, []
    for pos in ("WR", "TE", "RB"):
        g = logs[logs.pos == pos].groupby(["opp", "date"])[["REC", "REC_YDS", "RUSH_YDS", "RR_YDS"]].sum().reset_index()
        g = g.sort_values("date", ascending=False).groupby("opp").head(6)
        avg = g.groupby("opp")[["REC", "REC_YDS", "RUSH_YDS", "RR_YDS"]].mean()
        for st in avg.columns:
            rk = avg[st].rank(ascending=False, method="min").astype(int)
            for team in avg.index:
                out[(team, pos, st)] = (avg.loc[team, st], int(rk[team]))
                rows.append({"Defense": team, "Pos": pos, "Stat": st, "Allowed per game L6": round(avg.loc[team, st], 1), "Rank (1 = most allowed)": int(rk[team])})
    if rows:
        pd.DataFrame(rows).to_csv(DATA / "nfl_dvp.csv", index=False)
    return out
def nfl_flags(g, team_games):
    """g = one player's games, newest first. team_games = his team's dates, newest first."""
    flags = []
    if len(g) < 3:
        return flags
    if team_games and g.date.iloc[0] != team_games[0]:
        flags.append("missed last team game")
    snap = g.SNAP.astype(float).values
    tgt = g.TGT.astype(float).values
    car = g.RUSH_ATT.astype(float).values
    if len(g) >= 5:
        s2, s4 = np.nanmean(snap[:2]), np.nanmean(snap[2:6])
        if s4 - s2 >= 15:
            flags.append(f"snaps down ({s4:.0f}% to {s2:.0f}%)")
        if s2 - s4 >= 15:
            flags.append(f"snaps up ({s4:.0f}% to {s2:.0f}%), grade on new role")
        t2, t4 = np.nanmean(tgt[:2]), np.nanmean(tgt[2:6])
        if t4 >= 2.5 and t2 <= t4 * 0.5:
            flags.append(f"targets down ({t4:.1f} to {t2:.1f})")
        if t2 >= 3 and t2 >= t4 * 1.8:
            flags.append(f"targets up ({t4:.1f} to {t2:.1f}), grade on new role")
        c2, c4 = np.nanmean(car[:2]), np.nanmean(car[2:6])
        if c4 >= 6 and c2 <= c4 * 0.6:
            flags.append(f"carries down ({c4:.1f} to {c2:.1f})")
        if c2 >= 8 and c2 >= c4 * 1.6:
            flags.append(f"carries up ({c4:.1f} to {c2:.1f}), grade on new role")
    prior = np.nanmean(snap[1:5]) if len(snap) >= 3 else np.nan
    if not np.isnan(prior) and prior >= 50 and snap[0] < prior * 0.5:
        flags.append(f"snaps crashed last game ({snap[0]:.0f}% vs usual {prior:.0f}%), check for in game injury or benching")
    low = [i for i in range(min(6, len(g))) if snap[i] < 35]
    if low:
        flags.append(f"{len(low)} low snap game(s) in last 6, check before counting misses")
    return flags


def nfl_board():
    props = load_props("nfl")
    if props.empty:
        return
    logs = pd.concat([pd.read_csv(f) for f in sorted(DATA.glob("nfl_gamelog_*.csv"))])
    logs = logs[logs.season == logs.season.max()].copy()
    logs["k"] = logs.player.map(key)
    logs = logs.sort_values("date", ascending=False)
    team_dates = {t: list(d.date.drop_duplicates()) for t, d in logs.groupby("team")}
    inj = injured(DATA / "nfl_injuries.csv", "Team", "Player")
    # Only game designations count. Practice only entries (DNP, Limited) with no
    # designation mean the player is expected to play.
    try:
        allinj = pd.read_csv(DATA / "nfl_injuries.csv")
        desig = {r.Player: r.Status for r in allinj.itertuples() if r.Status in ("Questionable", "Doubtful", "Out")}
    except Exception:
        desig = {}
    dvp = nfl_dvp(logs)
    out_by_team = inj.groupby("team").apply(
        lambda d: [f"{r.player} ({r.Pos})" for r in d.itertuples() if r.Pos in ("QB", "RB", "WR", "TE")]
    ).to_dict() if not inj.empty else {}
    rows = []
    for (k, mk), grp in props[props.market.isin(NFL_STATS)].groupby(["k", "market"]):
        g = logs[logs.k == k]
        if g.empty:
            continue
        stat = NFL_STATS[mk]
        team = g.team.iloc[0]
        flags = nfl_flags(g, team_dates.get(team, []))
        own = desig.get(g.player.iloc[0])
        if own:
            flags.insert(0, f"GAME STATUS: {own}")
        mates = [m for m in out_by_team.get(team, []) if not m.startswith(g.player.iloc[0])]
        if mates:
            flags.append("teammates out: " + ", ".join(mates[:4]))
        for r in grp.itertuples():
            line = r.rung
            if pd.isna(line):
                continue
            opp = opponent(r.game, team)
            pos = g.pos.iloc[0]
            d = dvp.get((opp, pos, stat))
            row = {"Game": r.game, "Player": r.player, "Team": team, "Pos": pos, "Opp": opp,
                   "Opp allows to pos (rank, 1 = most)": f"{d[0]:.1f} ({d[1]})" if d else "",
                   "Leg": f"{int(line)}+ {stat}", "Price": r.decimal, "FD implied %": round(100 / r.decimal),
                   "Main line": r.main, "Snaps last 6": " ".join(str(int(x)) for x in g.SNAP.fillna(0).values[:6]),
                   "Targets last 6": " ".join(str(int(x)) for x in g.TGT.fillna(0).values[:6]),
                   "Flags": "; ".join(flags)}
            row.update(rates(g[stat].values, line))
            rows.append(row)
    if rows:
        b = pd.DataFrame(rows).sort_values(["Game", "Player", "Leg"])
        b.to_csv(DATA / "nfl_board.csv", index=False)
        print(f"nfl board: {len(b)} lines")


# ---------------------------------------------------------------- NBA
def nba_board():
    props = load_props("nba")
    if props.empty:
        return
    raw = pd.read_csv(DATA / "nba_raw.csv", low_memory=False)
    raw = raw[(raw.season == raw.season.max()) & (raw.MIN > 0)].copy()
    raw["k"] = raw.player.map(key)
    raw = raw.sort_values("date", ascending=False)
    team_dates = {t: list(d.date.drop_duplicates()) for t, d in raw.groupby("team")}
    inj = injured(DATA / "nba_injuries.csv", "Team", "Player")
    out_names = set(inj.player)
    try:
        ai = pd.read_csv(DATA / "nba_injuries.csv")
        q_names = set(ai[ai.Status == "Questionable"].Player)
    except Exception:
        q_names = set()
    try:
        ww = pd.read_csv(DATA / "nba_with_without.csv")
    except Exception:
        ww = pd.DataFrame()
    rows = []
    for (k, mk), grp in props[props.market.isin(NBA_STATS)].groupby(["k", "market"]):
        g = raw[raw.k == k]
        if g.empty:
            continue
        stat = NBA_STATS[mk]
        name, team = g.player.iloc[0], g.team.iloc[0]
        mins = g.MIN.astype(float).values
        flags = []
        if name in out_names:
            flags.append("LISTED OUT OR DOUBTFUL")
        elif name in q_names:
            flags.append("GAME STATUS: Questionable")
        td = team_dates.get(team, [])
        if td and g.date.iloc[0] != td[0]:
            flags.append("missed last team game")
        if len(mins) >= 4 and mins[1:6].mean() >= 20 and mins[0] < mins[1:6].mean() * 0.6:
            flags.append(f"short minutes last game ({mins[0]:.0f} vs usual {mins[1:6].mean():.0f}), check for in game injury, fouls or blowout")
        if len(mins) >= 8:
            m3, m7 = mins[:3].mean(), mins[3:10].mean()
            if m7 - m3 >= 5:
                flags.append(f"minutes down ({m7:.0f} to {m3:.0f})")
            if m3 - m7 >= 5:
                flags.append(f"minutes up ({m7:.0f} to {m3:.0f}), grade on new role")
        if "starter" in g and len(g) >= 4 and g.starter.iloc[0] != g.starter.iloc[1:4].mode().iloc[0]:
            flags.append("starter change" if g.starter.iloc[0] else "moved to bench")
        if not ww.empty:
            # only recent absences; older ones are already in the last 6
            w = ww[(ww.Team == team) & (ww.Teammate == name) & (ww["GP without"] >= 2) & (ww["GP without"] <= 8)]
            col = f"{stat} change"
            big = {"PTS": 3, "REB": 1.5, "AST": 1.5, "3PM": 0.7, "STL": 0.4, "BLK": 0.4}[stat]
            for _, r in w.iterrows():
                val = r.get(col)
                if pd.notna(val) and abs(val) >= big:
                    flags.append(f"{r.Injured} out: {stat} {val:+.1f} over {int(r['GP without'])} games without")
        for r in grp.itertuples():
            if pd.isna(r.rung) or int(r.rung) not in NBA_LADDER[stat]:
                continue
            row = {"Game": r.game, "Player": name, "Team": team, "Leg": f"{int(r.rung)}+ {stat}",
                   "Price": r.decimal, "FD implied %": round(100 / r.decimal),
                   "Min L5": round(mins[:5].mean(), 1), "Min floor L10": float(mins[:10].min()),
                   "Flags": "; ".join(flags)}
            row.update(rates(g[stat].values, r.rung))
            rows.append(row)
    if rows:
        b = pd.DataFrame(rows).sort_values(["Game", "Player", "Leg"])
        b.to_csv(DATA / "nba_board.csv", index=False)
        print(f"nba board: {len(b)} lines")


# ---------------------------------------------------------------- news and line moves
ESPN = {"nfl": "football/nfl", "nba": "basketball/nba"}


def espn_injuries():
    """ESPN injury list with the latest status note per player (free, no key)."""
    import requests
    for lg, path in ESPN.items():
        try:
            js = requests.get(f"https://site.api.espn.com/apis/site/v2/sports/{path}/injuries", timeout=30).json()
        except Exception as exc:
            print(f"espn {lg} injuries skipped: {exc!r}")
            continue
        rows = []
        for t in js.get("injuries", []):
            tname = t.get("displayName") or (t.get("team") or {}).get("abbreviation")
            for i in t.get("injuries", []):
                a = i.get("athlete") or {}
                rows.append({"Team": tname, "Player": a.get("displayName"),
                             "Pos": (a.get("position") or {}).get("abbreviation"),
                             "Status": i.get("status"), "Date": i.get("date"),
                             "Type": (i.get("type") or {}).get("description") if isinstance(i.get("type"), dict) else i.get("type"),
                             "Note": i.get("shortComment") or i.get("longComment")})
        if rows:
            pd.DataFrame(rows).to_csv(DATA / f"espn_injuries_{lg}.csv", index=False)
            print(f"espn {lg} injuries: {len(rows)}")


def espn_news():
    """Latest league news headlines (injury and role news shows up here first)."""
    import requests
    for lg, path in ESPN.items():
        try:
            js = requests.get(f"https://site.api.espn.com/apis/site/v2/sports/{path}/news", params={"limit": 100}, timeout=30).json()
        except Exception as exc:
            print(f"espn {lg} news skipped: {exc!r}")
            continue
        rows = [{"Published": a.get("published"), "Headline": a.get("headline"), "Summary": a.get("description")}
                for a in js.get("articles", [])]
        if rows:
            pd.DataFrame(rows).to_csv(DATA / f"espn_news_{lg}.csv", index=False)


def line_history():
    """Keep each run's main lines (7 days) so line moves are visible."""
    try:
        p = pd.read_csv(DATA / "fd_props.csv")
    except Exception:
        return
    p = p[(p.main == True) & (p.side == "over") & (p.period == "game")]
    p = p[["pulled_at", "league", "game", "starts_at", "player", "market", "line", "decimal"]]
    f = DATA / "fd_lines_history.csv"
    if f.exists():
        old = pd.read_csv(f)
        p = pd.concat([old, p]).drop_duplicates(["pulled_at", "player", "market"])
    cut = (pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=7)).isoformat()
    p = p[p.pulled_at.astype(str) >= cut[:19]]
    p.to_csv(f, index=False)
    # moves on today's main lines
    last = p.sort_values("pulled_at").groupby(["player", "market"])
    mv = last.agg(first_line=("line", "first"), last_line=("line", "last"),
                  first_seen=("pulled_at", "first"), last_seen=("pulled_at", "last"), game=("game", "last")).reset_index()
    mv = mv[mv.first_line != mv.last_line]
    mv.to_csv(DATA / "fd_line_moves.csv", index=False)


def build():
    for f in (espn_injuries, espn_news, line_history):
        try:
            f()
        except Exception as exc:
            print(f"{f.__name__} skipped: {exc!r}")
    for f in (nfl_board, nba_board):
        try:
            f()
        except Exception as exc:
            print(f"{f.__name__} skipped: {exc!r}")


if __name__ == "__main__":
    build()
