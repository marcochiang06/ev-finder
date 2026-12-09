#!/usr/bin/env python3
"""Find +EV prices at soft bookmakers using Pinnacle as the sharp line.

Data source: The Odds API v4 (https://the-odds-api.com). Put your key in the
ODDS_API_KEY environment variable (or a .env file next to this script).
Never paste the key into chat or commit it.

Examples
    python ev_finder.py --sample sample_odds.json
    python ev_finder.py --sports soccer_epl,basketball_nba --books williamhill,skybet
    python ev_finder.py --sports upcoming --min-ev 2 --bankroll 2000 --csv bets.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import socket
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path

from devig import fair_probs

API_BASE = "https://api.the-odds-api.com/v4"
HERE = Path(__file__).resolve().parent
CREDITS: dict = {}  # filled from the API's response headers
BANKROLL_NOTE: dict = {}
DETAIL: dict = {}  # --detail: every price checked, also shown on the results page
ACCOUNTS: list = []  # (book, "done"/"open" today, unused, done today?)
BOOK_NAMES = {"paddypower": "Paddy Power", "skybet": "Sky Bet", "unibet_uk": "Unibet",
              "williamhill": "William Hill", "ballybet": "BallyBet", "boylesports": "BoyleSports",
              "sportingbet": "Sportingbet", "livescorebet": "LiveScore Bet", "betuk": "BetUK", "grosvenor": "Grosvenor", "betano": "Betano", "bet365": "bet365", "betfair_sb_uk": "Betfair Sportsbook", "virginbet": "Virgin Bet", "betvictor": "BetVictor",
              "tote": "Tote", "betfred_uk": "Betfred"}
def _env_setting(name: str, default: str) -> str:
    """Read a setting from the environment or the .env file next to this script."""
    if os.environ.get(name):
        return os.environ[name]
    env_file = HERE / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.strip().startswith(f"{name}="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return default


# Soft books to compare. Change with BOOKS=paddypower,skybet in .env, or --books.
# Other UK keys: betfred_uk,betvictor,betway
# Ruled out by Marco (2026-12-01): betmgm, coral, ladbrokes_uk, midnite; bwin (2026-12-02)
# BallyBet comes only through OddsRelay; The Odds API run skips it. Midnite is on neither.
# Unibet UK back on 5 Dec 2026 (Marco): The Odds API carries it.
DEFAULT_BOOKS = _env_setting("BOOKS", "paddypower,skybet,williamhill,ballybet,boylesports,livescorebet,betuk,grosvenor,betano,bet365,betfair_sb_uk,betvictor,virginbet,betfred_uk,unibet_uk")
# The Odds API is the main odds source from 5 Dec 2026 (OddsRelay trial ran out). PROVIDER=oddsrelay
# in .env, or --provider oddsrelay, switches back.
DEFAULT_PROVIDER = _env_setting("PROVIDER", "theoddsapi")
# Books The Odds API doesn't carry in the UK: they drop out of scans on it.
NOT_ON_ODDS_API = {"ballybet", "bet365", "betuk", "tote", "sportingbet"}
# Our name -> The Odds API's key, where they differ.
ODDS_API_KEYS = {"betano": "betano_uk"}
FROM_ODDS_API = {v: k for k, v in ODDS_API_KEYS.items()}


# --------------------------------------------------------------------------- #
# Fetching
# --------------------------------------------------------------------------- #
def load_api_key() -> str:
    key = os.environ.get("ODDS_API_KEY")
    env_file = HERE / ".env"
    if not key and env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.strip().startswith("ODDS_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")
    if not key:
        sys.exit("Set ODDS_API_KEY in your environment or in a .env file next to ev_finder.py")
    return key


# Shortcut for --sports football: the big, high-volume leagues only (each league = 1 API call).
FOOTBALL = [
    "soccer_epl", "soccer_efl_champ", "soccer_spain_la_liga", "soccer_italy_serie_a",
    "soccer_germany_bundesliga", "soccer_france_ligue_one",
    "soccer_uefa_champs_league", "soccer_uefa_europa_league",
]


try:
    from zoneinfo import ZoneInfo
    UK_TZ = ZoneInfo("Europe/London")
except Exception:  # no time zone data: fall back to the computer's own zone
    UK_TZ = datetime.now().astimezone().tzinfo


def uk_time(iso: str | None) -> str:
    """'2026-12-01T19:45:00Z' -> 'Tue 01 Dec 19:45' in UK time (GMT or BST)."""
    t = _parse_ts(iso)
    return t.astimezone(UK_TZ).strftime("%a %d %b %H:%M") if t else ""


def day_window(day: str) -> tuple[datetime, datetime]:
    """Start and end of 'today' or 'tomorrow' in UK time, as UTC datetimes."""
    from datetime import timedelta
    try:
        from zoneinfo import ZoneInfo
        tz = ZoneInfo("Europe/London")
    except Exception:
        tz = datetime.now().astimezone().tzinfo
    d = datetime.now(tz).date() + timedelta(days=1 if day == "tomorrow" else 0)
    start = datetime(d.year, d.month, d.day, tzinfo=tz)
    return start.astimezone(timezone.utc), (start + timedelta(days=1)).astimezone(timezone.utc)


def in_window(ev: dict, window: tuple[datetime, datetime] | None) -> bool:
    if not window:
        return True
    t = _parse_ts(ev.get("commence_time"))
    return t is not None and window[0] <= t < window[1]


# Football markets beyond the main three, fetched per game. Only ones that are
# a complete set of outcomes (so they can be devigged) belong here.
# Chosen from what Pinnacle AND Paddy Power both carry (checked 2026-12-01). Paddy Power
# has no plain "totals", only "alternate_totals"; Pinnacle's "totals" gives the main line.
# draw_no_bet added 5 Dec 2026 (Marco): Sky Bet, LiveScore, Betfair SB, Virgin and Unibet carry it.
EXTRA_FOOTBALL = ["totals", "alternate_totals", "alternate_totals_corners", "btts", "double_chance", "draw_no_bet"]
NOT_DEVIGGABLE = {"double_chance"}  # outcomes overlap; priced from the devigged 1X2 instead


def _api_get(path: str, params: dict) -> object | None:
    """Small GET helper for the per-game endpoints. Warns and returns None on errors."""
    url = f"{API_BASE}{path}?{urllib.parse.urlencode(params)}"
    openers = [urllib.request.build_opener()]
    if urllib.request.getproxies():
        openers.append(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    for op in openers:
        try:
            with op.open(url, timeout=30) as resp:
                if resp.headers.get("x-requests-remaining") is not None:
                    CREDITS["remaining"] = resp.headers.get("x-requests-remaining")
                return json.load(resp)
        except urllib.error.HTTPError as e:
            print(f"  {path}: {e.code} {e.read().decode(errors='replace')[:150]}", file=sys.stderr)
            return None
        except urllib.error.URLError:
            continue
    print(f"  {path}: couldn't connect", file=sys.stderr)
    return None


def list_event_markets(events: list[dict], bookmakers: list[str], key: str, n: int = 3) -> None:
    """Print which market keys each bookie has for the first n games (1 credit per game)."""
    for ev in events[:n]:
        data = _api_get(f"/sports/{ev['sport_key']}/events/{ev['id']}/markets",
                        {"apiKey": key, "bookmakers": ",".join(bookmakers)})
        print(f"\n{ev['home_team']} v {ev['away_team']}")
        if not data:
            continue
        have = {b["key"]: {m["key"] for m in b.get("markets", [])} for b in data.get("bookmakers", [])}
        for bk in bookmakers:
            print(f"  {bk:<12} {', '.join(sorted(have.get(bk, []))) or '(none)'}")
        both = set.intersection(*(have.get(b, set()) for b in bookmakers)) if have else set()
        print(f"  {'IN ALL':<12} {', '.join(sorted(both)) or '(none)'}")
    print(f"\nAPI credits left: {CREDITS.get('remaining')}")


def add_event_markets(events: list[dict], markets: list[str], bookmakers: list[str], key: str) -> None:
    """Fetch extra markets game by game and merge them into the events (costs per game)."""
    for ev in events:
        data = _api_get(f"/sports/{ev['sport_key']}/events/{ev['id']}/odds", {
            "apiKey": key, "markets": ",".join(markets), "bookmakers": ",".join(bookmakers),
            "oddsFormat": "decimal", "dateFormat": "iso"})
        if not data:
            continue
        books = {b["key"]: b for b in ev.setdefault("bookmakers", [])}
        for b in data.get("bookmakers", []):
            if b["key"] in books:
                books[b["key"]]["markets"] += b.get("markets", [])
            else:
                ev["bookmakers"].append(b)
    print(f"Extra markets fetched for {len(events)} games, credits left {CREDITS.get('remaining')}",
          file=sys.stderr)


def odds_api_sports(key: str) -> list[dict]:
    """The Odds API's in-season sports (free: costs no credits). Also notes the credit balance."""
    url = f"{API_BASE}/sports?{urllib.parse.urlencode({'apiKey': key})}"
    try:
        with urllib.request.urlopen(url, timeout=30) as resp:
            if resp.headers.get("x-requests-remaining") is not None:
                CREDITS["remaining"] = resp.headers.get("x-requests-remaining")
                CREDITS["start"] = resp.headers.get("x-requests-remaining")
                CREDITS["used_month"] = resp.headers.get("x-requests-used")
            return json.load(resp)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            sys.exit("The Odds API rejected your key. Check ODDS_API_KEY in .env (no spaces or quotes).")
        print(f"Couldn't list The Odds API's sports ({e.code}); using the built-in league list.", file=sys.stderr)
    except urllib.error.URLError as e:
        print(f"Couldn't list The Odds API's sports ({getattr(e, 'reason', e)}); using the built-in league list.",
              file=sys.stderr)
    return []


