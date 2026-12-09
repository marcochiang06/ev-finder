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
import csv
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
    "double_chance": ["h2h", "double_chance"],
    "draw_no_bet": ["h2h", "draw_no_bet"],
    "spreads": ["spreads", "alternate_spreads"],
}
FMT = "%Y-%m-%dT%H:%M:%SZ"


def split_selection(sel: str) -> tuple[str, float | None]:
    """'Under 3.5' -> ('Under', 3.5); 'Lakers -4.5' -> ('Lakers', -4.5); 'No' -> ('No', None)."""
    m = re.match(r"^(.*?)\s+([+-]?\d+(?:\.\d+)?)$", sel.strip())
    return (m.group(1), float(m.group(2))) if m else (sel.strip(), None)


def closing_prices(event: dict, market: str, selection: str, book: str | None = None) -> dict | None:
    """Closing prices for one selection, using the scan's own maths:
    fair = Pinnacle no-margin odds, pinnacle = Pinnacle's own price (0 if built from the 1X2),
    book = the price at `book` (Odds API key) or None if that book has no price for it."""
    name, point = split_selection(selection)
    fam = ef.family(market)
    mine = {"key": "_mine", "title": "mine",
            "markets": [{"key": fam, "outcomes": [{"name": name, "price": 2.0, "point": point}]}]}
    keep = {"pinnacle", book} if book else {"pinnacle"}
    ev = {**event, "bookmakers": [b for b in event.get("bookmakers", []) if b["key"] in keep] + [mine]}
    softs = ["_mine"] + ([book] if book else [])
    bets = ef.find_bets([ev], "pinnacle", softs, ef._env_setting("DEVIG", "power") or "power",
                        min_ev=-1e9, kelly_fraction=0, bankroll=0, max_kelly=0, min_odds=0, max_odds=1e9,
                        max_sharp_age=None, main_only=False, skip_quarter=False, max_ev=None,
                        long_odds=1e9, long_min_ev=-1e9)
    ref = next((b for b in bets if b.book == "_mine"), None)
    if ref is None:
        return None
    at_book = next((b for b in bets if b.book == book and b.market == ref.market
                    and b.selection == ref.selection and b.point == ref.point), None)
    return {"fair": ref.fair_odds, "pinnacle": ref.sharp_odds or 0.0,
            "book": at_book.odds if at_book else None}


def fair_closing(event: dict, market: str, selection: str) -> float | None:
    """Pinnacle's fair (no-margin) odds for one selection."""
    c = closing_prices(event, market, selection)
    return c["fair"] if c else None


LINES_FIELDS = ["bet_id", "captured_at", "kickoff", "sport", "event", "kind", "book", "market",
                "selection", "bet_odds", "book_close", "pinnacle_close", "pinnacle_fair_close",
                "clv_pct", "book_move_pct"]


