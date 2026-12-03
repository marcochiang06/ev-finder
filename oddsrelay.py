"""OddsRelay (https://oddsrelay.io) as the odds source.

Reads the raw board (GET /v2/odds/raw), which lists every venue's own prices:
  - region "uk"     -> the soft books (Paddy Power, Sky Bet, Unibet, William Hill, BallyBet, BoyleSports)
  - region "global" -> Pinnacle
The two are merged by event id (OddsRelay keeps one id per fixture across regions) and
turned into the same shape The Odds API returns, so the rest of the tool is unchanged.

The key goes in .env as ODDSRELAY_API_KEY and is sent as a header, never in the URL.
Every call is priced first with quote=true (free); a run stops before spending more than
OR_MAX_TOKENS (default 5000) tokens.
"""

from __future__ import annotations

import gzip
import re
import json
import socket
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

BASE = "https://api.oddsrelay.io"

# OddsRelay venue key -> the name this tool uses everywhere else (bet log, BOOKS, limits)
VENUES = {
    "paddy_power": "paddypower",
    "sky_bet": "skybet",
    "unibet": "unibet_uk",
    "william_hill": "williamhill",
    "bally_bet": "ballybet",
    "boylesports": "boylesports",
    "sportingbet": "sportingbet",
    "livescore_bet": "livescorebet",
    "betuk": "betuk",
    "grosvenor": "grosvenor",  # same key on The Odds API
    "bet365": "bet365",  # not on The Odds API for the UK
    "betano": "betano",  # The Odds API lists Betano outside its UK region; UK coverage unconfirmed
    # Pending accounts (Dec 2026): ready for BOOKS once open
    "betfair_sportsbook": "betfair_sb_uk",
    "virgin_bet": "virginbet",
    "betvictor": "betvictor",  # same key on The Odds API
    "tote": "tote",
    "betfred": "betfred_uk",
    "pinnacle": "pinnacle",
}
TO_VENUE = {v: k for k, v in VENUES.items()}

# OddsRelay market key -> this tool's market key
# NBA (Marco, 3 Dec 2026): main lines only, no player props.
NBA_MARKETS = {"h2h": "h2h", "handicap": "spreads", "over_under": "totals"}

MARKETS = {
    "h2h": "h2h",
    "over_under": "totals",
    "corners_over_under": "alternate_totals_corners",  # family() maps it to totals_corners
    "btts": "btts",
    "double_chance": "double_chance",
}

TOKENS: dict = {}


class OddsRelayError(SystemExit):
    pass


def _get(path: str, params: dict, key: str) -> tuple[dict, dict]:
    """_get_once with retries: a dropped connection or a busy server gets 3 more tries."""
    import http.client
    import time
    for attempt in range(4):
        try:
            return _get_once(path, params, key)
        except (ConnectionError, TimeoutError, socket.timeout, http.client.HTTPException) as e:
            err = e
        except urllib.error.HTTPError as e:
            if e.code not in (429, 500, 502, 503, 504):
                raise
            err = e
        if attempt < 3:
            wait = 2 * (attempt + 1)
            print(f"  OddsRelay connection dropped ({type(err).__name__}), trying again in {wait}s...",
                  file=sys.stderr)
            time.sleep(wait)
    raise OddsRelayError(f"Couldn't reach OddsRelay after 4 tries ({err}). Try again in a minute.")