def football_sport_keys(key: str, leagues_spec: str) -> list[str]:
    """The Odds API football competitions to ask for: in-season ones your LEAGUES setting wants
    (each competition with games in the window costs credits; empty ones are free)."""
    import leagues as lg
    names = lg.allowed_names(leagues_spec)
    sports = odds_api_sports(key)
    if not sports:
        return FOOTBALL + ["soccer_netherlands_eredivisie"]
    keys = [s["key"] for s in sports if s.get("group", "").lower() == "soccer" and not s.get("has_outrights")
            and lg.wanted_competition(s.get("title"), s.get("key"), names)]
    if names is not None and "@top5" in names:
        # Every competition with games costs credits, so only ask for the countries the league
        # sets cover (e.g. not Ecuador's "Serie A").
        ok = ("soccer_epl", "soccer_efl", "soccer_england", "soccer_fa_cup", "soccer_spain", "soccer_italy",
              "soccer_germany", "soccer_france", "soccer_netherlands", "soccer_uefa",
              "soccer_spl", "soccer_portugal_primeira_liga")  # added 7 Dec 2026
        if "@top10" in names:
            ok += ("soccer_portugal", "soccer_belgium", "soccer_spl", "soccer_scotland")
        keys = [k for k in keys if k.startswith(ok)]
    return keys


def fetch_odds(sport: str, markets: list[str], bookmakers: list[str], key: str,
               window: tuple[datetime, datetime] | None = None) -> list[dict]:
    params = {
        "apiKey": key,
        "markets": ",".join(markets),
        "bookmakers": ",".join(bookmakers),  # cheaper than regions: 10 books = 1 region of quota
        "oddsFormat": "decimal",
        "dateFormat": "iso",
    }
    if window:
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        params["commenceTimeFrom"] = window[0].strftime(fmt)
        params["commenceTimeTo"] = window[1].strftime(fmt)
    url = f"{API_BASE}/sports/{sport}/odds?{urllib.parse.urlencode(params)}"
    host = urllib.parse.urlparse(API_BASE).hostname
    try:
        try:
            resp = urllib.request.urlopen(url, timeout=30)
        except urllib.error.URLError as e:
            # Python (unlike curl) also uses the Mac's system proxy settings. A stale
            # or VPN-set proxy there fails the lookup, so retry once going direct.
            proxies = urllib.request.getproxies()
            if isinstance(getattr(e, "reason", None), socket.gaierror) and proxies:
                print(f"Proxy {proxies} failed, retrying without it...", file=sys.stderr)
                direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                resp = direct.open(url, timeout=30)
            else:
                raise
        with resp:
            remaining = resp.headers.get("x-requests-remaining")
            used = resp.headers.get("x-requests-last")
            data = json.load(resp)
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        hints = {
            401: "Your API key was rejected. Check the key in .env (no spaces or quotes).",
            422: f"The Odds API didn't accept the request for sport '{sport}'. Check the sport key and markets.",
            429: "You're out of API credits or sending requests too fast. Check your usage at the-odds-api.com.",
        }
        if e.code in (404, 422) and "," not in sport:
            print(f"[{sport}] skipped: {e.code} {detail[:120]}", file=sys.stderr)
            return []
        sys.exit(f"Odds API error {e.code}: {hints.get(e.code, 'unexpected error')}\n{detail}")
    except urllib.error.URLError as e:
        reason = getattr(e, "reason", e)
        if isinstance(reason, socket.gaierror):
            sys.exit(
                f"Couldn't look up {host}, so your computer can't find the Odds API server.\n"
                "Usually this is one of:\n"
                "  - no internet connection\n"
                "  - a VPN, ad blocker, DNS filter (NextDNS, Pi-hole), or work/school network\n"
                "    that blocks betting-related sites\n"
                f"Test it: open https://{host}/v4/sports in your browser, or run\n"
                f"  nslookup {host}\n"
                "If that fails too, turn off the VPN/filter or allow that domain, then run again."
            )
        if isinstance(reason, ssl.SSLError) or "CERTIFICATE_VERIFY_FAILED" in str(reason):
            sys.exit(
                "Python couldn't verify the Odds API's security certificate.\n"
                "On a Mac with Python from python.org, open Finder > Applications > Python 3.x\n"
                "and double-click 'Install Certificates.command', then run again."
            )
        sys.exit(f"Couldn't reach {host}: {reason}")
    except TimeoutError:
        sys.exit(f"{host} didn't answer within 30 seconds. Check your connection and try again.")
    print(f"[{sport}] {len(data)} events, quota used {used}, remaining {remaining}", file=sys.stderr)
    if remaining is not None:
        CREDITS["remaining"] = remaining
    return data


# --------------------------------------------------------------------------- #
# EV logic
# --------------------------------------------------------------------------- #
@dataclass
class Bet:
    sport: str
    commence: str
    event: str
    market: str
    selection: str
    point: float | None
    book: str
    odds: float
    sharp_odds: float
    fair_prob: float
    fair_odds: float
    ev_pct: float
    kelly_pct: float
    stake: float
    sharp_age_min: float | None
    gap_min: float | None = None  # minutes between Pinnacle's and the soft book's last update
    account: str = ""  # GREEN / AMBER / RED from the bet log
    also: str = ""  # other books offering the same bet at +EV
    clash: str = ""  # bets already in the log on this game (book, selection, odds, stake)
    done_book: bool = False  # this book already has today's value bet (shown only with SHOW_DONE_BOOKS)
    pick: bool = False  # chosen as this book's one value bet for today