def read_lines(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def write_lines(path: Path, rows: list[dict]) -> None:
    rows = sorted(rows, key=lambda r: int(r["bet_id"]) if str(r["bet_id"]).isdigit() else 0)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=LINES_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def _sport_keys(key: str) -> list[str]:
    try:
        keys = ef.football_sport_keys(key, ef._env_setting("LEAGUES", "top5"))
    except Exception:  # noqa: BLE001
        keys = []
    return list(keys) + ["basketball_nba", "americanfootball_nfl"]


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


def capture(log_path: Path, lead_min: float | None = None, key: str | None = None,
            lines_path: Path | None = None) -> list[str]:
    """Just before kick-off, save closing prices for your bets (backtesting data, Marco 5 Dec 2026):
    Pinnacle's fair close goes in bets.csv (closing_odds, gives CLV) and closing_lines.csv gets
    Pinnacle's price, its fair price and the closing price at the book you bet with.
    Value bets, plus cover singles with a market the feed has. Returns report lines."""
    lead_min = float(os.environ.get("CLV_LEAD_MIN", "12")) if lead_min is None else lead_min
    lines_path = lines_path or log_path.with_name("closing_lines.csv")
    rows = betlog.read_log(log_path)
    now = datetime.now(timezone.utc)
    todo = [r for r in rows if not r["result"] and r.get("event") and r.get("selection")
            and ef.family(r.get("market") or "") in PIN_MARKETS
            and now - betlog._ts(r["placed_at"]) < timedelta(days=3)]
    if not todo:
        return []
    key = key or ef.load_api_key()
    games = upcoming(key, lead_min)
    saved = {r["bet_id"]: r for r in read_lines(lines_path)}
    out, changed = [], False
    for g in games:
        name = f"{g['home_team']} v {g['away_team']}"
        mine = [r for r in todo if ef._same_game(ef._teams(r["event"]), ef._teams(name))]
        if not mine:
            continue
        markets = sorted({m for r in mine for m in PIN_MARKETS[ef.family(r["market"])]})
        books = sorted({ef.ODDS_API_KEYS.get(r["book"], r["book"]) for r in mine
                        if r["book"] not in ef.NOT_ON_ODDS_API})
        # Pinnacle + your books: up to 10 bookmakers is one region, so the books cost nothing extra
        data = ef._api_get(f"/sports/{g['sport_key']}/events/{g['id']}/odds", {
            "apiKey": key, "bookmakers": ",".join(["pinnacle"] + books), "markets": ",".join(markets),
            "oddsFormat": "decimal", "dateFormat": "iso"})
        if not data:
            out.append(f"CLV: no Pinnacle prices for {name} yet")
            continue
        ko = ef.uk_time(g.get("commence_time"))[-5:]
        for r in mine:
            on_feed = r["book"] not in ef.NOT_ON_ODDS_API
            c = closing_prices(data, r["market"], r["selection"],
                               ef.ODDS_API_KEYS.get(r["book"], r["book"]) if on_feed else None)
            bname = ef.BOOK_NAMES.get(r["book"], r["book"])
            if c is None:
                out.append(f"CLV: #{r['id']} {name} {r['selection']}: Pinnacle has no price for it")
                continue
            odds = float(r["odds"] or 0)
            if r["kind"] == "ev":
                r["closing_odds"] = f"{c['fair']:.3f}"
                changed = True
            clv = (odds / c["fair"] - 1) * 100 if odds and c["fair"] else None
            move = (odds / c["book"] - 1) * 100 if odds and c["book"] else None
            saved[str(r["id"])] = {
                "bet_id": str(r["id"]), "captured_at": now.strftime(FMT), "kickoff": g.get("commence_time", ""),
                "sport": g.get("sport_key", ""), "event": r["event"], "kind": r["kind"], "book": r["book"],
                "market": r["market"], "selection": r["selection"], "bet_odds": f"{odds:.3f}",
                "book_close": f"{c['book']:.3f}" if c["book"] else ("not on feed" if not on_feed else ""),
                "pinnacle_close": f"{c['pinnacle']:.3f}" if c["pinnacle"] else "",
                "pinnacle_fair_close": f"{c['fair']:.3f}",
                "clv_pct": f"{clv:.2f}" if clv is not None else "",
                "book_move_pct": f"{move:.2f}" if move is not None else ""}
            book_txt = (f", {bname} close {c['book']:.2f}" if c["book"]
                        else f", {bname} not on the feed" if not on_feed else f", no {bname} price")
            out.append(f"CLV: #{r['id']} {'' if r['kind'] == 'ev' else 'cover '}{bname} {r['selection']} "
                       f"({name}, {ko}): you {odds:.2f}, Pinnacle fair close {c['fair']:.2f}"
                       + (f", CLV {clv:+.1f}%" if clv is not None else "") + book_txt)
    if changed:
        betlog.write_log(log_path, rows)
    if out:
        write_lines(lines_path, list(saved.values()))
    return out


# Price moves after you bet (Marco, 9 Dec 2026): how the price at your bookie and at Pinnacle moved
# after you placed each value bet. Checked at these minutes after placing (only before kick-off).
MOVES_FIELDS = ["bet_id", "check", "captured_at", "minutes_after", "minutes_to_ko", "event", "book",
                "selection", "bet_odds", "book_odds", "pinnacle", "pinnacle_fair"]


def move_checks() -> list[int]:
    return [int(x) for x in os.environ.get("MOVE_CHECKS", "10,30,60,120").split(",") if x.strip()]


def read_moves(path: Path) -> list[dict]:
    return read_lines(path)


def write_moves(path: Path, rows: list[dict]) -> None:
    rows = sorted(rows, key=lambda r: (int(r["bet_id"]) if str(r["bet_id"]).isdigit() else 0,
                                       int(r["check"]) if str(r["check"]).isdigit() else 0))
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=MOVES_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def track_moves(log_path: Path, key: str | None = None, moves_path: Path | None = None,
                now: datetime | None = None) -> list[str]:
    """For each open value bet, once 10, 30, 60 and 120 minutes have passed since you placed it
    (MOVE_CHECKS), save the price at your bookie and Pinnacle's price and fair price, if the game
    hasn't started. If a scan was missed, only the latest due check is taken. About 1-2 credits
    per check (one game, your book + Pinnacle)."""
    moves_path = moves_path or log_path.with_name("price_moves.csv")
    checks = move_checks()
    if not checks:
        return []
    now = now or datetime.now(timezone.utc)
    rows = betlog.read_log(log_path)
    saved = {(r["bet_id"], r["check"]): r for r in read_moves(moves_path)}
    due = []
    for r in rows:
        if r["kind"] != "ev" or r["result"] or not r.get("event") or not r.get("selection") \
                or ef.family(r.get("market") or "") not in PIN_MARKETS:
            continue
        mins = (now - betlog._ts(r["placed_at"])).total_seconds() / 60
        if mins > max(checks) + 60:
            continue
        passed = [c for c in checks if c <= mins]
        if passed and (str(r["id"]), str(passed[-1])) not in saved:
            due.append((r, passed[-1], mins))
    if not due:
        return []
    key = key or ef.load_api_key()
    games = upcoming(key, max(checks) + 24 * 60)
    out = []
    for g in games:
        name = f"{g['home_team']} v {g['away_team']}"
        mine = [d for d in due if ef._same_game(ef._teams(d[0]["event"]), ef._teams(name))]
        if not mine:
            continue
        markets = sorted({m for d in mine for m in PIN_MARKETS[ef.family(d[0]["market"])]})
        books = sorted({ef.ODDS_API_KEYS.get(d[0]["book"], d[0]["book"]) for d in mine
                        if d[0]["book"] not in ef.NOT_ON_ODDS_API})
        data = ef._api_get(f"/sports/{g['sport_key']}/events/{g['id']}/odds", {
            "apiKey": key, "bookmakers": ",".join(["pinnacle"] + books), "markets": ",".join(markets),
            "oddsFormat": "decimal", "dateFormat": "iso"})
        if not data:
            continue
        ko = datetime.strptime(g["commence_time"], FMT).replace(tzinfo=timezone.utc) \
            if g.get("commence_time") else None
        for r, chk, mins in mine:
            on_feed = r["book"] not in ef.NOT_ON_ODDS_API
            c = closing_prices(data, r["market"], r["selection"],
                               ef.ODDS_API_KEYS.get(r["book"], r["book"]) if on_feed else None)
            if c is None:
                continue
            saved[(str(r["id"]), str(chk))] = {
                "bet_id": str(r["id"]), "check": str(chk), "captured_at": now.strftime(FMT),
                "minutes_after": f"{mins:.0f}",
                "minutes_to_ko": f"{(ko - now).total_seconds() / 60:.0f}" if ko else "",
                "event": r["event"], "book": r["book"], "selection": r["selection"],
                "bet_odds": f"{float(r['odds']):.3f}",
                "book_odds": f"{c['book']:.3f}" if c["book"] else ("not on feed" if not on_feed else ""),
                "pinnacle": f"{c['pinnacle']:.3f}" if c["pinnacle"] else "",
                "pinnacle_fair": f"{c['fair']:.3f}"}
            bname = ef.BOOK_NAMES.get(r["book"], r["book"])
            out.append(f"Move: #{r['id']} {bname} {r['selection']} +{chk}m: "
                       + (f"{bname} {c['book']:.2f}, " if c["book"] else "")
                       + f"Pinnacle {c['pinnacle']:.2f} (fair {c['fair']:.2f}), you {float(r['odds']):.2f}")
    if out:
        write_moves(moves_path, list(saved.values()))
    return out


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
    new_lines = new_path.with_name("closing_lines.csv") if new_path.name != "closing_lines.csv" else None
    if new_lines and new_lines.exists():
        target = log_path.with_name("closing_lines.csv")
        merged = {r["bet_id"]: r for r in read_lines(target)}
        merged.update({r["bet_id"]: r for r in read_lines(new_lines)})
        write_lines(target, list(merged.values()))
    new_moves = new_path.with_name("price_moves.csv")
    if new_path.name != "price_moves.csv" and new_moves.exists():
        target = log_path.with_name("price_moves.csv")
        merged = {(r["bet_id"], r["check"]): r for r in read_moves(target)}
        merged.update({(r["bet_id"], r["check"]): r for r in read_moves(new_moves)})
        write_moves(target, list(merged.values()))
    return n


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--log", default=str(Path(__file__).resolve().parent / "bets.csv"))
    p.add_argument("--lead", type=float, help="minutes before kick-off to look ahead (default 12)")
    p.add_argument("--merge", metavar="CSV", help=argparse.SUPPRESS)  # bets.csv copy; closing_lines.csv beside it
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
