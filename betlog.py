#!/usr/bin/env python3
"""Log every bet you place and watch how 'sharp' each bookie account looks.

Bookies limit accounts mainly for beating the closing line (CLV), for only ever
betting value, and for betting patterns that look automated. This log tracks
those signals per account and gives each one a heat score (0-100).

    python betlog.py add --book bet365 --event "Arsenal v Brentford" \
        --selection "Arsenal" --market h2h --odds 1.50 --stake 25 --fair 1.47
    python betlog.py add --book bet365 --kind mug --selection "4-fold acca" --odds 12 --stake 5
    python betlog.py settle 7 --result win --closing 1.44
    python betlog.py list --open
    python betlog.py moves 145      (price when placed, moves after, close)
    python betlog.py report

--fair      fair (no-vig Pinnacle) odds when you placed the bet; the EV finder shows it.
--pinn      Pinnacle's raw odds when you placed the bet (before removing its margin).
--closing   fair Pinnacle odds just before kick-off. This gives your CLV.
--kind      ev (a value bet) or mug (a fun/cover bet).
"""

from __future__ import annotations

import argparse
import csv
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_LOG = HERE / "bets.csv"
FIELDS = ["id", "placed_at", "book", "kind", "event", "market", "selection",
          "odds", "stake", "fair_odds", "closing_odds", "result", "returns", "free_amount", "pinn_odds"]
# pinn_odds: Pinnacle's raw price (with its margin) when you placed the bet (Marco, 9 Dec 2026).
# free_amount: a free bet's value. Its stake is logged as £0 (the bookie keeps the free stake),
# and a win settles to free_amount x (odds - 1).

# Thresholds behind the heat score. Rough guesses; tune as you learn what gets you limited.
CLV_HOT = 3.0          # avg CLV % that looks clearly sharp
EV_SHARE_HOT = 0.85    # share of bets that are value bets
BETS_PER_DAY_HOT = 4   # bets/day on one account over the last 7 days
ROI_HOT = 15.0         # profit / turnover %, last 30 days
MUG_SHARE_MAX = 0.10   # cover bets should stay under this share of turnover
MIN_SAMPLE = 8         # need this many bets before CLV/ROI count


# --------------------------------------------------------------------------- #
# Storage
# --------------------------------------------------------------------------- #
# Other spellings of the same bookie -> the name the tool uses (weekly counts merge).
BOOK_ALIASES = {
    "unibet": "unibet_uk", "unibetuk": "unibet_uk",
    "paddy_power": "paddypower", "paddy power": "paddypower", "pp": "paddypower",
    "sky_bet": "skybet", "sky bet": "skybet",
    "william_hill": "williamhill", "william hill": "williamhill", "wh": "williamhill",
    "bally_bet": "ballybet", "bally bet": "ballybet",
    "boyle sports": "boylesports", "boyle": "boylesports", "boyles": "boylesports",
    "sporting bet": "sportingbet", "livescore": "livescorebet", "livescore bet": "livescorebet", "livescore_bet": "livescorebet", "bet uk": "betuk", "betfair": "betfair_sb_uk", "betfair sportsbook": "betfair_sb_uk",
    "virgin bet": "virginbet", "bet victor": "betvictor", "virgin_bet": "virginbet", "betfred": "betfred_uk",
}


def canon_book(name: str) -> str:
    n = (name or "").strip().lower()
    return BOOK_ALIASES.get(n, n)