def _get_once(path: str, params: dict, key: str) -> tuple[dict, dict]:
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
    headers = {"Authorization": f"Bearer {key}", "Accept-Encoding": "gzip",
               "User-Agent": "ev-finder/1.0"}
    openers = [urllib.request.build_opener()]
    if urllib.request.getproxies():
        openers.append(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    last = None
    for op in openers:
        try:
            with op.open(urllib.request.Request(url, headers=headers), timeout=60) as resp:
                body = resp.read()
                if resp.headers.get("Content-Encoding", "").lower() in ("gzip", "x-gzip") or body[:2] == b"\x1f\x8b":
                    body = gzip.decompress(body)
                for h in ("X-Tokens-Cost", "X-Tokens-Remaining", "X-Tokens-Reset"):
                    if resp.headers.get(h) is not None:
                        TOKENS[h] = resp.headers.get(h)
                return json.loads(body), dict(resp.headers)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504):
                raise  # busy: _get tries again
            raw = e.read()
            try:
                raw = gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw
                err = json.loads(raw).get("error", {})
            except Exception:
                err = {"code": str(e.code), "message": raw[:200].decode(errors="replace")}
            hints = {
                "missing_api_key": "Add ODDSRELAY_API_KEY=... to your .env.",
                "invalid_api_key": "OddsRelay rejected the key. Check ODDSRELAY_API_KEY in .env.",
                "insufficient_tokens": "Not enough OddsRelay tokens left for this request.",
                "bookmaker_not_in_plan": "Your OddsRelay plan doesn't include one of the books.",
                "market_not_in_plan": "Your OddsRelay plan doesn't include one of the markets.",
                "region_not_in_scope": "Your OddsRelay key doesn't cover this region.",
            }
            code = err.get("code", e.code)
            extra = f" Valid: {err['valid']}" if err.get("valid") else ""
            raise OddsRelayError(f"OddsRelay error {e.code} {code}: {hints.get(code, err.get('message', ''))}{extra}")
        except urllib.error.URLError as e:
            last = e
            continue
    reason = getattr(last, "reason", last)
    if isinstance(reason, socket.gaierror):
        raise OddsRelayError("Couldn't look up api.oddsrelay.io. Check your internet, VPN or DNS filter.")
    raise OddsRelayError(f"Couldn't reach OddsRelay: {reason}")


def _walk(params: dict, key: str, budget: dict) -> list[dict]:
    """Price the request (free), then read every page if it fits the budget."""
    q, _ = _get("/v2/odds/raw", {**params, "quote": "true"}, key)
    cost = int(q.get("cost", 0))
    left = q.get("remaining")
    print(f"  OddsRelay quote: {cost} tokens (you have {left})", file=sys.stderr)
    if cost > budget["left"]:
        raise OddsRelayError(
            f"This scan would cost about {cost} OddsRelay tokens, over this run's limit of "
            f"{budget['left']} (OR_MAX_TOKENS in .env). Narrow it (e.g. --day tomorrow) or raise the limit.")
    budget["left"] -= cost
    events, cursor = [], None
    while True:
        p = dict(params, limit=250)
        if cursor:
            p["cursor"] = cursor
        data, _ = _get("/v2/odds/raw", p, key)
        events += data.get("data", [])
        cursor = (data.get("meta") or {}).get("next_cursor")
        if not cursor:
            break
    return events


def _norm_name(o: dict, mkey: str, home: str, away: str) -> str | None:
    side = o.get("side")
    name = (o.get("name") or "").strip()
    low = name.lower()
    if mkey in ("over_under", "corners_over_under"):
        if side in ("over", "under"):
            return side.capitalize()
        return "Over" if low.startswith("over") else "Under" if low.startswith("under") else None
    if mkey == "h2h":
        if side == "home":
            return home
        if side == "away":
            return away
        if side == "draw" or low in ("draw", "x", "tie"):
            return "Draw"
        return home if low == home.lower() else away if low == away.lower() else None
    if mkey == "handicap":  # point spread: one outcome per team
        if side in ("home", "away"):
            return home if side == "home" else away
        base = re.sub(r"\s*[+-]?\d+(\.\d+)?\s*$", "", name).strip().lower()
        return home if base in (home.lower(), "home", "1") else away if base in (away.lower(), "away", "2") else None
    if mkey == "btts":
        return "Yes" if low.startswith("y") else "No" if low.startswith("n") else None
    if mkey == "double_chance":
        return _dc_name(name, home, away)
    return name


