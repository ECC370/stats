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
    recent =
