"""FanDuel player prop prices from FD Odds API (free plan, 500 requests a day).

Writes:
  data/fd_props.csv   one row per player, market, line and side (main lines and X+ ladders)
  data/fd_debug.json  one raw sample response, so the format can be checked

Needs the FD_ODDS_KEY repository secret. Never breaks the rest of the update.
"""
import json
import math
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

BASE = "https://api.fdoddsapi.com"
DATA = Path(__file__).resolve().parent.parent / "data"
MAX_CALLS = 110          # per run; 4 runs a day stays under 500
WINDOW = {"nba": 36, "nfl": 96}   # hours ahead to look for games
calls = 0


def get(path, params=None):
    global calls
    if calls >= MAX_CALLS:
        raise RuntimeError("call budget used")
    calls += 1
    time.sleep(0.6)      # free plan allows about 2 a second
    r = requests.get(BASE + path, params=params or {},
                     headers={"x-api-key": os.environ["FD_ODDS_KEY"]}, timeout=30)
    if r.status_code >= 400:
        raise RuntimeError(f"{path} HTTP {r.status_code}: {r.text[:300]}")
    return r.json()


def items(js):
    """Pull the list out of a response whatever it is wrapped in."""
    if isinstance(js, list):
        return js
    if isinstance(js, dict):
        for k in ("data", "props", "markets", "events", "items", "results"):
            v = js.get(k)
            if isinstance(v, list):
                return v
            if isinstance(v, dict):
                inner = items(v)
                if inner:
                    return inner
    return []


def team(ev, side):
    t = ev.get(side) or (ev.get("event") or {}).get(side) or {}
    return t.get("abbreviation") or t.get("abbr") or t.get("name") if isinstance(t, dict) else t


def start(ev):
    t = ev.get("startsAt") or ev.get("starts_at") or (ev.get("event") or {}).get("startsAt")
    try:
        return datetime.fromisoformat(str(t).replace("Z", "+00:00"))
    except Exception:
        return None


def events(league):
    """Simplest call first; filter the time window here, not in the request."""
    now = datetime.now(timezone.utc)
    end = now + timedelta(hours=WINDOW[league])
    js = get("/v1/events", {"league": league, "limit": 100})
    keep = []
    for ev in items(js):
        t = start(ev)
        if ev.get("status") == "live":
            continue          # pregame prices only
        if t is None or now <= t <= end:
            keep.append(ev)
    return js, keep


def rows_from_props(js, league, ev, pulled):
    out = []
    game = f"{team(ev, 'away')} @ {team(ev, 'home')}"
    for p in items(js):
        if not isinstance(p, dict) or p.get("combo"):
            continue
        player = p.get("player")
        name = player.get("name") if isinstance(player, dict) else player
        sels = p.get("selections") or []
        sides = {s.get("side") for s in sels}
        for s in sels:
            line = s.get("line")
            pr = (s.get("prices") or [{}])[0]
            dec = s.get("decimal") or pr.get("decimal")
            if dec is None:
                continue
            if line is None:
                if "td" not in str(p.get("market")):
                    continue
                line = 0.5          # anytime / first / last TD: yes = 1+
            out.append({
                "pulled_at": pulled, "league": league,
                "event_id": ev.get("id"), "game": game,
                "starts_at": ev.get("startsAt") or ev.get("starts_at"),
                "player": name, "team": (player or {}).get("team") if isinstance(player, dict) else None,
                "market": p.get("market"), "period": p.get("period"),
                "side": "over" if s.get("side") in ("over", "yes") else s.get("side"), "line": line,
                # FanDuel shows 19.5 over as "20+"
                "rung": math.ceil(line) if s.get("side") in ("over", "yes") else None,
                "decimal": dec, "american": s.get("american") or pr.get("american"),
                "implied": s.get("implied") or pr.get("implied") or round(1 / dec, 4),
                "main": bool(s.get("main")),
                "changed_at": s.get("changedAt") or pr.get("changedAt"),
            })
    return out


def td_rows(js, ev, pulled):
    """Anytime TD scorer and similar player TD markets from the event odds feed."""
    out = []
    game = f"{team(ev, 'away')} @ {team(ev, 'home')}"
    data = js.get("data", js) if isinstance(js, dict) else js
    markets = data.get("markets", []) if isinstance(data, dict) else items(js)
    for m in markets:
        name = str(m.get("market", "")).lower()
        if "td" not in name and "touchdown" not in name:
            continue
        for s in m.get("selections", []):
            pr = (s.get("prices") or [{}])[0]
            dec = s.get("decimal") or pr.get("decimal")
            pl = s.get("player")
            who = pl.get("name") if isinstance(pl, dict) else (pl or s.get("name") or s.get("label") or s.get("side"))
            if dec:
                out.append({"pulled_at": pulled, "league": "nfl", "event_id": ev.get("id"), "game": game,
                            "player": who, "market": m.get("market"), "period": m.get("period"),
                            "side": s.get("side"), "line": s.get("line"), "decimal": dec,
                            "implied": pr.get("implied") or round(1 / dec, 4)})
    return out


def main():
    if not os.environ.get("FD_ODDS_KEY"):
        print("odds skipped: FD_ODDS_KEY secret not set")
        DATA.mkdir(exist_ok=True)
        (DATA / "fd_debug.json").write_text('{"error": "FD_ODDS_KEY secret not set"}')
        return
    pulled = datetime.now(timezone.utc).isoformat(timespec="seconds")
    rows, debug, td = [], {}, []
    try:
        mk = get("/v1/markets", {"sport": "football"})
        keys = [m.get("key") for m in items(mk) if isinstance(m, dict)]
        (DATA / "fd_market_keys.txt").write_text("\n".join(k for k in keys if k))
    except Exception as exc:
        debug["markets_error"] = repr(exc)
    for league in ("nba", "nfl"):
        try:
            raw, evs = events(league)
            debug.setdefault(f"{league}_events", raw)
            print(f"{league}: {len(evs)} games")
            for ev in evs:
                eid = ev.get("id")
                if not eid:
                    continue
                js = get(f"/v1/events/{eid}/props")
                debug.setdefault(f"{league}_props_sample", js)
                rows += rows_from_props(js, league, ev, pulled)
                if league == "nfl":
                    try:
                        oj = get(f"/v1/events/{eid}/odds", {"include": "alt"})
                        debug.setdefault("nfl_event_odds_sample", oj)
                        td += td_rows(oj, ev, pulled)
                    except Exception as exc:
                        debug["nfl_td_error"] = repr(exc)
        except Exception as exc:
            print(f"{league} odds stopped: {exc!r}")
            debug[f"{league}_error"] = repr(exc)
    DATA.mkdir(exist_ok=True)
    small = {k: (json.dumps(v)[:150_000] if not isinstance(v, str) else v) for k, v in debug.items()}
    (DATA / "fd_debug.json").write_text(json.dumps(small, indent=1))
    if td:
        pd.DataFrame(td).to_csv(DATA / "fd_td.csv", index=False)
        print(f"saved {len(td)} TD prices")
    if rows:
        df = pd.DataFrame(rows)
        df.to_csv(DATA / "fd_props.csv", index=False)
        print(f"saved {len(df)} prop prices, {calls} calls used")
    else:
        print(f"no prop rows, {calls} calls used; see data/fd_debug.json")
    try:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import board
        board.build()
    except Exception as exc:
        print(f"board skipped: {exc!r}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"odds failed: {exc!r}")
        (DATA / "fd_debug.json").write_text(json.dumps({"error": repr(exc)}))
    sys.exit(0)