def _dc_name(name: str, home: str, away: str) -> str | None:
    """'1X', 'Home or Draw', 'Arsenal/Draw' ... -> 'Arsenal or Draw' (home, draw, away order)."""
    low = name.lower().replace(" ", "")
    codes = {"1x": ("home", "draw"), "x2": ("draw", "away"), "12": ("home", "away")}
    if low in codes:
        parts = codes[low]
    else:
        bits = [b.strip().lower() for b in name.replace("/", " or ").replace("&", " or ").split(" or ") if b.strip()]

        def which(b: str) -> str | None:
            if b in ("draw", "x", "tie"):
                return "draw"
            if b in ("home", "1") or b == home.lower():
                return "home"
            if b in ("away", "2") or b == away.lower():
                return "away"
            return None
        parts = tuple(which(b) for b in bits)
        if len(parts) != 2 or None in parts or parts[0] == parts[1]:
            return None
    order = {"home": 0, "draw": 1, "away": 2}
    label = {"home": home, "draw": "Draw", "away": away}
    a, b = sorted(parts, key=order.get)
    return f"{label[a]} or {label[b]}"


def _convert_book(book: dict, home: str, away: str, mmap: dict | None = None) -> dict | None:
    name = VENUES.get(book["key"])
    if not name:
        return None
    mmap = mmap or MARKETS
    markets = []
    for m in book.get("markets", []):
        mk = mmap.get(m["key"])
        if not mk:
            continue
        outs = []
        for o in m.get("outcomes", []):
            price = o.get("price")
            n = _norm_name(o, m["key"], home, away)
            if not n or not price or price <= 1:
                continue
            d = {"name": n, "price": float(price)}
            if m["key"] in ("over_under", "corners_over_under"):
                pt = o.get("point")
                if pt is None:
                    # Some venues give the line only in the name ("Over 9.5 Corners")
                    hit = re.search(r"(\d+(?:\.\d+)?)", o.get("name") or "")
                    pt = float(hit.group(1)) if hit else None
                if pt is None:
                    continue  # a total without its line can't be matched safely
                d["point"] = float(pt)
            if m["key"] == "handicap":
                pt = o.get("point")
                if pt is None:
                    hit = re.search(r"([+-]?\d+(?:\.\d+)?)\s*$", o.get("name") or "")
                    pt = float(hit.group(1)) if hit else None
                if pt is None:
                    continue  # a spread without its line can't be matched safely
                d["point"] = float(pt)
            if any(x["name"] == d["name"] and x.get("point") == d.get("point") for x in outs):
                continue  # duplicate listing of the same outcome
            outs.append(d)
        if outs:
            # OddsRelay's last_update is when a price last CHANGED, not when it was read
            # (a quiet market looks old while still live), so it isn't passed on. Freshness
            # comes from the board itself: a venue not read in its window (<= 150 s) is dropped.
            markets.append({"key": mk, "outcomes": outs})
    return {"key": name, "title": book.get("title", name), "markets": markets} if markets else None


HERE = __import__("pathlib").Path(__file__).resolve().parent
COMP_CACHE = HERE / ".competitions_cache.json"   # OddsRelay's competition list, refreshed daily
LEARNED = HERE / ".league_keys.json"             # competition keys of games kept on past runs
DAY = 20 * 3600


def _load(path) -> dict:
    try:
        return json.loads(path.read_text())
    except Exception:
        return {}


def _save(path, data: dict) -> None:
    try:
        path.write_text(json.dumps(data, indent=1))
    except Exception:
        pass