def _parse_ts(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _line_key(market: str, outcome: dict, home: str) -> float | None:
    """Which outcomes belong together when devigging.

    h2h: all outcomes together.
    totals: Over x with Under x.
    spreads: Home -x with Away +x (keyed by the home team's handicap).
    """
    pt = outcome.get("point")
    if pt is None:
        return None
    if outcome["name"] in ("Over", "Under"):
        return pt  # totals, alternate_totals_corners, alternate_totals_cards, ...
    return pt if outcome["name"] == home else -pt  # spreads / handicaps


# How far from Pinnacle's main line to also scan alternate lines (goals, corners).
# Lines near the main one are what normal punters bet (Over 1.5, Over 3.5, Over 9.5
# corners); far-out lines are thin, priced loosely at Pinnacle too, and stand out.
ALT_RANGE = {
    "totals": float(_env_setting("ALT_GOALS_RANGE", "1")),
    "totals_corners": float(_env_setting("ALT_CORNERS_RANGE", "2")),
}


# NBA alternate lines (Marco, 3 Dec 2026): spreads and totals within this many points of
# Pinnacle's main line. Whole-number lines (e.g. -5, 221) are normal in the NBA, so kept.
NBA_ALT_RANGE = {
    "spreads": float(_env_setting("NBA_ALT_SPREAD_RANGE", "3")),
    "totals": float(_env_setting("NBA_ALT_TOTALS_RANGE", "5")),
}
# NFL (Marco, 7 Dec 2026): same idea, main lines + alt spreads/totals near Pinnacle's main line.
NFL_ALT_RANGE = {
    "spreads": float(_env_setting("NFL_ALT_SPREAD_RANGE", "3")),
    "totals": float(_env_setting("NFL_ALT_TOTALS_RANGE", "3")),
}
# US sports scanned like the NBA: Odds API sport key, page label, alt-line range, hours setting.
US_SPORTS = {
    "nba": {"key": "basketball_nba", "label": "NBA", "alt": NBA_ALT_RANGE, "hours": "NBA_HOURS_AHEAD"},
    "nfl": {"key": "americanfootball_nfl", "label": "NFL", "alt": NFL_ALT_RANGE, "hours": "NFL_HOURS_AHEAD"},
}


def _group_line(outs: list[dict], home: str) -> float:
    o = outs[0]
    return o["point"] if o["name"] in ("Over", "Under") else (o["point"] if o["name"] == home else -o["point"])


def family(market_key: str) -> str:
    """alternate_totals -> totals, alternate_totals_corners -> totals_corners, h2h_3_way -> h2h."""
    k = market_key.removeprefix("alternate_")
    return "h2h" if k == "h2h_3_way" else k


def _group(market: dict, home: str) -> dict:
    groups: dict = {}
    for o in market["outcomes"]:
        groups.setdefault(_line_key(market["key"], o, home), []).append(o)
    return groups


MIN_STAKE = float(_env_setting("MIN_STAKE", "5"))  # any +EV bet gets at least this (MIN_STAKE in .env)


def _round_stake(x: float, step: float) -> float:
    """Round to a natural-looking amount (e.g. 25 not 23.47), never below MIN_STAKE."""
    if step <= 0:
        return max(round(x, 2), MIN_STAKE)
    return max(float(round(x / step) * step), MIN_STAKE)


def find_bets(
    events: list[dict],
    sharp: str,
    soft_books: list[str],
    method: str,
    min_ev: float,
    kelly_fraction: float,
    bankroll: float,
    max_kelly: float,
    min_odds: float,
    max_odds: float,
    max_sharp_age: float | None,
    main_only: bool = True,
    alt_range: dict[str, float] | None = None,
    skip_quarter: bool = True,
    max_ev: float | None = None,
    round_to: float = 0.0,
    long_odds: float = 2.50,
    long_min_ev: float = 3.0,
) -> list[Bet]:
    bets: list[Bet] = []
    now = datetime.now(timezone.utc)
    alt_range = ALT_RANGE if alt_range is None else alt_range
    for ev in events:
        books = {b["key"]: b for b in ev.get("bookmakers", [])}
        if sharp not in books:
            continue
        home = ev["home_team"]
        name = f'{home} v {ev["away_team"]}'
        start = _parse_ts(ev.get("commence_time"))
        if start and start < now:
            continue  # skip live/started games: pre-match Pinnacle lines only

        # Pinnacle markets merged by family: "alternate_totals" and "totals" are the same
        # bet type (goals over/under), just more lines. Main market prices win on duplicates.
        fams: dict[str, dict] = {}
        for sm in sorted(books[sharp]["markets"], key=lambda m: m["key"].startswith("alternate_")):
            f = family(sm["key"])
            slot = fams.setdefault(f, {"outcomes": {}, "ts": sm.get("last_update")})
            for o in sm["outcomes"]:
                slot["outcomes"].setdefault((o["name"], o.get("point")), o)

        fair: dict[str, dict] = {}  # family -> {(name, point): (fair_prob, pinnacle_price)}
        ages: dict[str, float | None] = {}
        stamps: dict[str, datetime | None] = {}
        for f, slot in fams.items():
            if f in NOT_DEVIGGABLE:
                continue
            sharp_ts = _parse_ts(slot["ts"] or books[sharp].get("last_update"))
            age = (now - sharp_ts).total_seconds() / 60 if sharp_ts else None
            if max_sharp_age is not None and age is not None and age > max_sharp_age:
                continue
            ages[f] = age
            stamps[f] = sharp_ts
            grouped = _group({"key": f, "outcomes": list(slot["outcomes"].values())}, home)
            has_lines = any(k is not None for k in grouped)
            groups = list(grouped.values())
            if has_lines:
                pairs = [g for g in groups if len(g) == 2]
                if skip_quarter:
                    # Asian lines (x.0, x.25, x.75) are a sharp-bettor tell; stick to x.5 lines punters use
                    pairs = [g for g in pairs if abs(abs(g[0]["point"]) % 1 - 0.5) < 1e-9]
                if main_only and pairs:
                    # main line = the Pinnacle line whose two prices are closest together
                    main = min(pairs, key=lambda g: abs(g[0]["price"] - g[1]["price"]))
                    span = alt_range.get(f, 0.0)
                    mline = _group_line(main, home)
                    groups = [g for g in pairs if abs(_group_line(g, home) - mline) <= span + 1e-9]
                else:
                    groups = pairs
            fair[f] = {}
            for outs in groups:
                if len(outs) < 2 or (has_lines and len(outs) != 2):
                    continue
                probs = fair_probs([o["price"] for o in outs], method)
                for o, p in zip(outs, probs):
                    fair[f][(o["name"], o.get("point"))] = (p, o["price"])

        # Double chance: built from the devigged 1X2, since its outcomes overlap.
        # Needs only Pinnacle's 1X2, so it works even if Pinnacle has no double chance.
        if len(fair.get("h2h", {})) == 3:
            h2h = {n: p for (n, _), (p, _) in fair["h2h"].items()}
            pin_dc = {n: o["price"] for (n, _), o in fams.get("double_chance", {"outcomes": {}})["outcomes"].items()}
            dc = {}
            for bk in soft_books:
                for m in books.get(bk, {}).get("markets", []):
                    if m["key"] != "double_chance":
                        continue
                    for o in m["outcomes"]:
                        parts = [x.strip() for x in o["name"].replace("/", " or ").split(" or ")]
                        if len(parts) == 2 and parts[0] != parts[1] and all(x in h2h for x in parts):
                            dc[(o["name"], None)] = (h2h[parts[0]] + h2h[parts[1]], pin_dc.get(o["name"], 0.0))
            fair["double_chance"], ages["double_chance"] = dc, ages.get("h2h")
            stamps["double_chance"] = stamps.get("h2h")
            # Draw no bet: if Pinnacle has no DNB price, take it from the devigged 1X2 (draw removed).
            teams = [n for n in h2h if n != "Draw"]
            if "draw_no_bet" not in fair and len(teams) == 2 and sum(h2h[t] for t in teams) > 0:
                tot = sum(h2h[t] for t in teams)
                fair["draw_no_bet"] = {(t, None): (h2h[t] / tot, 0.0) for t in teams}
                ages["draw_no_bet"], stamps["draw_no_bet"] = ages.get("h2h"), stamps.get("h2h")

        for bk in soft_books:
            if bk not in books:
                continue
            for m in books[bk]["markets"]:
                f = family(m["key"])
                if f not in fair:
                    continue
                age = ages.get(f)
                soft_ts = _parse_ts(m.get("last_update") or books[bk].get("last_update"))
                gap = (abs((stamps[f] - soft_ts).total_seconds()) / 60
                       if stamps.get(f) and soft_ts else None)
                for o in m["outcomes"]:
                    k = (o["name"], o.get("point"))
                    if k not in fair[f]:
                        continue  # line not priced (or not main) at Pinnacle
                    p, sharp_price = fair[f][k]
                    price = o["price"]
                    if not (min_odds <= price <= max_odds):
                        continue
                    ev_pct = (p * price - 1) * 100
                    if ev_pct < min_ev:
                        continue
                    if price > long_odds and ev_pct < max(min_ev, long_min_ev):
                        continue  # longer odds: Pinnacle's fair price is less exact, so ask for more edge
                    if max_ev is not None and ev_pct > max_ev:
                        continue  # huge edges look like errors/stale lines; voids and flags

                    full_kelly = (p * price - 1) / (price - 1)
                    kelly = min(full_kelly * kelly_fraction, max_kelly / 100)
                    bets.append(
                        Bet(
                            sport=ev.get("sport_key", ""),
                            commence=ev.get("commence_time", ""),
                            event=name,
                            market=f,
                            selection=o["name"],
                            point=o.get("point"),
                            book=bk,
                            odds=price,
                            sharp_odds=sharp_price,
                            fair_prob=round(p, 4),
                            fair_odds=round(1 / p, 3),
                            ev_pct=round(ev_pct, 2),
                            kelly_pct=round(kelly * 100, 2),
                            stake=_round_stake(kelly * bankroll, round_to),
                            sharp_age_min=round(age, 1) if age is not None else None,
                            gap_min=round(gap, 1) if gap is not None else None,
                        )
                    )
    bets.sort(key=lambda b: b.ev_pct, reverse=True)
    # A book can list the same line in two markets (totals + alternate_totals): keep it once.
    seen: set = set()
    bets = [b for b in bets if not ((k := (b.book, b.event, b.market, b.selection, b.point)) in seen
                                    or seen.add(k))]
    return bets


def plan_per_book(bets: list[Bet]) -> list[Bet]:
    """One scan, one pick per bookie: spread the +EV picks over the open books so each gets its
    best pick that no other book is using (Marco bets 1 value bet per book per day).
    Picks are handed out best EV first; a pick offered at several books goes to the book with
    the fewest other options, so as many books as possible get one. No two picks share a game
    and market group (no Draw at one book and Home at another). Picks left over keep their
    best book and are listed after the plan."""
    key = lambda b: (b.event, b.commence, b.market, b.selection, b.point)
    by_key: dict = {}
    for b in bets:
        by_key.setdefault(key(b), []).append(b)
    options: dict = {}
    for b in bets:
        options[b.book] = options.get(b.book, 0) + 1
    order = sorted(by_key, key=lambda k: -max(x.ev_pct for x in by_key[k]))
    used_books, used_games, plan = set(), set(), []
    for k in order:
        game = (_teams(k[0]), _mgroup(k[2]))
        if game in used_games:
            continue
        free = [b for b in by_key[k] if b.book not in used_books]
        if not free:
            continue
        b = min(free, key=lambda x: (options[x.book], -x.ev_pct))
        b.pick = True
        plan.append(b)
        used_books.add(b.book)
        used_games.add(game)
    rest = best_per_bet([b for b in bets if key(b) not in {key(p) for p in plan}])
    return plan + rest


def best_per_bet(bets: list[Bet]) -> list[Bet]:
    """One row per bet: the best book (already sorted first), with the others noted."""
    seen: dict = {}
    out = []
    for b in bets:
        k = (b.event, b.commence, b.market, b.selection, b.point)
        if k in seen:
            first = seen[k]
            first.also += ("" if not first.also else ", ") + f"{b.book} {b.odds:.2f}"
            continue
        seen[k] = b
        out.append(b)
    return out


def _teams(text: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return " ".join(w for w in re.sub(r"[^a-z0-9 ]+", " ", t).split() if w not in ("fc", "sc", "cf", "afc", "v", "vs"))


def _mgroup(market: str) -> str:
    """Markets that can go against each other: the result (1X2 and double chance) is one group."""
    f = family(market) if market else ""
    return "result" if f in ("h2h", "double_chance", "h2h_3_way", "draw_no_bet") else f


def _same_game(a: str, b: str) -> bool:
    if not a or not b:
        return False
    x, y = set(a.split()), set(b.split())
    return a == b or x <= y or y <= x


def drop_logged(bets: list[Bet], log_path: Path, show_done: bool | None = None) -> list[Bet]:
    """Apply the bet log to the scan:
    - a book that already has a value bet logged today (UK date) gets no more picks today;
    - the exact pick already logged (same game and selection, any book, any odds) is hidden;
    - any other pick on a game you already bet (any book, any kind, last 3 days) is SHOWN but
      flagged with those bets, so you can check it yourself (Marco, 2 Dec 2026)."""
    from betlog import read_log
    from datetime import timedelta
    rows = read_log(log_path) if log_path.exists() else []
    now = datetime.now(timezone.utc)
    today = now.astimezone(UK_TZ).date()
    logged, done_today = [], set()
    for r in rows:
        t = _parse_ts(r.get("placed_at"))
        if t is not None and t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        if (t is None or t >= now - timedelta(days=3)) and r.get("event") and r.get("kind") == "ev":
            # cover bets (kind mug) are ignored for overlaps (Marco, 2 Dec 2026)
            logged.append(r)
    from betlog import book_done as _bd
    done_today = {r.get("book") for r in rows if r.get("book") and _bd(rows, r.get("book"), now)}
    if show_done is None:  # Off again (Marco, 5 Dec 17:53): hide books already bet today; SHOW_DONE_BOOKS=1 shows them, marked
        show_done = _env_setting("SHOW_DONE_BOOKS", "0").strip().lower() in ("1", "yes", "on")
    keep, dupes, book_done = [], {}, set()
    for b in bets:
        if b.book in done_today:
            book_done.add(BOOK_NAMES.get(b.book, b.book))
            if not show_done:
                continue
            b.done_book = True
        ev = _teams(b.event)
        mine = [r for r in logged if _same_game(ev, _teams(r["event"]))]
        s = (b.selection + (f" {b.point:g}" if b.point is not None else "")).lower()
        if any(s in (r.get("selection") or "").lower()
               and (not r.get("market") or _mgroup(r["market"]) == _mgroup(b.market)) for r in mine):
            dupes.setdefault(f"{b.event} {b.selection}" + (f" {b.point:g}" if b.point is not None else ""), 1)
            continue
        if mine:
            b.clash = "; ".join(
                f"#{r.get('id')} {BOOK_NAMES.get(r.get('book'), r.get('book'))} {r.get('selection')} "
                f"@{float(r.get('odds') or 0):.2f} £{float(r.get('stake') or 0):g}"
                for r in mine)
        keep.append(b)
    if book_done:
        print("Already had today's value bet" + (" (shown, marked ALREADY BET TODAY)" if show_done else
              ", no more picks today") + ": " + ", ".join(sorted(book_done)), file=sys.stderr)
    if dupes:
        print("Already logged, hidden: " + "; ".join(list(dupes)[:10]), file=sys.stderr)
    return keep


def apply_heat(bets: list[Bet], log_path: Path, hide_red: bool) -> list[Bet]:
    """Tag each bet with its account's heat and list cooler accounts first."""
    from betlog import all_heat, read_log
    rows = read_log(log_path) if log_path.exists() else []
    heats = all_heat(rows)
    for b in bets:
        b.account = heats[b.book].status if b.book in heats else "NEW"
    if hide_red:
        bets = [b for b in bets if not b.account.startswith("RED")]
    rank = {"NEW": 0, "GREEN": 0, "AMBER": 1, "RED": 2, "FULL": 3}
    return sorted(bets, key=lambda b: (rank.get(b.account.split()[0] if b.account else "", 0), -b.ev_pct))


@dataclass
class Double:
    book: str
    leg1: Bet
    leg2: Bet
    odds: float
    fair_prob: float
    ev_pct: float
    kelly_pct: float
    stake: float
    account: str = ""


def find_doubles(
    bets: list[Bet],
    kelly_fraction: float,
    bankroll: float,
    max_kelly: float,
    round_to: float = 0.0,
    min_odds: float = 2.5,
    max_odds: float = 12.0,
    reuse_legs: bool = False,
    skip_red: bool = True,
) -> list[Double]:
    """Pair +EV singles from DIFFERENT games at the SAME bookie into doubles.

    Assumes the two games are independent, so fair prob = p1 * p2 and
    EV = (1 + ev1) * (1 + ev2) - 1. By default each leg is used once, best
    doubles first, so the list is a plan you can place as is.
    """
    by_book: dict[str, list[Bet]] = {}
    for b in bets:
        if skip_red and b.account.split()[:1] in (["RED"], ["FULL"]):
            continue
        by_book.setdefault(b.book, []).append(b)

    cands: list[Double] = []
    for book, legs in by_book.items():
        for i, a in enumerate(legs):
            for b in legs[i + 1:]:
                if (a.event, a.commence) == (b.event, b.commence):
                    continue  # same game: correlated, usually blocked or bet-builder priced
                odds = a.odds * b.odds
                if not (min_odds <= odds <= max_odds):
                    continue
                p = a.fair_prob * b.fair_prob
                ev = p * odds - 1
                if ev <= 0:
                    continue
                kelly = min((p * odds - 1) / (odds - 1) * kelly_fraction, max_kelly / 100)
                cands.append(Double(book, a, b, round(odds, 2), round(p, 4), round(ev * 100, 2),
                                    round(kelly * 100, 2), _round_stake(kelly * bankroll, round_to),
                                    a.account))
    rank = {"NEW": 0, "GREEN": 0, "": 0, "AMBER": 1, "RED": 2}
    cands.sort(key=lambda d: (rank.get(d.account, 0), -d.ev_pct))
    if reuse_legs:
        return cands
    used: set[int] = set()
    out = []
    for d in cands:
        if id(d.leg1) in used or id(d.leg2) in used:
            continue
        used.update((id(d.leg1), id(d.leg2)))
        out.append(d)
    return out


def _leg(b: Bet) -> str:
    sel = b.selection
    if b.point is not None:
        sel += f" {b.point:+g}" if b.market == "spreads" else f" {b.point:g}"
    return f"{sel} @{b.odds:.2f} ({b.event})"


def print_doubles(doubles: list[Double]) -> None:
    print()
    if not doubles:
        print("No +EV doubles.")
        return
    print("DOUBLES (legs from different games, same bookie)")
    for d in doubles:
        print(f"  {d.ev_pct:+.2f}%  stake £{d.stake:.0f}  ({d.kelly_pct:.2f}%)  {d.book} {d.account}  @{d.odds:.2f}")
        print(f"      1. {_leg(d.leg1)}  [{d.leg1.ev_pct:+.1f}%]")
        print(f"      2. {_leg(d.leg2)}  [{d.leg2.ev_pct:+.1f}%]")


def scan_summary(events: list[dict], sharp: str, soft: list[str], sports: str) -> dict:
    """What the run actually looked at, so an empty result doesn't look broken."""
    now = datetime.now(timezone.utc)
    upcoming = [e for e in events if (t := _parse_ts(e.get("commence_time"))) is None or t >= now]
    with_sharp = [e for e in upcoming if any(b["key"] == sharp for b in e.get("bookmakers", []))]
    per_book = {bk: sum(any(b["key"] == bk for b in e.get("bookmakers", [])) for e in with_sharp)
                for bk in soft}
    return {
        "sports": sorted({e.get("sport_title") or e.get("sport_key", "") for e in upcoming}) or [sports],
        "games": len(events),
        "started": len(events) - len(upcoming),
        "with_pinnacle": len(with_sharp),
        "books": {k: v for k, v in per_book.items() if v},
        "books_missing": [k for k, v in per_book.items() if not v],
        "credits": CREDITS.get("remaining"),
        "markets": _market_coverage(with_sharp, [sharp] + soft),
    }


def _market_coverage(events: list[dict], books: list[str]) -> dict:
    cov: dict = {}
    for e in events:
        for b in e.get("bookmakers", []):
            if b["key"] in books:
                for m in b.get("markets", []):
                    cov.setdefault(m["key"], {}).setdefault(b["key"], set()).add(e.get("id"))
    return {m: {b: len(ids) for b, ids in v.items()} for m, v in cov.items()}


def summary_text(s: dict) -> str:
    books = ", ".join(f"{k} ({v})" for k, v in s["books"].items()) or "none"
    out = (f"Scanned {s['games']} games ({s['started']} already started, skipped); "
           f"{s['with_pinnacle']} have Pinnacle prices. "
           f"Bookies with prices on those games: {books}. ")
    if s["books_missing"]:
        out += f"No prices from: {', '.join(s['books_missing'])}. "
    out += f"Sports: {', '.join(s['sports'][:12])}{' …' if len(s['sports']) > 12 else ''}."
    if s.get("markets"):
        out += " Markets (games priced): " + "; ".join(
            f"{m} " + ", ".join(f"{b} {n}" for b, n in v.items()) for m, v in s["markets"].items()) + "."
    if s["credits"] is not None:
        out += f" API credits left: {s['credits']}."
    return out


# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #
def print_table(bets: list[Bet]) -> None:
    if not bets:
        print("No +EV bets above the threshold.")
        return
    cols = [
        ("EV%", lambda b: f"{b.ev_pct:+.2f}"),
        ("Stake", lambda b: f"£{b.stake:.0f}"),
        ("Kelly%", lambda b: f"{b.kelly_pct:.2f}"),
        ("Book", lambda b: b.book),
        ("Odds", lambda b: f"{b.odds:.2f}"),
        ("Fair", lambda b: f"{b.fair_odds:.2f}"),
        ("Pinn", lambda b: f"{b.sharp_odds:.2f}"),
        ("Market", lambda b: b.market),
        ("Selection", lambda b: b.selection + (f" {b.point:+g}" if b.point is not None and b.market == "spreads" else f" {b.point:g}" if b.point is not None else "")),
        ("Event", lambda b: b.event),
        ("Kick-off (UK)", lambda b: uk_time(b.commence)),
        ("Acct", lambda b: b.account),
        ("Also at", lambda b: b.also),
        ("PinnAge", lambda b: "" if b.sharp_age_min is None else f"{b.sharp_age_min:.0f}m"),
        ("Gap", lambda b: "" if b.gap_min is None else f"{b.gap_min:.0f}m" + ("!" if b.gap_min > 5 else "")),
        ("Already bet on this game", lambda b: ("BOOK ALREADY BET TODAY " if b.done_book else "")
                                                + (("!! " + b.clash) if b.clash else "")),
    ]
    rows = [[f(b) for _, f in cols] for b in bets]
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, (h, _) in enumerate(cols)]
    print("  ".join(h.ljust(w) for (h, _), w in zip(cols, widths)))
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)))


