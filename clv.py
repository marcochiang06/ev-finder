"""Closing line value (CLV) for your value bets (Marco, 5 Dec 2026).

Just before each logged value bet's game kicks off, this asks The Odds API for Pinnacle's
prices on that one game and market, removes the margin the same way the scan does, and saves
that fair price in bets.csv as the bet's closing odds. CLV % = your odds / fair closing odds - 1.
Beating the closing line on average is the best early sign that your edge is real.

The timed scans run it every 5 minutes, so you don't have to do anything. Each capture costs
about 1-3 credits (Pinnacle only, one game, one market), and only for games with an open value
bet kicking off in the next CLV_LEAD_MIN minutes (default 12). The last capture before kick-off
wins. By hand:  python3 clv.py            (capture now, for games starting soon)
                python3 clv.py --lead 60  (any game in the next hour)
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import betlog
import ev_finder as ef

# Market as logged -> Pinnacle markets to ask for (draw no bet and double chance can come from 1X2)
PIN_MARKETS = {
    "h2h": ["h2h"],
    "totals": ["totals", "alternate_totals"],
    "totals_corners": ["alternate_totals_corners"],
    "btts": ["btts"],
    "double_chance": ["h2h"],
    "draw_no_bet": ["h2h", "draw_no_bet"],
    "spreads": ["spreads", "alternate_spreads"],
}
FMT = "%Y-%m-%dT%H:%M:%SZ"


def split_selection(sel: str) -> tuple[str, float | None]:
    """'Under 3.5' -> ('Under', 3.5); 'Lakers -4.5' -> ('Lakers', -4.5); 'No' -> ('No', None)."""
    m = re.match(r"^(.*?)\s+([+-]?\d+(?:\.\d+)?)$", sel.strip())
    return (m.group(1), float(m.group(2))) if m else (sel.strip(), None)


def fair_closing(event: dict, market: str, selection: str) -> float | None:
    """Pinnacle's fair (no-margin) odds for one selection, using the scan's own maths."""
    name, point = split_selection(selection)
    fam = ef.family(market)
    mine = {"key": "_mine", "title": "mine",
            "markets": [{"key": fam, "outcomes": [{"name": name, "price": 2.0, "point": point}]}]}
    ev = {**event, "bookmakers": [b for b in event.get("bookmakers", []) if b["key"] == "pinnacle"] + [mine]}
    bets = ef.find_bets([ev], "pinnacle", ["_mine"], ef._env_setting("DEVIG", "power") or "power",
                        min_ev=-1e9, kelly_fraction=0, bankroll=0, max_kelly=0, min_odds=0, max_odds=1e9,
                        max_sharp_age=None, main_only=False, skip_quarter=False, max_ev=None,
                        long_odds=1e9, long_min_ev=-1e9)
    return bets[0].fair_odds if bets else None


def _sport_keys(key: str) -> list[str]:
    try:
        keys = ef.football_sport_keys(key, ef._env_setting("LEAGUES", "top5"))
    except Exception:  # noqa: BLE001
        keys = []
    return list(keys) + ["basketball_nba"]


def upcoming(key: str, lead_min: float) -> list[dict]:
    """Games kicking off in the next lead_min minutes (free: the events list costs no credits)."""
    now = datetime.now(timezone.utc)
    out = []
    for sport in _sport_keys(key):
        data = ef._api_get(f"/sports/{sport}/events", {
            "apiKey": key, "commenceTimeFrom": now.strftime(FMT),
            "commenceTimeTo": (now + timedelta(minutes=lead_min)).strftime(FMT)})
        out += data or []
    return out


def capture(log_path: Path, lead_min: float | None = None, key: str | None = None) -> list[str]:
    """Save Pinnacle's fair closing odds for open value bets kicking off soon. Returns report lines."""
    lead_min = float(os.environ.get("CLV_LEAD_MIN", "12")) if lead_min is None else lead_min
    rows = betlog.read_log(log_path)
    now = datetime.now(timezone.utc)
    todo = [r for r in rows if r["kind"] == "ev" and not r["result"] and r.get("event")
            and ef.family(r.get("market") or "") in PIN_MARKETS
            and now - betlog._ts(r["placed_at"]) < timedelta(days=3)]
    if not todo:
        return []
    key = key or ef.load_api_key()
    games = upcoming(key, lead_min)
    lines, changed = [], False
    for g in games:
        name = f"{g['home_team']} v {g['away_team']}"
        mine = [r for r in todo if ef._same_game(ef._teams(r["event"]), ef._teams(name))]
        if not mine:
            continue
        markets = sorted({m for r in mine for m in PIN_MARKETS[ef.family(r["market"])]})
        data = ef._api_get(f"/sports/{g['sport_key']}/events/{g['id']}/odds", {
            "apiKey": key, "bookmakers": "pinnacle", "markets": ",".join(markets),
            "oddsFormat": "decimal", "dateFormat": "iso"})
        if not data:
            lines.append(f"CLV: no Pinnacle prices for {name} yet")
            continue
        ko = ef.uk_time(g.get("commence_time"))[-5:]
        for r in mine:
            fair = fair_closing(data, r["market"], r["selection"])
            if fair is None:
                lines.append(f"CLV: #{r['id']} {name} {r['selection']}: Pinnacle has no price for it")
                continue
            r["closing_odds"] = f"{fair:.3f}"
            changed = True
            lines.append(f"CLV: #{r['id']} {ef.BOOK_NAMES.get(r['book'], r['book'])}"
                         f" {r['selection']} ({name}, {ko}): you {float(r['odds']):.2f}, "
                         f"Pinnacle fair close {fair:.2f}, CLV {betlog.clv_pct(r):+.1f}%")
    if changed:
        betlog.write_log(log_path, rows)
    return lines


def merge_closing(new_path: Path, log_path: Path) -> int:
    """Copy closing odds from new_path into log_path (bets logged meanwhile are kept). For the
    timed scan, which saves them to GitHub after pulling the latest bets.csv."""
    new = {r["id"]: r for r in betlog.read_log(new_path)}
    rows = betlog.read_log(log_path)
    n = 0
    for r in rows:
        c = new.get(r["id"])
        if c and c.get("closing_odds") and c.get("event") == r.get("event") \
                and c["closing_odds"] != r.get("closing_odds"):
            r["closing_odds"] = c["closing_odds"]
            n += 1
    if n:
        betlog.write_log(log_path, rows)
    return n


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--log", default=str(Path(__file__).resolve().parent / "bets.csv"))
    p.add_argument("--lead", type=float, help="minutes before kick-off to look ahead (default 12)")
    p.add_argument("--merge", metavar="CSV", help=argparse.SUPPRESS)
    a = p.parse_args(argv)
    if a.merge:
        print(f"CLV: {merge_closing(Path(a.merge), Path(a.log))} closing price(s) saved")
        return 0
    lines = capture(Path(a.log), a.lead)
    print("\n".join(lines) if lines else "CLV: no open value bets kicking off soon.")
    if lines and ef.CREDITS.get("remaining"):
        print(f"Credits left: {ef.CREDITS['remaining']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