def _competitions(key: str) -> list[tuple[str, str]]:
    """(key, title) for every soccer competition OddsRelay lists, cached for a day."""
    import time
    cache = _load(COMP_CACHE)
    if cache.get("at", 0) > time.time() - DAY and cache.get("items"):
        return [tuple(x) for x in cache["items"]]
    data, _ = _get("/v2/sports", {}, key)
    found: dict[str, str] = {}

    def walk(x):
        if isinstance(x, dict):
            k = x.get("competition_key") or x.get("key")
            if isinstance(k, str) and k.startswith("soccer"):
                found[k] = str(x.get("title") or x.get("name") or x.get("sport_title") or x.get("description") or k)
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(data)
    if found:
        _save(COMP_CACHE, {"at": time.time(), "items": sorted(found.items())})
    return sorted(found.items())


def _pick_keys(key: str, wanted) -> tuple[list[str], str]:
    """Competition keys to ask for, or [] (with the reason) to scan everything."""
    import time
    learned = _load(LEARNED)
    if learned.get("full_at", 0) < time.time() - DAY:
        return [], "daily full scan to learn competition names"
    try:
        comps = _competitions(key)
    except (OddsRelayError, Exception) as e:  # noqa: BLE001
        return [], f"couldn't read OddsRelay's competition list ({e})"
    keys = {k for k, t in comps if wanted(t, k)} | set(learned.get("keys", []))
    if not keys:
        return [], "no matching competitions found"
    return sorted(keys), ""


def fetch_events(books: list[str], sharp: str, window: tuple[datetime, datetime] | None,
                 key: str, max_tokens: int, sports: str = "soccer", keep=None,
                 wanted=None, mmap: dict | None = None) -> list[dict]:
    """Soft books from region uk + Pinnacle from region global, merged into Odds API shape."""
    if sharp != "pinnacle":
        raise OddsRelayError("With OddsRelay the sharp book must be pinnacle.")
    soft = [TO_VENUE[b] for b in books if b in TO_VENUE]
    unknown = [b for b in books if b not in TO_VENUE]
    if unknown:
        print(f"  Not set up for OddsRelay, skipped: {', '.join(unknown)}", file=sys.stderr)
    if not soft:
        raise OddsRelayError("None of the books in BOOKS are set up for OddsRelay.")
    mmap = mmap or MARKETS
    base = {"sports": sports, "markets": ",".join(mmap), "oddsFormat": "decimal"}
    if window:
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        base["commenceTimeFrom"] = window[0].strftime(fmt)
        base["commenceTimeTo"] = window[1].strftime(fmt)
    budget = {"left": max_tokens}

    ukp = {**base, "region": "uk", "bookmakers": ",".join(soft)}
    keys, why = _pick_keys(key, wanted) if (wanted and sports == "soccer") else ([], "")
    uk = []
    if keys:
        print(f"  Asking only for your {len(keys)} competitions", file=sys.stderr)
        try:
            seen = set()
            for i in range(0, len(keys), 20):
                for e in _walk({**ukp, "sports": ",".join(keys[i:i + 20])}, key, budget):
                    if e["id"] not in seen:
                        seen.add(e["id"])
                        uk.append(e)
        except OddsRelayError as e:
            print(f"  That didn't work ({e}); scanning all football instead", file=sys.stderr)
            keys, uk = [], []
    if not keys:
        if why:
            print(f"  Scanning all football ({why})", file=sys.stderr)
        try:
            uk = _walk(ukp, key, budget)
        except OddsRelayError as e:
            # if OddsRelay doesn't know the league key, ask for the whole sport (keep() narrows it)
            if "unknown_sport" not in str(e) or "_" not in sports:
                raise
            sport = sports.split("_")[0]
            print(f"  OddsRelay has no key '{sports}', asking for all {sport} instead", file=sys.stderr)
            base["sports"] = ukp["sports"] = sport
            uk = _walk(ukp, key, budget)
    if keep is not None and sports == "soccer":
        import time
        learned = _load(LEARNED)
        ks = set(learned.get("keys", [])) | {e.get("competition_key") for e in uk if e.get("competition_key") and keep(e)}
        learned["keys"] = sorted(ks)
        if not keys and sports == "soccer":
            learned["full_at"] = time.time()
        _save(LEARNED, learned)
    print(f"  OddsRelay uk: {len(uk)} games with {', '.join(soft)}", file=sys.stderr)
    if not uk:
        return []
    pin: dict[str, dict] = {}
    # Only ask for Pinnacle on games the league filter keeps: that's most of the token cost.
    ids = [e["id"] for e in uk if keep is None or keep(e)]
    print(f"  Asking Pinnacle for {len(ids)} games in your leagues", file=sys.stderr)
    for i in range(0, len(ids), 50):
        for e in _walk({**base, "region": "global", "bookmakers": "pinnacle",
                        "eventIds": ",".join(ids[i:i + 50])}, key, budget):
            pin[e["id"]] = e
            for old in e.get("previous_ids") or []:
                pin.setdefault(old, e)
    print(f"  OddsRelay global: Pinnacle on {len({id(v) for v in pin.values()})} of them. "
          f"Tokens left: {TOKENS.get('X-Tokens-Remaining', '?')}", file=sys.stderr)

    out = []
    for e in uk:
        home, away = e.get("home_team"), e.get("away_team")
        if not home or not away:
            continue
        bms = [b for b in (_convert_book(b, home, away, mmap) for b in e.get("bookmakers", [])) if b]
        g = pin.get(e["id"])
        if g:
            gh, ga = g.get("home_team"), g.get("away_team")
            # The global listing can have the teams the other way round; side is read
            # against that reply's own teams, so map them back onto the uk names.
            swap = gh == away and ga == home
            pb = next((b for b in g.get("bookmakers", []) if b["key"] == "pinnacle"), None)
            if pb:
                conv = _convert_book(pb, away if swap else home, home if swap else away, mmap)
                if conv:
                    bms.append(conv)
        out.append({"id": e["id"], "sport_key": e.get("sport_key", ""), "sport_title": e.get("sport_title", ""),
                    "competition_key": e.get("competition_key") or "",
                    "commence_time": e.get("commence_time"), "home_team": home, "away_team": away,
                    "bookmakers": bms})
    CREDITS_NOTE["remaining"] = TOKENS.get("X-Tokens-Remaining")
    return out