KEPT: list = []  # (kick-off, game, competition) for every game the league filter kept


MARKET_NAMES = {"h2h": "Match result", "totals": "Total", "spreads": "Handicap", "btts": "BTTS",
                "double_chance": "Double chance", "draw_no_bet": "Draw no bet", "alternate_totals": "Total", "alternate_spreads": "Handicap",
                "alternate_totals_corners": "Corners", "totals_corners": "Corners"}


def bet_cmd(b: Bet) -> str:
    """The betlog 'add' command for a bet (Marco, 5 Dec 2026: a command for every bet).
    Paste it in Actions > Bet log on the phone, or put 'python3 betlog.py ' in front on the Mac."""
    import shlex
    sel = b.selection + ("" if b.point is None else (f" {b.point:+g}" if b.market == "spreads" else f" {b.point:g}"))
    return "add " + " ".join(shlex.quote(x) for x in [
        "--book", b.book, "--event", b.event, "--market", b.market, "--selection", sel,
        "--odds", f"{b.odds:.2f}", "--stake", f"{b.stake:.0f}", "--fair", f"{b.fair_odds:.3f}"]
        + (["--pinn", f"{b.sharp_odds:.2f}"] if b.sharp_odds else []))


def phone_text(bets: list[Bet], title: str, near: list[Bet] | None = None, limit: int = 15) -> str:
    """Short scan result for a phone notification (GitHub Actions run, 4 Dec 2026)."""
    done_bets = [b for b in bets if b.done_book]
    bets = [b for b in bets if not b.done_book]
    out = [f"{len(bets)} +EV bet{'s' if len(bets) != 1 else ''}. {BANKROLL_NOTE.get('text', '')}."
           + (f" {CREDITS['remaining']} left." if CREDITS.get("remaining") else "")]
    done = [n for n, u, d, f in ACCOUNTS if f]
    if done:
        out.append("Value bet done today: " + ", ".join(done))
    for b in bets[:limit]:
        pt = "" if b.point is None else (f" {b.point:+g}" if b.market == "spreads" else f" {b.point:g}")
        mk = MARKET_NAMES.get(b.market, b.market.replace("_", " "))
        ko = uk_time(b.commence)[-5:]
        out.append(f"\n{b.ev_pct:+.1f}%  {BOOK_NAMES.get(b.book, b.book)}  £{b.stake:.0f} @ {b.odds:.2f}\n"
                   f"{b.selection}{pt} ({mk})\n{b.event}, {ko}. Fair {b.fair_odds:.2f}, " + (f"Pinn {b.sharp_odds:.2f}" if b.sharp_odds else "from Pinn 1X2")
                   + (f"\n!! Already bet: {b.clash}" if b.clash else "")
                   + f"\nLog: {bet_cmd(b)}")
    if len(bets) > limit:
        out.append(f"\n+{len(bets) - limit} more in the GitHub run.")
    if done_bets:
        out.append(f"\nAt books already bet today ({len(done_bets)}), for info:")
        out += [f"· {b.ev_pct:+.1f}% {BOOK_NAMES.get(b.book, b.book)} {b.selection}"
                + ("" if b.point is None else (f" {b.point:+g}" if b.market == "spreads" else f" {b.point:g}"))
                + f" @{b.odds:.2f}, {b.event}" for b in done_bets[:10]]
    small = [b for b in (near or []) if b.ev_pct > 0]
    if small:
        out.append(f"\nAlso above 0% EV, no stake ({len(small)}):")
        out += [f"· {b.ev_pct:+.1f}% {BOOK_NAMES.get(b.book, b.book)}{' (bet today)' if b.done_book else ''} {b.selection}"
                + ("" if b.point is None else (f" {b.point:+g}" if b.market == "spreads" else f" {b.point:g}"))
                + f" @{b.odds:.2f}, {b.event}" for b in small[:10]]
        if len(small) > 10:
            out.append(f"· +{len(small) - 10} more in the GitHub run.")
    elif not bets and near:
        out.append("Closest: " + "; ".join(f"{b.ev_pct:+.1f}% {b.selection} @{b.odds:.2f} {b.book}" for b in near[:3]))
    if bets:
        out.append("\nCheck Pinnacle hasn't moved before you bet.")
    return "\n".join(out)