def read_log(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["book"] = canon_book(r.get("book", ""))
    return rows


def write_log(path: Path, rows: list[dict]) -> None:
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    tmp.replace(path)


def _f(x: str) -> float | None:
    try:
        return float(x) if x not in ("", None) else None
    except ValueError:
        return None


def _ts(x: str) -> datetime:
    return datetime.fromisoformat(x)


# --------------------------------------------------------------------------- #
# Account heat
# --------------------------------------------------------------------------- #
@dataclass
class Heat:
    book: str
    bets_30d: int
    ev_share: float
    bets_per_day_7d: float
    avg_clv: float | None
    clv_n: int
    roi_30d: float | None
    pnl_all: float
    mug_cost: float
    mug_share: float
    score: int
    reasons: list[str]

    @property
    def status(self) -> str:
        return "RED" if self.score >= 60 else "AMBER" if self.score >= 30 else "GREEN"


def clv_pct(row: dict) -> float | None:
    """How much better your price was than Pinnacle's fair closing price."""
    o, c = _f(row["odds"]), _f(row["closing_odds"])
    if not o or not c or row["kind"] != "ev":
        return None
    return (o / c - 1) * 100


def book_heat(rows: list[dict], book: str, now: datetime | None = None) -> Heat:
    now = now or datetime.now(timezone.utc)
    mine = [r for r in rows if r["book"] == book]
    last30 = [r for r in mine if _ts(r["placed_at"]) >= now - timedelta(days=30)]
    last7 = [r for r in mine if _ts(r["placed_at"]) >= now - timedelta(days=7)]

    ev_share = (sum(r["kind"] == "ev" for r in last30) / len(last30)) if last30 else 0.0
    per_day = len(last7) / 7

    clvs = [c for r in mine if (c := clv_pct(r)) is not None]
    avg_clv = sum(clvs) / len(clvs) if clvs else None

    settled30 = [r for r in last30 if r["result"]]
    turnover = sum(_f(r["stake"]) or 0 for r in settled30)
    profit = sum((_f(r["returns"]) or 0) - (_f(r["stake"]) or 0) for r in settled30)
    roi = profit / turnover * 100 if turnover and len(settled30) >= MIN_SAMPLE else None

    settled = [r for r in mine if r["result"]]
    pnl_all = sum((_f(r["returns"]) or 0) - (_f(r["stake"]) or 0) for r in settled)
    mug_cost = -sum((_f(r["returns"]) or 0) - (_f(r["stake"]) or 0) for r in settled if r["kind"] == "mug")

    t30 = sum(_f(r["stake"]) or 0 for r in last30)
    mug_share = sum(_f(r["stake"]) or 0 for r in last30 if r["kind"] == "mug") / t30 if t30 else 0.0

    score, why = 0, []
    if avg_clv is not None and len(clvs) >= MIN_SAMPLE:
        pts = max(0, min(45, round(avg_clv / CLV_HOT * 30)))
        if pts:
            score += pts
            why.append(f"avg CLV {avg_clv:+.1f}% over {len(clvs)} bets")
    if len(last30) >= 5 and ev_share >= EV_SHARE_HOT:
        score += 20
        why.append(f"{ev_share:.0%} of bets are value bets (add mug bets)")
    elif len(last30) >= 5 and ev_share >= 0.7:
        score += 10
        why.append(f"{ev_share:.0%} of bets are value bets")
    if per_day >= BETS_PER_DAY_HOT:
        score += 15
        why.append(f"{per_day:.1f} bets/day this week")
    if roi is not None and roi >= ROI_HOT:
        score += 15
        why.append(f"ROI {roi:+.0f}% last 30 days")
    stakes = [_f(r["stake"]) for r in last30 if r["kind"] == "ev"]
    if len(stakes) >= 5 and any(s and s % 1 for s in stakes):
        score += 5
        why.append("odd-looking stakes (use round amounts)")

    if mug_share > MUG_SHARE_MAX:
        why.append(f"cover bets are {mug_share:.0%} of turnover (plan: under 10%), costing you EV")

    return Heat(book, len(last30), ev_share, per_day, avg_clv, len(clvs), roi,
                pnl_all, mug_cost, mug_share, min(score, 100), why)


def settled_pnl(rows: list[dict]) -> float:
    return sum((_f(r["returns"]) or 0) - (_f(r["stake"]) or 0) for r in rows if r["result"])


def current_bankroll(start: float, rows: list[dict]) -> float:
    """Starting bankroll plus profit/loss on settled bets."""
    return round(start + settled_pnl(rows), 2)


def _env(name: str, default: str) -> str:
    import os
    if os.environ.get(name):
        return os.environ[name]
    env = HERE / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.strip().startswith(f"{name}="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return default


def _book_map(text: str) -> dict[str, float]:
    out = {}
    for part in text.split(","):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = float(v)
    return out


# Weekly plan per account (rolling 7 days). Sky Bet, Unibet and William Hill are handled
# more gently than Paddy Power: fewer value bets and one £2 acca per 2 value bets.
WEEKLY_EV_LIMITS = _book_map(_env("WEEKLY_EV_LIMITS", "paddypower:5,skybet:3,williamhill:3,ballybet:3,boylesports:3,livescorebet:3,betuk:3"))
ACCAS_PER_EV = _book_map(_env("ACCAS_PER_EV", "paddypower:0.34,skybet:0.5,williamhill:0.5,ballybet:0.5,boylesports:0.5,livescorebet:0.5,betuk:0.5"))


@dataclass
class Week:
    book: str
    ev_bets: int
    limit: int | None
    accas: int
    accas_due: int

    @property
    def full(self) -> bool:
        return self.limit is not None and self.ev_bets >= self.limit


def uk_date(dt: datetime):
    try:
        from zoneinfo import ZoneInfo
        return dt.astimezone(ZoneInfo("Europe/London")).date()
    except Exception:
        return dt.date()


# Value bets allowed per book per UK day (shared across football, NBA, NFL). Marco, 8 Dec 2026:
# 2 at these books, 1 everywhere else. DAILY_EV_LIMITS in .env/settings.env overrides, e.g.
# "paddypower:2,skybet:1".
DAILY_EV_LIMITS = {"paddypower": 2, "skybet": 2, "williamhill": 2, "betfair_sb_uk": 2, "unibet_uk": 2,
                   "boylesports": 2}  # Virgin Bet back to 1 (Marco, 8 Dec: boost capped at £1)


def daily_limit(book: str) -> int:
    limits = dict(DAILY_EV_LIMITS)
    for part in (p for p in _env("DAILY_EV_LIMITS", "").split(",") if ":" in p):
        k, v = part.split(":", 1)
        try:
            limits[canon_book(k.strip())] = int(v)
        except ValueError:
            pass
    return limits.get(book, 1)


def book_done(rows: list[dict], book: str, now: datetime | None = None) -> bool:
    """This book has used up today's value bets (its daily_limit)."""
    return ev_today(rows, book, now) >= daily_limit(book)


def ev_today(rows: list[dict], book: str, now: datetime | None = None) -> int:
    """Value bets logged at this book today (UK date). Limit per book: daily_limit()."""
    today = uk_date(now or datetime.now(timezone.utc))
    return sum(1 for r in rows if r["book"] == book and r["kind"] == "ev" and uk_date(_ts(r["placed_at"])) == today)


def weekly(rows: list[dict], book: str, now: datetime | None = None) -> Week:
    import math
    now = now or datetime.now(timezone.utc)
    wk = [r for r in rows if r["book"] == book and _ts(r["placed_at"]) >= now - timedelta(days=7)]
    ev = sum(r["kind"] == "ev" for r in wk)
    mug = sum(r["kind"] == "mug" for r in wk)
    lim = WEEKLY_EV_LIMITS.get(book)
    due = max(0, math.ceil(ev * ACCAS_PER_EV.get(book, 0.34) - 1e-9) - mug)
    return Week(book, ev, int(lim) if lim is not None else None, mug, due)


def starting_bankroll() -> float:
    import os
    if os.environ.get("BANKROLL"):
        return float(os.environ["BANKROLL"])
    env = HERE / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.strip().startswith("BANKROLL="):
                return float(line.split("=", 1)[1].strip().strip('"').strip("'").replace("£", ""))
    return 1000.0


def all_heat(rows: list[dict]) -> dict[str, Heat]:
    return {b: book_heat(rows, b) for b in sorted({r["book"] for r in rows})}


# --------------------------------------------------------------------------- #
# Commands
# --------------------------------------------------------------------------- #
def cmd_add(a, path: Path) -> None:
    a.book = canon_book(a.book)
    if a.stake is None and a.free is None:
        sys.exit("Give --stake (cash bet) or --free (free bet amount).")
    if a.free is not None:
        a.stake = 0.0
    rows = read_log(path)
    new_id = max((int(r["id"]) for r in rows), default=0) + 1
    rows.append({
        "id": new_id,
        "placed_at": (a.at or datetime.now(timezone.utc).isoformat(timespec="seconds")),
        "book": canon_book(a.book), "kind": a.kind, "event": a.event or "", "market": a.market or "",
        "selection": a.selection, "odds": a.odds, "stake": a.stake,
        "fair_odds": a.fair or "", "closing_odds": "", "result": "", "returns": "",
        "free_amount": a.free if a.free is not None else "", "pinn_odds": a.pinn or "",
    })
    write_log(path, rows)
    print(f"Logged bet #{new_id}")
    h = book_heat(rows, a.book)
    print(f"{a.book}: {h.status} ({h.score})" + (f" - {'; '.join(h.reasons)}" if h.reasons else ""))
    n, lim = ev_today(rows, a.book), daily_limit(a.book)
    print(f"Today at {a.book}: {n} of {lim} value bets" + (", no more there today" if n >= lim else "")
          + (" (over the plan!)" if n > lim else ""))


def cmd_settle(a, path: Path) -> None:
    rows = read_log(path)
    row = next((r for r in rows if r["id"] == str(a.id)), None)
    if not row:
        sys.exit(f"No bet #{a.id}")
    if a.result:
        row["result"] = a.result
        stake, odds = float(row["stake"]), float(row["odds"])
        free = _f(row.get("free_amount") or "")
        if a.returns is not None:
            row["returns"] = a.returns
        elif free:
            # free bet: the stake isn't returned; a void normally gives the free bet back, not cash
            row["returns"] = {"win": round(free * (odds - 1), 2), "loss": 0, "void": 0}[a.result]
        else:
            row["returns"] = {"win": round(stake * odds, 2), "loss": 0, "void": stake}[a.result]
    if a.closing:
        row["closing_odds"] = a.closing
    write_log(path, rows)
    c = clv_pct(row)
    print(f"Bet #{a.id} updated" + (f", CLV {c:+.2f}%" if c is not None else ""))


def cmd_edit(a, path: Path) -> None:
    rows = read_log(path)
    row = next((r for r in rows if r["id"] == str(a.id)), None)
    if not row:
        sys.exit(f"No bet #{a.id}")
    for f in ("book", "kind", "event", "market", "selection", "odds", "stake"):
        v = getattr(a, f)
        if v is not None:
            row[f] = canon_book(v) if f == "book" else v
    if a.fair is not None:
        row["fair_odds"] = a.fair
    if a.pinn is not None:
        row["pinn_odds"] = a.pinn
    write_log(path, rows)
    print(f'Bet #{a.id}: {row["book"]} {row["kind"]} {row["event"]} | {row["market"]} | '
          f'{row["selection"]} @{row["odds"]} £{row["stake"]}')


def cmd_moves(a, path: Path) -> None:
    """Per value bet: price when placed, how it moved after (your bookie and Pinnacle), and the
    close (Marco, 9 Dec 2026). Moves come from price_moves.csv, closes from closing_lines.csv,
    both filled in by the timed scans."""
    def read(name):
        p = path.with_name(name)
        if not p.exists():
            return []
        with open(p, newline="") as f:
            return list(csv.DictReader(f))
    closes = {r["bet_id"]: r for r in read("closing_lines.csv")}
    moves: dict[str, list[dict]] = {}
    for m in read("price_moves.csv"):
        moves.setdefault(m["bet_id"], []).append(m)
    rows = [r for r in read_log(path) if r["kind"] == "ev"]
    if a.ids:
        rows = [r for r in rows if int(r["id"]) in a.ids]
    else:
        rows = rows[-a.n:]

    def px(v):
        try:
            return f"{float(v):.2f}"
        except (TypeError, ValueError):
            return v or "-"
    for r in rows:
        i = r["id"]
        print(f'#{i} {r["book"]} {r["selection"]} ({r["event"]}) {r["placed_at"][:16].replace("T", " ")} UTC')
        print(f'  placed:  {r["book"]} {px(r["odds"])}, Pinnacle {px(r.get("pinn_odds"))} '
              f'(fair {px(r["fair_odds"])})')
        for m in sorted(moves.get(i, []), key=lambda m: int(m["check"])):
            print(f'  +{m["check"]:>3}m:   {r["book"]} {px(m["book_odds"])}, Pinnacle {px(m["pinnacle"])} '
                  f'(fair {px(m["pinnacle_fair"])}), {m["minutes_to_ko"]} min to kick-off')
        c = closes.get(i)
        if c:
            print(f'  close:   {r["book"]} {px(c["book_close"])}, Pinnacle {px(c["pinnacle_close"])} '
                  f'(fair {px(c["pinnacle_fair_close"])})'
                  + (f', CLV {float(c["clv_pct"]):+.1f}%' if c.get("clv_pct") else ""))
        print()


def cmd_list(a, path: Path) -> None:
    rows = read_log(path)
    if a.open:
        rows = [r for r in rows if not r["result"]]
    for r in rows[-a.n:]:
        c = clv_pct(r)
        print(f'#{r["id"]:>4} {r["placed_at"][:16]} {r["book"]:<12} {r["kind"]:<3} '
              f'{r["selection"][:30]:<30} @{float(r["odds"]):<6.2f} {float(r["stake"]):>7.2f} '
              f'{r["result"] or "open":<5}' + (f" CLV {c:+.1f}%" if c is not None else ""))


def cmd_report(a, path: Path) -> None:
    rows = read_log(path)
    start = starting_bankroll()
    open_stakes = sum(_f(r["stake"]) or 0 for r in rows if not r["result"])
    print(f"Bankroll £{current_bankroll(start, rows):,.2f}  (start £{start:,.0f}, settled P/L "
          f"£{settled_pnl(rows):+,.2f}, £{open_stakes:,.2f} in open bets)\n")
    books = [canon_book(b) for b in _env("BOOKS", ",".join(WEEKLY_EV_LIMITS)).split(",") if b.strip()]
    print("Today (value bets per book: 2 at some books, else 1)")
    for bk in books:
        n, lim = ev_today(rows, bk), daily_limit(bk)
        print(f"  {bk:<14}{n}/{lim} " + ("done" if n >= lim else "open"))
    print()
    heats = all_heat(rows)
    if not heats:
        print("No bets logged yet.")
        return
    print(f'{"Book":<14}{"Status":<8}{"Heat":>5}{"Bets30d":>9}{"Value%":>8}{"/day":>6}'
          f'{"CLV%":>8}{"ROI30%":>8}{"P/L":>9}{"MugCost":>9}{"Mug%":>6}')
    for h in sorted(heats.values(), key=lambda h: -h.score):
        print(f"{h.book:<14}{h.status:<8}{h.score:>5}{h.bets_30d:>9}{h.ev_share*100:>7.0f}%"
              f"{h.bets_per_day_7d:>6.1f}"
              f"{'' if h.avg_clv is None else f'{h.avg_clv:+.1f}':>8}"
              f"{'' if h.roi_30d is None else f'{h.roi_30d:+.0f}':>8}"
              f"{h.pnl_all:>9.2f}{h.mug_cost:>9.2f}{h.mug_share*100:>5.0f}%")
        for r in h.reasons:
            print(f"{'':<14}- {r}")


def cmd_bankroll(a, path: Path) -> None:
    """Bankroll only: free, no odds call."""
    rows = read_log(path)
    start = starting_bankroll()
    settled = [r for r in rows if r["result"]]
    ev_pl = settled_pnl([r for r in settled if r["kind"] == "ev"])
    mug_pl = settled_pnl([r for r in settled if r["kind"] != "ev"])
    open_rows = [r for r in rows if not r["result"]]
    open_stakes = sum(_f(r["stake"]) or 0 for r in open_rows)
    today = uk_date(datetime.now(timezone.utc))
    todays = [r for r in settled if uk_date(_ts(r["placed_at"])) == today]
    print(f"Starting bankroll      £{start:>10,.2f}")
    print(f"Settled P/L, value     £{ev_pl:>+10,.2f}")
    print(f"Settled P/L, cover     £{mug_pl:>+10,.2f}")
    print(f"Settled P/L, total     £{ev_pl + mug_pl:>+10,.2f}  ({len(settled)} bets)")
    print(f"Current bankroll       £{current_bankroll(start, rows):>10,.2f}")
    print(f"Open bets              £{open_stakes:>10,.2f}  ({len(open_rows)} bets)")
    print(f"Today's P/L (settled)  £{settled_pnl(todays):>+10,.2f}  (bets placed today, UK)")
    line = clv_summary(rows)
    if line:
        print(line)


def clv_summary(rows: list[dict]) -> str:
    """Average CLV over value bets with a closing price (filled in by the timed scans, clv.py)."""
    clvs = [c for r in rows if r["kind"] == "ev" and (c := clv_pct(r)) is not None]
    if not clvs:
        return "Closing line value     none yet (saved just before kick-off by the timed scans)"
    beat = sum(1 for c in clvs if c > 0)
    return (f"Closing line value     {sum(clvs) / len(clvs):>+9.2f}%  avg over {len(clvs)} value bets, "
            f"beat the close {beat}/{len(clvs)}" + ("  (small sample: wait for ~50)" if len(clvs) < 50 else ""))


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--log", default=str(DEFAULT_LOG), help="bet log CSV (default bets.csv)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("add", help="log a bet you placed")
    p.add_argument("--book", required=True)
    p.add_argument("--kind", choices=["ev", "mug"], default="ev")
    p.add_argument("--event")
    p.add_argument("--market")
    p.add_argument("--selection", required=True)
    p.add_argument("--odds", type=float, required=True)
    p.add_argument("--stake", type=float, help="cash staked (leave out for a free bet: use --free)")
    p.add_argument("--free", type=float, help="free-bet amount: logged as stake £0, a win pays free x (odds - 1)")
    p.add_argument("--fair", type=float, help="fair Pinnacle odds at the time")
    p.add_argument("--pinn", type=float, help="Pinnacle's raw odds at the time (with its margin)")
    p.add_argument("--at", help="ISO time placed (default now)")

    p = sub.add_parser("settle", help="add result and/or closing odds")
    p.add_argument("id", type=int)
    p.add_argument("--result", choices=["win", "loss", "void"])
    p.add_argument("--returns", type=float, help="actual return, for cash-outs or half-wins")
    p.add_argument("--closing", type=float, help="fair Pinnacle closing odds")

    p = sub.add_parser("edit", help="change a logged bet")
    p.add_argument("id", type=int)
    for f in ("book", "event", "market", "selection"):
        p.add_argument(f"--{f}")
    p.add_argument("--kind", choices=["ev", "mug"])
    p.add_argument("--odds", type=float)
    p.add_argument("--stake", type=float)
    p.add_argument("--fair", type=float)
    p.add_argument("--pinn", type=float)

    p = sub.add_parser("list", help="show recent bets")
    p.add_argument("--open", action="store_true", help="only unsettled bets")
    p.add_argument("-n", type=int, default=30)

    p = sub.add_parser("moves", help="price when placed, moves after, and close, per value bet")
    p.add_argument("ids", type=int, nargs="*", help="bet numbers (default: the last -n value bets)")
    p.add_argument("-n", type=int, default=10)

    sub.add_parser("report", help="heat score per bookie")
    sub.add_parser("bankroll", help="bankroll and P/L only (free, no scan)")

    a = ap.parse_args(argv)
    # Keep bets.csv in step with GitHub so phone scans see every bet (4 Dec 2026). Only for the real log.
    sync = Path(a.log).resolve() == DEFAULT_LOG.resolve() and a.cmd in ("add", "edit", "settle")
    if sync:
        import gitsync
        gitsync.pull()
    {"moves": cmd_moves, "add": cmd_add, "edit": cmd_edit, "settle": cmd_settle, "list": cmd_list, "report": cmd_report, "bankroll": cmd_bankroll}[a.cmd](a, Path(a.log))
    if sync:
        gitsync.push(f"betlog {a.cmd}" + (f" #{a.id}" if getattr(a, "id", None) else ""))


if __name__ == "__main__":
    main()