CREDITS_NOTE: dict = {}


def show_tokens(books: list[str], window, key: str, sports: str = "soccer", mmap: dict | None = None) -> None:
    """Free check: token balance, plus the price of a scan's first (UK board) call right now."""
    try:
        u, _ = _get("/v2/usage", {}, key)
        flat = {}

        def walk(x, pre=""):
            if isinstance(x, dict):
                for k, v in x.items():
                    walk(v, f"{pre}{k}.")
            elif not isinstance(x, list):
                flat[pre[:-1]] = x
        walk(u)
        shown = {k: v for k, v in flat.items()
                 if re.search(r"plan|balance|remain|used|limit|allowance|total|reset|expir|trial|period", k, re.I)}
        if shown:
            print("Your OddsRelay account:")
            for k, v in shown.items():
                print(f"  {k}: {v}")
    except (OddsRelayError, urllib.error.HTTPError, ValueError) as e:
        print(f"  (Couldn't read /v2/usage: {e})", file=sys.stderr)
    soft = [TO_VENUE[b] for b in books if b in TO_VENUE]
    p = {"sports": sports, "markets": ",".join(mmap or MARKETS), "oddsFormat": "decimal",
         "region": "uk", "bookmakers": ",".join(soft), "quote": "true"}
    if window:
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        p["commenceTimeFrom"] = window[0].strftime(fmt)
        p["commenceTimeTo"] = window[1].strftime(fmt)
    q, _ = _get("/v2/odds/raw", p, key)
    print(f"Tokens left: {q.get('remaining', TOKENS.get('X-Tokens-Remaining', '?'))}")
    print(f"A scan now would cost about {q.get('cost', '?')} tokens for the bookies' prices, "
          f"plus the Pinnacle part (that depends on how many games are in your leagues).")
    print("Nothing was spent.")