def write_html(bets: list[Bet], doubles: list | None, path: str, open_it: bool = True,
               summary: str = "", near: list[Bet] | None = None) -> None:
    """A simple page you can open in your browser."""
    import html
    import webbrowser
    e = html.escape

    def sel(b: Bet) -> str:
        t = b.selection
        if b.point is not None:
            t += f" {b.point:+g}" if b.market == "spreads" else f" {b.point:g}"
        return t

    import shlex

    def log_cmd(book, event, market, selection, odds, stake, fair, pinn=None) -> str:
        return ("python3 betlog.py add " + " ".join(shlex.quote(x) for x in [
            "--book", book, "--event", event, "--market", market, "--selection", selection,
            "--odds", f"{odds:.2f}", "--stake", f"{stake:.0f}", "--fair", f"{fair:.3f}"]
            + (["--pinn", f"{pinn:.2f}"] if pinn else [])))

    def gap_note(b: Bet) -> str:
        if b.gap_min is None:
            return ""
        warn = b.gap_min > 5
        return (f"<br><small class='{'warn' if warn else ''}'>"
                f"{'⚠ ' if warn else ''}prices {b.gap_min:.0f} min apart</small>")

    def copy_btn(cmd: str) -> str:
        return f"<button class=cp data-cmd=\"{e(cmd)}\">Copy log command</button>"

    rows = "".join(
        f"<tr class='{e((b.account.split() or [''])[0].lower())}'><td class='ev'>{b.ev_pct:+.2f}%</td><td><b>£{b.stake:.0f}</b></td>"
        f"<td>{e(b.book)}{'<br><small>also ' + e(b.also) + '</small>' if b.also else ''}</td><td><span class='acct'>{e(b.account)}</span></td><td><b>{b.odds:.2f}</b></td>"
        f"<td>{b.fair_odds:.2f}{gap_note(b)}</td><td>{e(sel(b))}</td><td>{e(b.market)}</td><td>{e(b.event)}"
        f"{'<br><small class=warn>⚠ Already bet on this game: ' + e(b.clash) + '</small>' if b.clash else ''}"
        f"{'<br><small class=warn>⚠ This book already has today&#39;s value bet</small>' if b.done_book else ''}</td>"
        f"<td>{e(uk_time(b.commence))}</td>"
        f"<td>{copy_btn(log_cmd(b.book, b.event, b.market, sel(b), b.odds, b.stake, b.fair_odds, b.sharp_odds))}</td></tr>"
        for b in bets
    ) or "<tr><td colspan=11>No +EV bets right now.</td></tr>"
    drows = ""
    for d in doubles or []:
        dcmd = log_cmd(d.book, f"{d.leg1.event} + {d.leg2.event}", "double",
                       f"Double: {sel(d.leg1)} + {sel(d.leg2)}", d.odds, d.stake, 1 / d.fair_prob)
        drows += (f"<tr><td class='ev'>{d.ev_pct:+.2f}%</td><td><b>£{d.stake:.0f}</b></td><td>{e(d.book)}</td>"
                  f"<td><b>{d.odds:.2f}</b></td><td>{e(sel(d.leg1))} @{d.leg1.odds:.2f}<br><small>{e(d.leg1.event)}</small></td>"
                  f"<td>{e(sel(d.leg2))} @{d.leg2.odds:.2f}<br><small>{e(d.leg2.event)}</small></td><td>{copy_btn(dcmd)}</td></tr>")
    nsec = ""
    if near:
        nrows = "".join(
            f"<tr><td class='m'>{b.ev_pct:+.2f}%</td><td>{e(b.book)}"
            f"{'<br><small class=warn>already bet today</small>' if b.done_book else ''}</td><td><b>{b.odds:.2f}</b></td>"
            f"<td>{b.fair_odds:.2f}</td><td>{e(sel(b))}</td><td>{e(b.market)}</td><td>{e(b.event)}</td>"
            f"<td>{e(uk_time(b.commence))}</td></tr>" for b in near)
        above = near[0].ev_pct > 0
        head = ("<h2>Also above 0% EV</h2><p class=m>Not bets: positive EV but below your minimum "
                "(+2%, or +3% above 2.50), so no stake.</p>") if above else (
                "<h2>Closest to +EV</h2><p class=m>Not bets. These are the best prices found that are "
                "still below your minimum EV, shown so you can see the scan worked.</p>")
        nsec = (head +
                "<table><tr><th>EV</th><th>Book</th><th>Odds</th><th>Fair</th><th>Bet</th>"
                "<th>Market</th><th>Game</th><th>Kick-off (UK)</th></tr>" + nrows + "</table>")
    if DETAIL.get("text"):
        nsec += ("<h2>Every price checked</h2><details><summary>Show all (game, market, line, book, odds, "
                 "Pinnacle, fair, EV%)</summary><pre>" + e(DETAIL["text"]) + "</pre></details>")
    if KEPT:
        nsec += ("<h2>Games scanned</h2><table><tr><th>Kick-off (UK)</th><th>Game</th><th>Competition</th></tr>"
                 + "".join(f"<tr><td>{e(t)}</td><td>{e(g)}</td><td>{e(c)}</td></tr>" for t, g, c in KEPT)
                 + "</table>")
    dsec = "" if doubles is None else (
        "<h2>Doubles</h2><table><tr><th>EV</th><th>Stake</th><th>Book</th><th>Odds</th><th>Leg 1</th><th>Leg 2</th><th></th></tr>"
        + (drows or "<tr><td colspan=6>No +EV doubles.</td></tr>") + "</table>")
    stamp = datetime.now(UK_TZ).strftime("%a %d %b %H:%M") + " UK time"
    # Marco, 6 Dec 2026: list the books already done today too, not only the open ones
    done_n = [n for n, u, d, f in ACCOUNTS if f]
    open_n = [n for n, u, d, f in ACCOUNTS if not f]
    accts = ((f"<div><span class='acc full'><b>Done today</b> (value bet placed, not scanned): "
              f"{e(', '.join(done_n))}</span></div>" if done_n else "")
             + (f"<div><span class='acc'><b>Open today</b>: {e(', '.join(open_n))}</span></div>" if open_n else ""))
    page = f"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>EV bets</title><style>
:root{{--bg:#fff;--fg:#1a1a1a;--mut:#666;--line:#e5e5e5;--ev:#0a7d32;--amber:#b06d00;--red:#b3261e}}
@media (prefers-color-scheme:dark){{:root{{--bg:#141414;--fg:#eee;--mut:#999;--line:#2a2a2a;--ev:#4cc775;--amber:#f0a83a;--red:#ff6b61}}}}
body{{background:var(--bg);color:var(--fg);font:14px/1.4 system-ui,sans-serif;margin:16px}}
table{{border-collapse:collapse;width:100%}}td,th{{padding:6px 8px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}}
th{{color:var(--mut);font-weight:500}}.ev{{color:var(--ev);font-weight:600}}small,.m{{color:var(--mut)}}
tr.amber .acct{{color:var(--amber)}}tr.red,tr.full{{opacity:.5}}tr.red .acct{{color:var(--red)}}
div.wrap{{overflow-x:auto}}.accts{{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 12px}}.acc{{border:1px solid var(--line);border-radius:999px;padding:4px 10px;font-size:13px}}.acc.full{{color:var(--red);border-color:var(--red)}}small.warn{{color:var(--amber)}}button.cp{{font:12px system-ui;padding:3px 8px;border:1px solid var(--line);border-radius:6px;background:transparent;color:var(--fg);cursor:pointer;white-space:nowrap}}.sum{{border:1px solid var(--line);border-radius:8px;padding:10px 12px}}</style>
<h1>EV bets</h1><p class=m>{e(BANKROLL_NOTE.get("text", ""))}. Updated {stamp}. Stakes already rounded. Fair = Pinnacle no-vig price. Bet only if the bookie still offers at least the odds shown, and check Pinnacle hasn't moved first.</p>
<div class=accts>{accts}</div>
<p class=sum>{e(summary)}</p>
<div class=wrap><h2>Singles</h2><table><tr><th>EV</th><th>Stake</th><th>Book</th><th>Account</th><th>Odds</th><th>Fair</th>
<th>Bet</th><th>Market</th><th>Game</th><th>Kick-off (UK)</th><th></th></tr>{rows}</table>{dsec}{nsec}</div>
<p class=m>After placing a bet, press its button and paste into Terminal (in the ev-finder folder) to log it.
Settle later with <code>python3 betlog.py settle ID --result win|loss|void</code>. <code>python3 betlog.py report</code> shows your bankroll.</p>
<script>
document.addEventListener("click", ev => {{
  const b = ev.target.closest("button.cp"); if (!b) return;
  const t = b.dataset.cmd, done = () => {{ b.textContent = "Copied"; setTimeout(() => b.textContent = "Copy log command", 1500); }};
  if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(t).then(done, fallback); else fallback();
  function fallback() {{ const a = document.createElement("textarea"); a.value = t; document.body.appendChild(a);
    a.select(); try {{ document.execCommand("copy"); done(); }} catch (e) {{ prompt("Copy this:", t); }} a.remove(); }}
}});
</script>"""
    Path(path).write_text(page, encoding="utf-8")
    print(f"Wrote {path}", file=sys.stderr)
    if open_it and not os.environ.get("GITHUB_ACTIONS"):
        webbrowser.open(Path(path).resolve().as_uri())


def write_csv(bets: list[Bet], path: str) -> None:
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(Bet.__dataclass_fields__))
        w.writeheader()
        for b in bets:
            w.writerow(asdict(b))
    print(f"Wrote {len(bets)} rows to {path}", file=sys.stderr)


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def _version() -> str:
    try:
        import subprocess
        return subprocess.run(["git", "-C", str(HERE), "log", "-1", "--format=%h %cd", "--date=format:%d %b %H:%M"],
                              capture_output=True, text=True, timeout=5).stdout.strip() or "?"
    except Exception:
        return "?"


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--extra-markets", nargs="?", const=",".join(EXTRA_FOOTBALL), default="",
                    help="also fetch these markets game by game (default set: "
                         + ",".join(EXTRA_FOOTBALL) + "). Costs about 1 credit per market per game")
    ap.add_argument("--list-markets", action="store_true",
                    help="show which markets each bookie has for the first 3 games, then stop")
    ap.add_argument("--provider", choices=["oddsrelay", "theoddsapi"], default=None,
                    help="odds source. Default: The Odds API (PROVIDER in .env); --provider oddsrelay for OddsRelay")
    ap.add_argument("--leagues", default=None,
                    help="top5 (default, plus Champions/Europa League), top10, all, or your own names, "
                         "comma separated (LEAGUES in .env)")
    ap.add_argument("--list-leagues", action="store_true",
                    help="show every competition in the feed and whether it's kept, then stop")
    ap.add_argument("--hours", type=float, default=None,
                    help="only games kicking off within this many hours (HOURS_AHEAD in .env, default 6; 0 = no limit)")
    ap.add_argument("--day", choices=["today", "tomorrow"],
                    help="only games starting today/tomorrow (UK time)")
    ap.add_argument("--nba", action="store_true",
                    help="scan the NBA instead of football: moneyline, point spread and total points, "
                         "main lines only, no player props. Looks NBA_HOURS_AHEAD hours ahead (default 6)")
    ap.add_argument("--nfl", action="store_true",
                    help="scan the NFL instead of football: moneyline, spreads and totals, main lines plus "
                         "alt lines near Pinnacle's. Looks NFL_HOURS_AHEAD hours ahead (default 6)")
    ap.add_argument("--sports", default="upcoming",
                    help="comma list of Odds API sport keys, 'football' (top leagues), or 'upcoming' (default)")
    ap.add_argument("--markets", default=None,
                    help="markets in the main (cheap, per-league) request. Default h2h,spreads,totals, "
                         "or just h2h when --extra-markets is used")
    ap.add_argument("--sharp", default="pinnacle")
    # The Odds API has no bet365 key for UK/EU (only bet365_au, AFL/NRL, paid).
    # Default = 9 UK soft books, so Pinnacle + 9 = 10 books = 1 region of quota.
    ap.add_argument("--books", default=DEFAULT_BOOKS,
                    help="comma list of soft books to check (Odds API bookmaker keys)")
    ap.add_argument("--devig", default="power",
                    choices=["multiplicative", "additive", "power", "shin", "worst"])
    ap.add_argument("--min-ev", type=float, default=2.0, help="minimum EV%% to show")
    ap.add_argument("--bankroll", type=float, default=None,
                    help="override the bankroll. Default: BANKROLL in .env (1000) plus settled P/L from bets.csv")
    ap.add_argument("--kelly-fraction", type=float, default=float(_env_setting("KELLY_FRACTION", "0.3")),
                    help="share of full Kelly to stake (KELLY_FRACTION in .env, default 0.3)")
    ap.add_argument("--max-kelly", type=float, default=float(_env_setting("MAX_STAKE_PCT", "3")),
                    help="cap stake at this %% of bankroll (MAX_STAKE_PCT in .env, default 3 = £30 on £1,000)")
    ap.add_argument("--min-odds", type=float, default=1.30)
    ap.add_argument("--max-odds", type=float, default=float(_env_setting("MAX_ODDS", "4.00")),
                    help="highest odds to bet (MAX_ODDS in .env, default 4.00)")
    ap.add_argument("--long-odds", type=float, default=float(_env_setting("LONG_ODDS", "2.50")),
                    help="above these odds a bet needs at least --long-min-ev (LONG_ODDS in .env)")
    ap.add_argument("--long-min-ev", type=float, default=float(_env_setting("LONG_ODDS_MIN_EV", "3")),
                    help="minimum EV%% for odds above --long-odds (LONG_ODDS_MIN_EV in .env, default 3)")
    ap.add_argument("--max-sharp-age", type=float, default=None,
                    help="skip Pinnacle lines older than N minutes")
    ap.add_argument("--all-lines", action="store_true",
                    help="check every alternate line (default: main line, plus goals within "
                         "ALT_GOALS_RANGE and corners within ALT_CORNERS_RANGE of it)")
    ap.add_argument("--max-ev", type=float, default=float(_env_setting("MAX_EV", "6")),
                    help="hide edges above this EV%% (MAX_EV in .env, default 6). Big edges are usually "
                         "errors or stale prices; taking them gets accounts reviewed")
    ap.add_argument("--round-to", type=float, default=5.0,
                    help="round stakes to the nearest multiple of this, minimum 5 (0 = no rounding)")
    ap.add_argument("--doubles", action="store_true",
                    help="also pair +EV legs from different games into doubles")
    ap.add_argument("--double-min-odds", type=float, default=2.5)
    ap.add_argument("--double-max-odds", type=float, default=12.0)
    ap.add_argument("--reuse-legs", action="store_true",
                    help="list every pairing (default: each leg used once)")
    ap.add_argument("--log", default=str(HERE / "bets.csv"),
                    help="bet log from betlog.py; adds each account's heat (default bets.csv)")
    ap.add_argument("--hide-red", action="store_true", help="hide bets at RED accounts")
    ap.add_argument("--sample", help="read events from this JSON file instead of the API")
    ap.add_argument("--save-raw", help="save the raw API response to this file")
    ap.add_argument("--html", nargs="?", const=str(HERE / "ev_bets.html"),
                    help="write a browser page (default ev_bets.html) and open it")
    ap.add_argument("--csv", help="also write results to this CSV file")
    ap.add_argument("--phone", help="also write a short phone-friendly result to this text file")
    ap.add_argument("--open-books-only", action="store_true",
                    help="only ask for books with no value bet logged today (fewer books = fewer credits); "
                         "stops for free when every book is done")
    ap.add_argument("--detail", nargs="?", const=str(HERE / "detail.txt"), default=None,
                    help="write every price checked (game, market, line, book, odds, Pinnacle fair, EV%%) to this "
                         "file (default detail.txt) and add it to the results page. For checking the scan works")
    ap.add_argument("--tokens", action="store_true",
                    help="show your credit/token balance (OddsRelay: also what the first part of a scan would cost now). Free, spends nothing")
    a = ap.parse_args(argv)
    a.us = "nba" if a.nba else ("nfl" if a.nfl else None)
    us = US_SPORTS.get(a.us)

    soft = [b.strip() for b in a.books.split(",") if b.strip()]
    # Books on hold because the feed's prices didn't match the bookie's own site (BallyBet, 1 Dec 2026).
    # Set PAUSED_BOOKS= (empty) in .env to bring them back.
    paused = [b.strip() for b in _env_setting("PAUSED_BOOKS", "").split(",") if b.strip()]
    if any(b in soft for b in paused):
        print(f"Paused (prices not verified): {', '.join(b for b in soft if b in paused)}", file=sys.stderr)
        soft = [b for b in soft if b not in paused]
    listed_books = list(soft)  # every book, incl. ones skipped below, for the done/open list
    if a.open_books_only:
        # Timed scans (Marco, 5 Dec 2026): a book that has hit its daily value-bet limit (betlog.daily_limit)
        # today needn't be fetched. Pinnacle + up to 9 books = 1 region = half the credits.
        from betlog import read_log as _rl0, book_done as _done0
        _rows0 = _rl0(Path(a.log)) if Path(a.log).exists() else []
        done0 = [b for b in soft if _done0(_rows0, b)]
        soft = [b for b in soft if b not in done0]
        if done0:
            print(f"Value bet already done today, not fetched: {', '.join(BOOK_NAMES.get(b, b) for b in done0)}",
                  file=sys.stderr)
        if not soft:
            print("Every book has its value bet for today. Nothing to scan.", file=sys.stderr)
            if a.phone:
                Path(a.phone).write_text("0 +EV bets. Every book has its value bet for today.")
            return
    if us:
        # NBA (Marco, 3 Dec 2026), NFL (7 Dec): main lines only. Tip-offs are about 00:00-03:30 UK, so look further ahead.
        # Alt spreads/totals near the main line: OddsRelay returns every line in "handicap"/"over_under";
        # The Odds API needs the per-game alternate_* markets.
        a.sports, a.markets = us["key"], "h2h,spreads,totals"
        a.extra_markets = "alternate_spreads,alternate_totals"
        if a.hours is None and not a.day:
            a.hours = float(_env_setting(us["hours"], "6") or 0)
    a.leagues_given = a.leagues is not None
    a.leagues = a.leagues or _env_setting("LEAGUES", "top5")
    a.markets_given = a.markets is not None
    if a.markets is None:
        a.markets = "h2h" if a.extra_markets else "h2h,spreads,totals"
    markets = [m.strip() for m in a.markets.split(",") if m.strip()]

    window = day_window(a.day) if a.day else None
    hours = a.hours if a.hours is not None else float(_env_setting("HOURS_AHEAD", "6") or 0)
    if a.hours is None and a.day == "tomorrow":
        hours = 0  # asking for tomorrow means all of tomorrow unless --hours is given
    if hours > 0 and not a.sample:
        from datetime import timedelta
        now = datetime.now(timezone.utc)
        lo, hi = now, now + timedelta(hours=hours)
        if window:
            lo, hi = max(lo, window[0]), min(hi, window[1])
        if hi <= lo:
            sys.exit(f"No time left in that window: --day {a.day} and the next {hours:g} hours don't overlap. "
                     f"Try --hours 0 for no limit.")
        window = (lo, hi)
        print(f"Only games kicking off in the next {hours:g} hours (until {hi.astimezone(UK_TZ):%a %H:%M} UK). "
              f"Use --hours 0 for no limit.", file=sys.stderr)
    sports = FOOTBALL if a.sports.strip().lower() in ("football", "soccer") else a.sports.split(",")
    provider = a.provider or DEFAULT_PROVIDER
    if provider == "theoddsapi" and not us and a.sports == "upcoming":
        # Football on The Odds API: one request per competition with games in the window (main
        # 1X2), then per game: goals, corners, BTTS, double chance (ODDS_API_FOOTBALL_MARKETS).
        a.sports = "football"
        if not a.extra_markets:
            a.extra_markets = _env_setting("ODDS_API_FOOTBALL_MARKETS", ",".join(EXTRA_FOOTBALL))
        if a.markets == "h2h,spreads,totals" and not a.markets_given:
            a.markets = "h2h"
        markets = [m.strip() for m in a.markets.split(",") if m.strip()]
    if a.sample:
        events = [e for e in json.loads(Path(a.sample).read_text()) if in_window(e, window)]
    elif provider == "oddsrelay" and a.us == "nfl":
        sys.exit("The NFL scan needs The Odds API (--provider theoddsapi).")
    elif provider == "oddsrelay":
        import oddsrelay
        key = _env_setting("ODDSRELAY_API_KEY", "")
        if not key:
            sys.exit("Add ODDSRELAY_API_KEY=... to your .env (or use --provider theoddsapi)")
        or_sport = "soccer" if a.sports.strip().lower() in ("football", "soccer", "upcoming") else a.sports
        if a.tokens:
            oddsrelay.show_tokens(soft, window, key, or_sport, oddsrelay.NBA_MARKETS if a.nba else None)
            return
        print(f"ev-finder version {_version()}. Odds from OddsRelay ({or_sport})", file=sys.stderr)
        keep = wanted = mmap = None
        if a.nba:
            import leagues as lg
            keep, mmap = lg.is_nba, oddsrelay.NBA_MARKETS
        elif not a.list_leagues and or_sport == "soccer":
            import leagues as lg
            _names = lg.allowed_names(a.leagues)
            keep = lambda ev: lg.keep(ev, _names)
            wanted = lambda title, ckey: lg.wanted_competition(title, ckey, _names)
        events = oddsrelay.fetch_events(soft, a.sharp, window, key,
                                        int(_env_setting("OR_MAX_TOKENS", "5000")), or_sport, keep=keep, mmap=mmap)
        if a.nba:
            events = [ev for ev in events if lg.is_nba(ev)]
        # (Asking OddsRelay only for chosen competitions was tried on 2 Dec 2026: the UK call cost
        # the same ~185 tokens either way and it missed leagues, so every run reads the full board.)
        if oddsrelay.TOKENS.get("X-Tokens-Remaining"):
            CREDITS["remaining"] = f"{oddsrelay.TOKENS['X-Tokens-Remaining']} OddsRelay tokens"
        if a.save_raw:
            Path(a.save_raw).write_text(json.dumps(events, indent=1))
    else:
        key = load_api_key()
        gone = [b for b in soft if b in NOT_ON_ODDS_API]
        soft = [b for b in soft if b not in NOT_ON_ODDS_API]
        listed_books = [b for b in listed_books if b not in NOT_ON_ODDS_API]  # not scanned, so not "open"
        if gone:
            print(f"Not on The Odds API, so not scanned: {', '.join(BOOK_NAMES.get(b, b) for b in gone)}",
                  file=sys.stderr)
        api_books = [a.sharp] + [ODDS_API_KEYS.get(b, b) for b in soft]
        if a.tokens:
            odds_api_sports(key)
            print(f"The Odds API: {CREDITS.get('remaining', '?')} credits left, "
                  f"{CREDITS.get('used_month', '?')} used this month. This check cost nothing.")
            n = len(api_books)
            print(f"A scan asks for {n} bookies = {-(-n // 10)} region(s): each competition with games costs "
                  f"{-(-n // 10)} credit(s) per market, and each game about {-(-n // 10)} per extra market.")
            return
        if a.sports.strip().lower() in ("football", "soccer"):
            sports = football_sport_keys(key, a.leagues)
            print(f"The Odds API: checking {len(sports)} competitions ({len(api_books)} bookies)", file=sys.stderr)
        else:
            odds_api_sports(key)  # free; notes the credit balance before the scan
        events = []
        for sport in sports:
            events += fetch_odds(sport.strip(), markets, api_books, key, window)
        for ev in events:
            for b in ev.get("bookmakers", []):
                b["key"] = FROM_ODDS_API.get(b["key"], b["key"])
        if a.list_markets:
            list_event_markets(events, api_books, key)
            return
        extra = [m.strip() for m in a.extra_markets.split(",") if m.strip()]
        if extra:
            # Per-game markets cost credits per game, so only for games Pinnacle prices and,
            # for football, that pass the league filter.
            want = [ev for ev in events if any(b["key"] == a.sharp for b in ev.get("bookmakers", []))]
            if a.sports.strip().lower() in ("football", "soccer"):
                import leagues as lg
                names = lg.allowed_names(a.leagues)
                want = [ev for ev in want if lg.keep(ev, names)]
            # Ban-risk filter: no Eredivisie corners, so don't pay for them either.
            ere = [ev for ev in want if "eredivisie" in lg.norm(f"{ev.get('sport_title', '')} {ev.get('sport_key', '')}")] \
                if a.sports.strip().lower() in ("football", "soccer") else []
            no_corners = [m for m in extra if "corners" not in m]
            if ere and no_corners:
                add_event_markets(ere, no_corners, api_books, key)
            rest = [ev for ev in want if ev not in ere]
            if rest:
                add_event_markets(rest, extra, api_books, key)
            for ev in want:
                for b in ev.get("bookmakers", []):
                    b["key"] = FROM_ODDS_API.get(b["key"], b["key"])
        if a.save_raw:
            Path(a.save_raw).write_text(json.dumps(events, indent=1))
        try:
            used = int(float(CREDITS["start"])) - int(float(CREDITS["remaining"]))
            print(f"This scan used {used} Odds API credits ({CREDITS['remaining']} left)", file=sys.stderr)
        except (KeyError, ValueError):
            pass

    if a.bankroll is None:
        from betlog import current_bankroll, read_log
        start = float(_env_setting("BANKROLL", "1000"))
        a.bankroll = current_bankroll(start, read_log(Path(a.log)))
        print(f"Bankroll £{a.bankroll:,.2f} (start £{start:,.0f} + settled P/L)", file=sys.stderr)
    BANKROLL_NOTE["text"] = f"Bankroll £{a.bankroll:,.2f}"
    from betlog import read_log as _rl, ev_today as _today, daily_limit as _lim
    _rows = _rl(Path(a.log)) if Path(a.log).exists() else []
    for bk in listed_books:
        n, lim = _today(_rows, bk), _lim(bk)
        done = n >= lim
        ACCOUNTS.append((BOOK_NAMES.get(bk, bk), "done" if done else ("open" if not n else f"open ({n}/{lim})"), 0, done))
    print("Today (value bets per book, 2 at some books): " + ", ".join(f"{n} {u}" for n, u, d, f in ACCOUNTS), file=sys.stderr)

    is_football = not us and (a.sports.strip().lower() in ("football", "soccer") or a.sports.startswith("soccer")
                                 or (provider == "oddsrelay" and not a.sample))
    if a.list_leagues or (is_football and not a.sample) or a.leagues_given:
        import leagues as lg
        names = lg.allowed_names(a.leagues)
        counts: dict = {}
        for ev in events:
            t = ev.get("sport_title") or ev.get("sport_key", "")
            counts.setdefault(t, [0, lg.keep(ev, names)])[0] += 1
        if a.list_leagues:
            for t, (n, k) in sorted(counts.items(), key=lambda x: -x[1][0]):
                print(f"{'KEEP' if k else '    '}  {n:>3}  {t}")
            return
        before = len(events)
        all_events = events
        events = [ev for ev in events if lg.keep(ev, names)]
        # Ban-risk filter (Marco, 2 Dec 2026): no corners bets on Eredivisie games (thin market).
        n_cut = 0
        for ev in events:
            if "eredivisie" in lg.norm(f"{ev.get('sport_title', '')} {ev.get('competition_key', '')}"):
                for bm in ev.get("bookmakers", []):
                    before_m = len(bm.get("markets", []))
                    bm["markets"] = [m for m in bm.get("markets", []) if "corners" not in m.get("key", "")]
                    n_cut += before_m - len(bm["markets"])
        if n_cut:
            print("  Eredivisie corners left out (ban-risk filter)", file=sys.stderr)
        print(f"Leagues '{a.leagues}': kept {len(events)} of {before} games", file=sys.stderr)
        for ev in sorted(events, key=lambda x: x.get("commence_time") or ""):
            KEPT.append((uk_time(ev.get("commence_time")), f"{ev.get('home_team')} v {ev.get('away_team')}",
                         ev.get("sport_title") or ev.get("sport_key", "")))
        for t, g, c in KEPT:
            print(f"  Kept: {t}  {g}  ({c})", file=sys.stderr)
        dropped: dict = {}
        for ev in all_events:
            if not lg.keep(ev, names):
                t = ev.get("sport_title") or ev.get("sport_key", "")
                ck = ev.get("competition_key") or ""
                label = f"{t} [{ck}]" if ck and ck != t else t
                dropped[label] = dropped.get(label, 0) + 1
        if dropped:
            top = sorted(dropped.items(), key=lambda x: -x[1])[:25]
            print("  Left out: " + "; ".join(f"{t} ({n})" for t, n in top), file=sys.stderr)

    nba_kw = {"alt_range": us["alt"], "skip_quarter": False} if us else {}
    if us:
        # Games scanned table on the NBA page too (Marco, 6 Dec 2026)
        for ev in sorted(events, key=lambda x: x.get("commence_time") or ""):
            KEPT.append((uk_time(ev.get("commence_time")), f"{ev.get('home_team')} v {ev.get('away_team')}", us["label"]))
        # How many spread/total lines Pinnacle offers per game (shows whether alt lines came through)
        nl = {"spreads": [], "totals": []}
        for ev in events:
            for bm in ev.get("bookmakers", []):
                if bm["key"] != a.sharp:
                    continue
                for f in nl:
                    pts = {abs(o.get("point") or 0) for m in bm["markets"] if family(m["key"]) == f
                           for o in m["outcomes"]}
                    if pts:
                        nl[f].append(len(pts))
        print(f"{us['label']} lines at Pinnacle per game: " + ", ".join(
            f"{f} {sum(v) / len(v):.1f}" for f, v in nl.items() if v) + f" (alt range: spreads "
            f"±{us['alt']['spreads']:g}, totals ±{us['alt']['totals']:g})", file=sys.stderr)
    bets = find_bets(
        events, a.sharp, soft, a.devig, a.min_ev, a.kelly_fraction, a.bankroll,
        a.max_kelly, a.min_odds, a.max_odds, a.max_sharp_age,
        main_only=not a.all_lines, max_ev=a.max_ev, round_to=a.round_to,
        long_odds=a.long_odds, long_min_ev=a.long_min_ev, **nba_kw,
    )
    # Every +EV price at every open book, its own row, best EV first (Marco, 3 Dec 2026:
    # no "best pick per book", no collapsing to the best price).
    bets = sorted(apply_heat(drop_logged(bets, Path(a.log)), Path(a.log), a.hide_red), key=lambda b: -b.ev_pct)
    summary = summary_text(scan_summary(events, a.sharp, soft, a.sports))
    if not a.sample and provider == "oddsrelay":
        summary += (" Source: OddsRelay. Every bookie on it was read within the last 2.5 minutes, "
                    "but check Pinnacle hasn't moved before you bet.")
    # near misses: same filters, but below the EV threshold
    near = [b for b in find_bets(
        events, a.sharp, soft, a.devig, -100.0, a.kelly_fraction, a.bankroll,
        a.max_kelly, a.min_odds, a.max_odds, a.max_sharp_age,
        main_only=not a.all_lines, max_ev=a.max_ev, round_to=a.round_to,
        long_odds=a.long_odds, long_min_ev=a.long_min_ev, **nba_kw,
    ) if b.ev_pct < a.min_ev][:5]
    # Every other price above 0% EV (Marco, 5 Dec 2026): shown as a list with no stake, below the bets.
    # The bet rules (+2%, +3% above 2.50) still decide what is a bet.
    shown = {(b.book, b.event, b.market, b.selection, b.point) for b in bets}
    small = [b for b in find_bets(
        events, a.sharp, soft, a.devig, 0.0, a.kelly_fraction, a.bankroll,
        a.max_kelly, a.min_odds, a.max_odds, a.max_sharp_age,
        main_only=not a.all_lines, max_ev=a.max_ev, round_to=a.round_to,
        long_odds=a.long_odds, long_min_ev=0.0, **nba_kw,
    ) if b.ev_pct > 0 and (b.book, b.event, b.market, b.selection, b.point) not in shown]
    small = sorted(drop_logged(small, Path(a.log)), key=lambda b: -b.ev_pct)
    _seen: set = set()  # a book listing the same line in two markets (e.g. totals + alternate_totals)
    small = [b for b in small if not ((k := (b.book, b.event, b.market, b.selection, b.point)) in _seen
                                       or _seen.add(k))]
    if small:
        near = small
    if a.detail:
        # Every price compared with Pinnacle, whatever its EV (Marco, 5 Dec 2026: to check scans work).
        allp = find_bets(events, a.sharp, soft, a.devig, -1000.0, a.kelly_fraction, a.bankroll,
                         a.max_kelly, 1.01, 1000.0, None, main_only=not a.all_lines, max_ev=None,
                         round_to=a.round_to, long_odds=1000.0, long_min_ev=-1000.0, **nba_kw)
        allp.sort(key=lambda b: (b.commence or "", b.event, b.market, b.point if b.point is not None else 0,
                                 b.selection, -b.ev_pct))
        lines = [f"Every price checked: {len(allp)} (game | market | line | selection | book | odds | "
                 f"Pinnacle | fair | EV%)"]
        cur = None
        for b in allp:
            if b.event != cur:
                cur = b.event
                lines.append(f"\n{uk_time(b.commence)}  {b.event}")
            pt = "" if b.point is None else (f"{b.point:+g}" if b.market == "spreads" else f"{b.point:g}")
            lines.append(f"  {MARKET_NAMES.get(b.market, b.market):<13} {pt:>5}  {b.selection[:28]:<28} "
                         f"{BOOK_NAMES.get(b.book, b.book):<18} {b.odds:>6.2f}  Pinn {(f'{b.sharp_odds:5.2f}' if b.sharp_odds else '  1X2'):>5}  "
                         f"fair {b.fair_odds:>5.2f}  {b.ev_pct:+6.2f}%")
        Path(a.detail).write_text("\n".join(lines) + "\n", encoding="utf-8")
        DETAIL["text"] = "\n".join(lines)
        print(f"Every price checked ({len(allp)}) written to {a.detail}", file=sys.stderr)
    print(summary, file=sys.stderr)
    print_table(bets)
    if bets:
        print("\nLog a bet once placed (change --stake/--odds if they differ):")
        for b in bets:
            print(f"  python3 betlog.py {bet_cmd(b)}")
    if small:
        print(f"\nAlso above 0% EV (below your bet minimum, no stake): {len(small)}")
        for b in small:
            pt = "" if b.point is None else (f" {b.point:+g}" if b.market == "spreads" else f" {b.point:g}")
            print(f"  {b.ev_pct:+.2f}%  {BOOK_NAMES.get(b.book, b.book) + (' (bet today)' if b.done_book else ''):<18} {b.odds:.2f}  "
                  f"{b.selection}{pt} ({MARKET_NAMES.get(b.market, b.market)})  {b.event}  {uk_time(b.commence)}")
    elif not bets and near:
        print("Closest to +EV: " + "; ".join(
            f"{b.ev_pct:+.2f}% {b.selection} @{b.odds:.2f} {b.book}" for b in near))
    doubles = None
    if a.doubles:
        doubles = find_doubles(
            bets, a.kelly_fraction, a.bankroll, a.max_kelly, a.round_to,
            a.double_min_odds, a.double_max_odds, a.reuse_legs, skip_red=True)
        print_doubles(doubles)
    if a.html:
        write_html(bets, doubles, a.html, open_it=True, summary=summary, near=near)
    if a.csv:
        write_csv(bets, a.csv)
    if a.phone:
        Path(a.phone).write_text(phone_text(bets, us["label"] if us else "Football", near))


if __name__ == "__main__":
    main()
