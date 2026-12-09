"""Run with:  python -m pytest -q   (or python test_ev_finder.py)"""
import json
from pathlib import Path

from devig import fair_probs
from ev_finder import find_bets

HERE = Path(__file__).parent


def test_all_methods_sum_to_one():
    for odds in ([1.5, 2.7], [2.1, 3.4, 3.6], [1.2, 6.0, 13.0]):
        for m in ("multiplicative", "additive", "power", "shin"):
            assert abs(sum(fair_probs(odds, m)) - 1) < 1e-9


def test_even_market_is_fifty_fifty():
    for m in ("multiplicative", "additive", "power", "shin", "worst"):
        assert all(abs(p - 0.5) < 1e-9 for p in fair_probs([1.91, 1.91], m))


def test_multiplicative_known_value():
    p = fair_probs([1.5, 2.7], "multiplicative")
    assert round(p[0], 4) == 0.6429


def test_worst_is_lowest():
    odds = [1.2, 6.0, 13.0]
    w = fair_probs(odds, "worst")
    for m in ("multiplicative", "additive", "power", "shin"):
        assert all(a <= b + 1e-12 for a, b in zip(w, fair_probs(odds, m)))


def _run(**kw):
    events = json.loads((HERE / "sample_odds.json").read_text())
    args = dict(sharp="pinnacle", soft_books=["bet365", "williamhill"], method="power",
                min_ev=0.0, kelly_fraction=0.25, bankroll=1000, max_kelly=2.0,
                min_odds=1.0, max_odds=100, max_sharp_age=None)
    args.update(kw)
    return find_bets(events, **args)


def test_sample_finds_expected_bets():
    bets = _run()
    keys = {(b.book, b.market, b.selection, b.point) for b in bets}
    assert ("bet365", "spreads", "Miami Heat", 7.5) in keys
    assert ("bet365", "totals", "Over", 2.5) in keys
    # Asian line 3.0 is skipped by default
    assert not any(b.point == 3.0 for b in bets)
    # event with no Pinnacle price is skipped
    assert not any("Denver" in b.event for b in bets)


def test_ev_and_kelly_math():
    b = next(b for b in _run() if b.selection == "Miami Heat")
    p = b.fair_prob
    assert abs(b.ev_pct - (p * b.odds - 1) * 100) < 0.05
    full = (p * b.odds - 1) / (b.odds - 1)
    assert abs(b.kelly_pct - full * 25) < 0.05


def test_kelly_cap():
    bets = _run(kelly_fraction=1.0, max_kelly=0.5)
    assert all(b.kelly_pct <= 0.5 for b in bets)


def test_alt_lines_when_asked():
    bets = _run(main_only=False, min_ev=-100, skip_quarter=False)
    assert any(b.point == 3.0 for b in bets)


def test_max_ev_hides_big_edges():
    assert not _run(max_ev=1.5) == _run()
    assert all(b.ev_pct <= 1.5 for b in _run(max_ev=1.5))


def test_stake_rounding():
    bets = _run(kelly_fraction=1.0, bankroll=10000, round_to=5)
    assert bets and all(b.stake % 5 == 0 for b in bets)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


# ---- bet log -------------------------------------------------------------- #
def test_betlog_heat(tmp_path):
    import betlog
    from datetime import datetime, timedelta, timezone
    log = tmp_path / "bets.csv"
    now = datetime.now(timezone.utc)
    # 12 value bets at bet365 that all beat the close by ~4%
    for i in range(12):
        t = (now - timedelta(days=i % 6)).isoformat(timespec="seconds")
        betlog.main(["--log", str(log), "add", "--book", "bet365", "--selection", f"S{i}",
                     "--odds", "2.08", "--stake", "25", "--fair", "2.02", "--at", t])
        betlog.main(["--log", str(log), "settle", str(i + 1), "--result", "win" if i % 2 else "loss",
                     "--closing", "2.00"])
    # williamhill: mixed, no CLV
    for i in range(4):
        betlog.main(["--log", str(log), "add", "--book", "williamhill", "--kind", "mug" if i % 2 else "ev",
                     "--selection", f"W{i}", "--odds", "3", "--stake", "5"])
    heats = betlog.all_heat(betlog.read_log(log))
    assert heats["bet365"].status in ("AMBER", "RED")
    assert abs(heats["bet365"].avg_clv - 4.0) < 0.01
    assert heats["williamhill"].status == "GREEN"

    bets = _run()
    from ev_finder import apply_heat
    tagged = apply_heat(bets, log, hide_red=False)
    assert {b.account for b in tagged if b.book == "williamhill"} == {"GREEN"}
    assert tagged[0].book == "williamhill"  # cool account listed first


# ---- doubles -------------------------------------------------------------- #
def test_doubles_math_and_rules():
    from ev_finder import find_doubles
    bets = _run()
    ds = find_doubles(bets, 0.25, 1000, 2.0, min_odds=1.0, max_odds=100, reuse_legs=True)
    assert ds
    for d in ds:
        assert d.leg1.book == d.leg2.book == d.book
        assert d.leg1.event != d.leg2.event
        expect = ((1 + d.leg1.ev_pct / 100) * (1 + d.leg2.ev_pct / 100) - 1) * 100
        assert abs(d.ev_pct - expect) < 0.1


def test_doubles_use_each_leg_once_and_skip_red():
    from ev_finder import find_doubles
    bets = _run()
    once = find_doubles(bets, 0.25, 1000, 2.0, min_odds=1.0, max_odds=100)
    legs = [id(x) for d in once for x in (d.leg1, d.leg2)]
    assert len(legs) == len(set(legs))
    for b in bets:
        b.account = "RED"
    assert find_doubles(bets, 0.25, 1000, 2.0, min_odds=1.0, max_odds=100) == []


# ---- extra football markets ---------------------------------------------- #
def _corner_event():
    def bk(key, mk):
        return {"key": key, "markets": [{"key": k, "outcomes": o} for k, o in mk.items()]}
    return {"id": "x1", "sport_key": "soccer_epl", "commence_time": "2030-12-02T20:00:00Z",
            "home_team": "Chelsea", "away_team": "Fulham", "bookmakers": [
        bk("pinnacle", {
            "alternate_totals_corners": [
                {"name": "Over", "price": 1.95, "point": 9.5}, {"name": "Under", "price": 1.89, "point": 9.5},
                {"name": "Over", "price": 2.60, "point": 10.5}, {"name": "Under", "price": 1.48, "point": 10.5}],
            "btts": [{"name": "Yes", "price": 1.80}, {"name": "No", "price": 2.08}]}),
        bk("paddypower", {
            "alternate_totals_corners": [
                {"name": "Over", "price": 2.05, "point": 9.5}, {"name": "Over", "price": 2.90, "point": 10.5}],
            "btts": [{"name": "Yes", "price": 1.90}]}),
    ]}


def test_corners_and_btts():
    from ev_finder import find_bets
    args = dict(sharp="pinnacle", soft_books=["paddypower"], method="power", min_ev=0.0,
                kelly_fraction=0.25, bankroll=1000, max_kelly=2.0, min_odds=1.0, max_odds=100,
                max_sharp_age=None)
    bets = find_bets([_corner_event()], **args)
    keys = {(b.market, b.selection, b.point) for b in bets}
    assert ("totals_corners", "Over", 9.5) in keys
    assert ("btts", "Yes", None) in keys
    # 10.5 is an alt line, skipped on main-lines mode, found with all lines
    assert ("totals_corners", "Over", 10.5) not in keys
    bets = find_bets([_corner_event()], main_only=False, long_odds=100, **args)
    assert any(b.point == 10.5 for b in bets)


def test_add_event_markets_merges(monkeypatch):
    import ev_finder
    ev = {"id": "x1", "sport_key": "soccer_epl", "bookmakers": [{"key": "pinnacle", "markets": [{"key": "h2h", "outcomes": []}]}]}
    resp = {"bookmakers": [{"key": "pinnacle", "markets": [{"key": "btts", "outcomes": []}]},
                           {"key": "paddypower", "markets": [{"key": "btts", "outcomes": []}]}]}
    monkeypatch.setattr(ev_finder, "_api_get", lambda path, params: resp)
    ev_finder.add_event_markets([ev], ["btts"], ["pinnacle", "paddypower"], "k")
    books = {b["key"]: [m["key"] for m in b["markets"]] for b in ev["bookmakers"]}
    assert books == {"pinnacle": ["h2h", "btts"], "paddypower": ["btts"]}


def test_paddy_alt_totals_vs_pinnacle_main_totals_and_double_chance():
    from ev_finder import find_bets
    ev = {"id": "x2", "sport_key": "soccer_epl", "commence_time": "2030-12-02T20:00:00Z",
          "home_team": "Chelsea", "away_team": "Fulham", "bookmakers": [
        {"key": "pinnacle", "markets": [
            {"key": "h2h", "outcomes": [{"name": "Chelsea", "price": 1.80}, {"name": "Draw", "price": 3.80},
                                        {"name": "Fulham", "price": 4.60}]},
            {"key": "totals", "outcomes": [{"name": "Over", "price": 1.93, "point": 2.5},
                                           {"name": "Under", "price": 1.97, "point": 2.5}]},
            {"key": "alternate_totals", "outcomes": [{"name": "Over", "price": 1.40, "point": 1.5},
                                                     {"name": "Under", "price": 2.95, "point": 1.5}]},
            {"key": "double_chance", "outcomes": [{"name": "Chelsea or Draw", "price": 1.25}]}]},
        {"key": "paddypower", "markets": [
            {"key": "alternate_totals", "outcomes": [{"name": "Over", "price": 2.05, "point": 2.5},
                                                     {"name": "Over", "price": 1.50, "point": 1.5}]},
            {"key": "double_chance", "outcomes": [{"name": "Chelsea or Draw", "price": 1.42},
                                                  {"name": "Draw or Fulham", "price": 1.80},
                                                  {"name": "Chelsea or Fulham", "price": 1.25}]}]},
    ]}
    args = dict(sharp="pinnacle", soft_books=["paddypower"], method="multiplicative", min_ev=-100,
                kelly_fraction=0.25, bankroll=1000, max_kelly=2.0, min_odds=1.0, max_odds=100,
                max_sharp_age=None)
    bets = {(b.market, b.selection, b.point): b for b in find_bets([ev], **args)}
    # PP alternate_totals 2.5 matched to Pinnacle's main totals line; 1.5 is within 1 goal, so kept
    assert ("totals", "Over", 2.5) in bets and ("totals", "Over", 1.5) in bets
    narrow = {(b.market, b.selection, b.point) for b in find_bets([ev], alt_range={}, **args)}
    assert ("totals", "Over", 1.5) not in narrow
    over = bets[("totals", "Over", 2.5)]
    assert abs(over.fair_prob - (1 / 1.93) / (1 / 1.93 + 1 / 1.97)) < 1e-4
    # double chance = sum of two devigged 1X2 probabilities
    q = [1 / 1.80, 1 / 3.80, 1 / 4.60]
    p = [x / sum(q) for x in q]
    assert abs(bets[("double_chance", "Chelsea or Draw", None)].fair_prob - (p[0] + p[1])) < 1e-4
    assert abs(bets[("double_chance", "Draw or Fulham", None)].fair_prob - (p[1] + p[2])) < 1e-4
    # with all lines, the 1.5 line is matched to Pinnacle's alternate 1.5
    bets = {(b.market, b.selection, b.point) for b in find_bets([ev], main_only=False, **args)}
    assert ("totals", "Over", 1.5) in bets


def test_min_stake_and_nearest_rounding():
    from ev_finder import _round_stake, MIN_STAKE
    assert MIN_STAKE == 5
    assert _round_stake(0.4, 5) == 5
    assert _round_stake(12.6, 5) == 15
    assert _round_stake(21.0, 5) == 20
    assert all(b.stake >= 5 for b in _run())


def test_bankroll_from_log(tmp_path):
    import betlog
    log = tmp_path / "bets.csv"
    betlog.main(["--log", str(log), "add", "--book", "paddypower", "--selection", "A", "--odds", "2.0", "--stake", "20"])
    betlog.main(["--log", str(log), "add", "--book", "paddypower", "--selection", "B", "--odds", "3.0", "--stake", "10"])
    betlog.main(["--log", str(log), "add", "--book", "paddypower", "--selection", "C", "--odds", "1.5", "--stake", "50"])
    betlog.main(["--log", str(log), "settle", "1", "--result", "win"])   # +20
    betlog.main(["--log", str(log), "settle", "2", "--result", "loss"])  # -10
    assert betlog.current_bankroll(2000, betlog.read_log(log)) == 2010  # bet 3 still open


def test_long_odds_need_more_edge_and_gap():
    from ev_finder import find_bets
    def ev(pp_price):
        return {"id": "g", "sport_key": "x", "commence_time": "2030-01-01T00:00:00Z", "home_team": "A",
                "away_team": "B", "bookmakers": [
            {"key": "pinnacle", "last_update": "2029-12-31T10:00:00Z",
             "markets": [{"key": "h2h", "outcomes": [{"name": "A", "price": 1.5}, {"name": "B", "price": 2.8}]}]},
            {"key": "paddypower", "last_update": "2029-12-31T10:12:00Z",
             "markets": [{"key": "h2h", "outcomes": [{"name": "B", "price": pp_price}]}]}]}
    args = dict(sharp="pinnacle", soft_books=["paddypower"], method="multiplicative", min_ev=2.0,
                kelly_fraction=0.3, bankroll=1000, max_kelly=3.0, min_odds=1.0, max_odds=4.0,
                max_sharp_age=None)
    # fair B ~ 2.867; 2.95 is about +2.9%: enough under 2.50, not enough above it
    assert find_bets([ev(2.95)], **args) == []
    b = find_bets([ev(3.10)], **args)  # ~ +8%
    assert b and b[0].gap_min == 12.0


def test_one_value_bet_per_book_per_day(tmp_path, monkeypatch):
    monkeypatch.setenv("DAILY_EV_LIMITS", "skybet:1")  # limit-1 book (Sky Bet's real limit is 2 since 8 Dec)
    import betlog
    from ev_finder import drop_logged
    log = tmp_path / "bets.csv"
    betlog.main(["--log", str(log), "add", "--book", "skybet", "--event", "A v B", "--market", "h2h",
                 "--selection", "A", "--odds", "2", "--stake", "10"])
    betlog.main(["--log", str(log), "add", "--book", "paddypower", "--kind", "mug", "--selection", "acca",
                 "--odds", "9", "--stake", "2"])
    rows = betlog.read_log(log)
    assert betlog.ev_today(rows, "skybet") == 1 and betlog.ev_today(rows, "paddypower") == 0
    bets = _run(soft_books=["bet365"])
    for b in bets:
        b.book = "skybet"
    assert drop_logged(bets, log) == []  # default: hidden (Marco, 5 Dec 17:53)
    shown = drop_logged(bets, log, show_done=True)  # SHOW_DONE_BOOKS=1: shown, marked
    assert shown == bets and all(b.done_book for b in shown)
    for b in bets:
        b.book = "paddypower"
        b.done_book = False
    assert drop_logged(bets, log) == bets


# ---- OddsRelay ------------------------------------------------------------ #
def test_oddsrelay_merge_and_normalise(monkeypatch):
    import oddsrelay
    from ev_finder import find_bets
    uk_event = {"id": "or_evt_1", "sport_key": "soccer_premier_league", "sport_title": "Premier League",
                "commence_time": "2030-12-02T20:00:00Z", "home_team": "Arsenal", "away_team": "Chelsea",
                "bookmakers": [{"key": "paddy_power", "title": "Paddy Power", "region": "uk", "last_update": "x",
                    "markets": [
                        {"key": "h2h", "last_update": "x", "outcomes": [
                            {"name": "Arsenal", "price": 2.20, "side": "home"},
                            {"name": "The Draw", "price": 3.3, "side": "draw"},
                            {"name": "Chelsea", "price": 3.4, "side": "away"}]},
                        {"key": "over_under", "last_update": "x", "outcomes": [
                            {"name": "Over 2.5 Goals", "price": 2.05, "side": "over", "point": 2.5}]},
                        {"key": "double_chance", "last_update": "x", "outcomes": [
                            {"name": "1X", "price": 1.40}, {"name": "Draw or Chelsea", "price": 1.70}]},
                        {"key": "btts", "last_update": "x", "outcomes": [{"name": "YES", "price": 1.75}]}]},
                    {"key": "coral", "title": "Coral", "region": "uk", "markets": []}]}
    # Pinnacle's listing has the teams the other way round
    gl_event = {"id": "or_evt_1", "home_team": "Chelsea", "away_team": "Arsenal", "bookmakers": [
        {"key": "pinnacle", "title": "Pinnacle", "region": "global", "markets": [
            {"key": "h2h", "outcomes": [{"name": "Chelsea", "price": 3.3, "side": "home"},
                                        {"name": "Draw", "price": 3.5, "side": "draw"},
                                        {"name": "Arsenal", "price": 2.15, "side": "away"}]},
            {"key": "over_under", "outcomes": [{"name": "Over 2.5", "price": 1.95, "side": "over", "point": 2.5},
                                               {"name": "Under 2.5", "price": 1.95, "side": "under", "point": 2.5}]},
            {"key": "btts", "outcomes": [{"name": "Yes", "price": 1.80}, {"name": "No", "price": 2.05}]}]}]}
    calls = []

    def fake_get(path, params, key):
        calls.append(params)
        if params.get("quote") == "true":
            return {"cost": 10, "remaining": 1000, "rate_card": "x"}, {}
        ev = uk_event if params["region"] == "uk" else gl_event
        return {"meta": {"next_cursor": None}, "data": [ev]}, {}
    monkeypatch.setattr(oddsrelay, "_get", fake_get)
    events = oddsrelay.fetch_events(["paddypower", "skybet"], "pinnacle", None, "k", 100)
    assert all("Bearer" not in str(c) for c in calls)
    assert {c["region"] for c in calls} == {"uk", "global"}
    assert calls[-1]["eventIds"] == "or_evt_1" and calls[-1]["bookmakers"] == "pinnacle"
    books = {b["key"]: b for b in events[0]["bookmakers"]}
    assert set(books) == {"paddypower", "pinnacle"}
    pin_h2h = {o["name"]: o["price"] for o in books["pinnacle"]["markets"][0]["outcomes"]}
    assert pin_h2h == {"Arsenal": 2.15, "Draw": 3.5, "Chelsea": 3.3}  # swap undone
    pp = {m["key"]: [o["name"] for o in m["outcomes"]] for m in books["paddypower"]["markets"]}
    assert pp["double_chance"] == ["Arsenal or Draw", "Draw or Chelsea"]
    assert pp["btts"] == ["Yes"] and pp["totals"] == ["Over"]
    bets = find_bets(events, "pinnacle", ["paddypower"], "multiplicative", -100, 0.3, 1000, 3, 1.0, 10, None)
    keys = {(b.market, b.selection) for b in bets}
    assert {("h2h", "Arsenal"), ("totals", "Over"), ("btts", "Yes"), ("double_chance", "Arsenal or Draw")} <= keys


def test_oddsrelay_budget_stops(monkeypatch):
    import oddsrelay
    import pytest
    monkeypatch.setattr(oddsrelay, "_get", lambda p, params, k: ({"cost": 900, "remaining": 5000, "rate_card": "x"}, {}))
    with pytest.raises(SystemExit):
        oddsrelay.fetch_events(["paddypower"], "pinnacle", None, "k", 500)


def test_league_filter():
    import leagues as lg
    top5, top10 = lg.allowed_names("top5"), lg.allowed_names("top10")
    ok = lambda t, h="Arsenal", a="Chelsea", n=top5: lg.keep({"sport_title": t, "home_team": h, "away_team": a}, n)
    assert ok("Premier League") and ok("UEFA Champions League", "Celtic", "Bayern Munich")
    assert ok("Bundesliga", "Holstein Kiel", "FC Koln") and ok("Ligue 1", "Paris Saint-Germain", "Lens")
    # same plain names, other countries
    assert not ok("Premier League", "Hapoel Ironi Kiryat Shmona FC", "Maccabi Tel Aviv FC")
    assert not ok("Ligue 1", "JS Saoura", "JS Kabylie") and not ok("Bundesliga", "Rapid Wien", "Sturm Graz")
    assert not ok("Russian Premier League") and not ok("CAF Champions League")
    assert not ok("Premier League Women") and not ok("Premier League", "Cardiff U21", "Chelsea")
    assert ok("Serie A", "Inter", "Genoa") and not ok("Serie A", "Flamengo", "Palmeiras")
    assert ok("Championship", "Coventry City", "Ipswich Town") and ok("Eredivisie", "Ajax", "PSV")
    assert not ok("Championship", "Partick Thistle", "Ayr United") and ok("Coppa Italia", "Inter", "Genoa")
    assert ok("DFB Pokal", "VfB Stuttgart", "Dynamo Dresden") and ok("Germany Cup", "VfB Stuttgart", "Bayern Munich")
    assert not ok("DBU Pokalen", "FC Copenhagen", "Brondby") and not ok("Germany Regionalliga", "Hamburg II", "Lubeck") and ok("Copa del Rey", "CD Ourense", "Real Betis")
    assert not ok("FA Cup", "Wrexham", "Burton Albion") and ok("FA Cup", "Wigan Athletic", "Arsenal")
    assert not ok("Scottish League Cup", "Celtic", "Rangers") and not ok("Copa del Rey", "UE Sant Andreu", "Eibar")
    assert ok("Copa del Rey", "Club Portugalete", "Atlético Madrid")
    assert ok("Soccer", "Bristol City", "Hull City") and not ok("League One", "Burton Albion", "Wigan Athletic")
    assert not lg.keep({"sport_title": "Championship", "competition_key": "soccer_england_championship",
                        "home_team": "Dunfermline Athletic", "away_team": "Arbroath"}, top5)
    assert not ok("eFootball - eAdriaticLeague", "FC Inter Milano (Gael)", "AS Roma (Logan)")
    assert not ok("Serie A", "Inter (Gael)", "Roma (Logan)") and not ok("Esoccer Battle - 8 mins play", "Inter", "Roma")
    assert not ok("eFootball - eAdriaticLeague", "Auxerre (Kaizen)", "Brest (Iron)")
    assert not ok("Italy Coppa Italia Serie D", "Sassari Calcio Latte Dolce", "ASD Real Normanna")
    assert not ok("Coppa Italia Serie C", "Inter", "Genoa") and ok("Italy - Coppa Italia", "Inter", "Genoa")
    assert not ok("Club Friendlies") and not ok("Coupe de France", "Lyon", "Nice")
    assert ok("Championship", "Coventry City", "Ipswich Town", top10) and ok("Premiership", "Celtic", "Rangers", top10)
    assert lg.allowed_names("all") is None
    assert lg.keep({"sport_title": "Eredivisie"}, lg.allowed_names("top5,eredivisie"))


def test_oddsrelay_corner_line_from_name():
    import oddsrelay
    book = {"key": "william_hill", "markets": [{"key": "corners_over_under", "outcomes": [
        {"name": "Over 9.5 Corners", "price": 1.9, "side": "over"},
        {"name": "Under 9.5 Corners", "price": 1.9, "side": "under"},
        {"name": "Over 10.5", "price": 2.4, "side": "over", "point": 10.5},
        {"name": "Over Corners", "price": 2.0, "side": "over"}]}]}
    conv = oddsrelay._convert_book(book, "A", "B")
    outs = [(o["name"], o["point"]) for o in conv["markets"][0]["outcomes"]]
    assert outs == [("Over", 9.5), ("Under", 9.5), ("Over", 10.5)]  # no line -> dropped


def test_best_book_once():
    from ev_finder import best_per_bet
    bets = _run(soft_books=["bet365", "paddypower"])
    one = best_per_bet(bets)
    keys = [(b.event, b.market, b.selection, b.point) for b in one]
    assert len(keys) == len(set(keys)) and any(b.also for b in one)


def test_nba_filter_and_spreads():
    import leagues as lg
    import oddsrelay
    assert lg.is_nba({"sport_title": "NBA"}) and not lg.is_nba({"sport_title": "WNBA"})
    assert not lg.is_nba({"sport_title": "NBA G League"}) and not lg.is_nba({"sport_title": "EuroLeague"})
    book = {"key": "sky_bet", "markets": [
        {"key": "handicap", "outcomes": [{"name": "Boston Celtics -6.5", "price": 1.9},
                                         {"name": "Miami Heat +6.5", "price": 1.9}]},
        {"key": "player_points", "outcomes": [{"name": "x", "price": 2.0}]}]}
    conv = oddsrelay._convert_book(book, "Boston Celtics", "Miami Heat", oddsrelay.NBA_MARKETS)
    assert [m["key"] for m in conv["markets"]] == ["spreads"]
    assert {(o["name"], o["point"]) for o in conv["markets"][0]["outcomes"]} == {("Boston Celtics", -6.5), ("Miami Heat", 6.5)}


def test_bankroll_command(tmp_path, capsys):
    import betlog
    log = tmp_path / "b.csv"
    betlog.main(["--log", str(log), "add", "--book", "skybet", "--selection", "A", "--odds", "2", "--stake", "10"])
    betlog.main(["--log", str(log), "add", "--book", "skybet", "--kind", "mug", "--selection", "B", "--odds", "3", "--stake", "2"])
    betlog.main(["--log", str(log), "add", "--book", "betuk", "--selection", "C", "--odds", "2", "--stake", "5"])
    betlog.main(["--log", str(log), "settle", "1", "--result", "win"])
    betlog.main(["--log", str(log), "settle", "2", "--result", "loss"])
    capsys.readouterr()
    betlog.main(["--log", str(log), "bankroll"])
    out = capsys.readouterr().out
    assert "value     £    +10.00" in out and "cover     £     -2.00" in out
    assert "Open bets              £      5.00  (1 bets)" in out
    assert "Today's P/L (settled)  £     +8.00" in out


def test_nba_alt_lines_within_range():
    from datetime import datetime, timedelta, timezone
    import ev_finder as ef
    start = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat().replace("+00:00", "Z")

    def sp(pts):  # spreads market: home -p / away +p
        return {"key": "spreads", "outcomes": [o for p, hp, ap in pts for o in (
            {"name": "Boston Celtics", "point": -p, "price": hp}, {"name": "Miami Heat", "point": p, "price": ap})]}
    pin = sp([(5.5, 1.95, 1.95), (8.0, 2.40, 1.62), (11.5, 3.10, 1.40)])
    soft = sp([(8.0, 2.60, 1.50), (11.5, 3.50, 1.30)])
    ev = {"home_team": "Boston Celtics", "away_team": "Miami Heat", "commence_time": start,
          "bookmakers": [{"key": "pinnacle", "markets": [pin]}, {"key": "skybet", "markets": [soft]}]}
    kw = dict(alt_range=ef.NBA_ALT_RANGE, skip_quarter=False)
    bets = ef.find_bets([ev], "pinnacle", ["skybet"], "multiplicative", 1.0, 0.3, 1000, 0.03, 1.3, 4.0, None, **kw)
    pts = {b.point for b in bets}
    assert -8.0 in pts          # whole-number alt line 2.5 from main: kept
    assert -11.5 not in pts     # 6 points from main: outside the 3-point range


def test_odds_api_is_default_football_path(monkeypatch, tmp_path, capsys):
    """5 Dec 2026: The Odds API is the default. Football asks only for wanted competitions,
    per-game extras only for kept games, no Eredivisie corners, Betano as betano_uk,
    books not on the API dropped, Unibet scanned."""
    import ev_finder as ef
    from datetime import datetime, timedelta, timezone
    monkeypatch.setattr(ef, "DEFAULT_PROVIDER", "theoddsapi")
    monkeypatch.setattr(ef, "load_api_key", lambda: "k")
    sports = [{"key": k, "group": "Soccer", "title": t, "has_outrights": False} for k, t in [
        ("soccer_epl", "EPL"), ("soccer_ecuador_serie_a", "Serie A - Ecuador"),
        ("soccer_england_league1", "League 1"), ("soccer_netherlands_eredivisie", "Dutch Eredivisie")]]
    monkeypatch.setattr(ef, "odds_api_sports", lambda key: sports)
    ko = (datetime.now(timezone.utc) + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    asked, extras = [], []

    def ev(i, sport, title, h, a):
        return {"id": i, "sport_key": sport, "sport_title": title, "commence_time": ko, "home_team": h,
                "away_team": a, "bookmakers": [{"key": "pinnacle", "markets": [{"key": "h2h", "outcomes": [
                    {"name": h, "price": 2.0}, {"name": a, "price": 4.0}, {"name": "Draw", "price": 3.6}]}]},
                    {"key": "betano_uk", "markets": [{"key": "h2h", "outcomes": [
                        {"name": h, "price": 2.2}, {"name": a, "price": 3.5}, {"name": "Draw", "price": 3.4}]}]}]}

    def fake_fetch(sport, markets, books, key, window):
        asked.append((sport, tuple(markets), tuple(books)))
        return {"soccer_epl": [ev("e1", sport, "EPL", "Arsenal", "Chelsea")],
                "soccer_netherlands_eredivisie": [ev("e2", sport, "Dutch Eredivisie", "Ajax", "PSV Eindhoven")]
                }.get(sport, [])
    monkeypatch.setattr(ef, "fetch_odds", fake_fetch)
    monkeypatch.setattr(ef, "add_event_markets", lambda evs, m, b, k: extras.append(([e["id"] for e in evs], m)))
    ef.main(["--log", str(tmp_path / "bets.csv"), "--bankroll", "1000"])
    got = {s for s, _, _ in asked}
    assert got == {"soccer_epl", "soccer_netherlands_eredivisie"}
    books = asked[0][2]
    assert "unibet_uk" in books and "betano_uk" in books and "betano" not in books
    assert not {"bet365", "ballybet", "betuk", "tote"} & set(books)
    assert asked[0][1] == ("h2h",)
    by_id = {tuple(ids): m for ids, m in extras}
    assert not any("corners" in m for m in by_id[("e2",)])
    assert "alternate_totals_corners" in by_id[("e1",)]
    out = capsys.readouterr()
    assert "Betano" in out.out + out.err  # betano_uk renamed back, so the value bet shows as Betano


def test_timed_scan_helpers(tmp_path, monkeypatch):
    import cloud
    from datetime import date
    text = ("2 +EV bets. Bankroll £1,000.00. 900 left.\n\n"
            "+3.1%  Sky Bet  £10 @ 2.10\nArsenal (Match result)\nArsenal v Chelsea, 15:00. Fair 2.04, Pinn 2.00\n\n"
            "+2.2%  Unibet  £5 @ 1.95\nOver 2.5 (Total)\nAjax v PSV, 17:30. Fair 1.91, Pinn 1.88\n\n"
            "Check Pinnacle hasn't moved before you bet.")
    ids = cloud.bet_ids(text)
    assert ids == {"Sky Bet | Arsenal (Match result) | Arsenal v Chelsea",
                   "Unibet | Over 2.5 (Total) | Ajax v PSV"}
    monkeypatch.setattr(cloud, "SEEN", tmp_path / "seen.txt")
    cloud.write_seen(ids)
    assert cloud.read_seen() == ids
    monkeypatch.setenv("AUTO_PAUSE", "2026-12-15..2027-01-15")
    assert cloud.paused(date(2026, 12, 20)) and cloud.paused(date(2027, 1, 15))
    assert not cloud.paused(date(2026, 12, 14)) and not cloud.paused(date(2027, 1, 16))


def test_open_books_only_skips_done_books(monkeypatch, tmp_path):
    monkeypatch.setenv("DAILY_EV_LIMITS", "skybet:1")
    import ev_finder as ef
    from datetime import datetime, timezone
    log = tmp_path / "bets.csv"
    from betlog import FIELDS
    now = datetime.now(timezone.utc).isoformat()
    row = {k: "" for k in FIELDS}
    row.update(placed_at=now, book="skybet", kind="ev", stake="10", odds="2.0")
    import csv
    with open(log, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerow(row)
    monkeypatch.setattr(ef, "DEFAULT_PROVIDER", "theoddsapi")
    monkeypatch.setattr(ef, "load_api_key", lambda: "k")
    monkeypatch.setattr(ef, "odds_api_sports", lambda key: [])
    asked = []
    monkeypatch.setattr(ef, "fetch_odds", lambda s, m, books, k, w: asked.append(books) or [])
    ef.main(["--log", str(log), "--bankroll", "1000", "--open-books-only", "--books", "skybet,paddypower"])
    assert asked and all("skybet" not in b and "paddypower" in b for b in asked)
    asked.clear()
    phone = tmp_path / "p.txt"
    ef.main(["--log", str(log), "--bankroll", "1000", "--open-books-only", "--books", "skybet",
             "--phone", str(phone)])
    assert not asked and phone.read_text().startswith("0 +EV")


def test_draw_no_bet_from_1x2_and_from_pinnacle():
    from datetime import datetime, timedelta, timezone
    ko = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    pin_h2h = {"key": "h2h", "outcomes": [{"name": "Arsenal", "price": 2.0}, {"name": "Chelsea", "price": 4.0},
                                          {"name": "Draw", "price": 3.8}]}
    soft = {"key": "skybet", "markets": [{"key": "draw_no_bet", "outcomes": [
        {"name": "Arsenal", "price": 1.62}, {"name": "Chelsea", "price": 2.6}]}]}
    ev = {"id": "x", "sport_key": "soccer_epl", "home_team": "Arsenal", "away_team": "Chelsea", "commence_time": ko,
          "bookmakers": [{"key": "pinnacle", "markets": [pin_h2h]}, soft]}
    bets = find_bets([ev], "pinnacle", ["skybet"], "multiplicative", 2.0, 0.3, 1000, 3, 1.3, 4.0, None)
    dnb = [b for b in bets if b.market == "draw_no_bet"]
    # fair Arsenal DNB = p(A)/(p(A)+p(C)); 1X2 multiplicative: 0.5,0.25,0.263 normalised -> 2/3
    assert dnb and dnb[0].selection == "Arsenal" and abs(dnb[0].fair_odds - 1.5) < 0.01
    # Pinnacle's own DNB price wins when present
    ev["bookmakers"][0]["markets"].append({"key": "draw_no_bet", "outcomes": [
        {"name": "Arsenal", "price": 1.52}, {"name": "Chelsea", "price": 2.75}]})
    bets = find_bets([ev], "pinnacle", ["skybet"], "multiplicative", 2.0, 0.3, 1000, 3, 1.3, 4.0, None)
    dnb = [b for b in bets if b.market == "draw_no_bet"]
    assert dnb and all(b.sharp_odds > 0 for b in dnb)


# ---- CLV (closing line value) ------------------------------------------------ #
def _pin_event():
    return {"id": "e1", "sport_key": "soccer_france_ligue_one", "commence_time": "2030-12-05T20:00:00Z",
            "home_team": "AS Monaco", "away_team": "Angers",
            "bookmakers": [{"key": "pinnacle", "title": "Pinnacle", "last_update": "2030-12-05T19:50:00Z",
                            "markets": [
                                {"key": "btts", "outcomes": [{"name": "Yes", "price": 1.95}, {"name": "No", "price": 1.90}]},
                                {"key": "h2h", "outcomes": [{"name": "AS Monaco", "price": 1.50},
                                                            {"name": "Angers", "price": 7.0},
                                                            {"name": "Draw", "price": 4.4}]},
                                {"key": "alternate_totals", "outcomes": [{"name": "Over", "point": 3.5, "price": 2.4},
                                                                         {"name": "Under", "point": 3.5, "price": 1.6}]}]}]}


def test_clv_fair_closing():
    import clv
    assert clv.split_selection("Under 3.5") == ("Under", 3.5)
    assert clv.split_selection("Lakers -4.5") == ("Lakers", -4.5)
    assert clv.split_selection("No") == ("No", None)
    ev = _pin_event()
    no = clv.fair_closing(ev, "btts", "No")
    assert no and 1.90 < no < 2.0  # margin removed: a bit longer than Pinnacle's 1.90
    u = clv.fair_closing(ev, "totals", "Under 3.5")
    assert u and 1.6 < u < 1.7
    dnb = clv.fair_closing(ev, "draw_no_bet", "AS Monaco")  # from the 1X2, draw removed
    assert dnb and 1.1 < dnb < 1.25
    assert clv.fair_closing(ev, "btts", "Maybe") is None


def test_clv_capture_and_merge(tmp_path, monkeypatch):
    import betlog
    import clv
    import ev_finder as ef
    log = tmp_path / "bets.csv"
    betlog.main(["--log", str(log), "add", "--book", "livescorebet", "--event", "AS Monaco v Angers",
                 "--market", "btts", "--selection", "No", "--odds", "2.05", "--stake", "10"])
    ev = _pin_event()
    calls = []
    def fake_get(path, params):
        calls.append(path)
        if path.endswith("/events"):
            return [{k: ev[k] for k in ("id", "sport_key", "commence_time", "home_team", "away_team")}] \
                if "ligue_one" in path else []
        return ev
    monkeypatch.setattr(ef, "_api_get", fake_get)
    monkeypatch.setattr(clv, "_sport_keys", lambda key: ["soccer_france_ligue_one", "basketball_nba"])
    lines = clv.capture(log, 12, key="k")
    assert any("CLV" in ln and "#1" in ln for ln in lines)
    row = betlog.read_log(log)[0]
    assert row["closing_odds"] and betlog.clv_pct(row) > 0
    assert "avg over 1 value bets" in betlog.clv_summary(betlog.read_log(log))
    # merge back into a newer bets.csv that has an extra bet
    other = tmp_path / "other.csv"
    import shutil
    shutil.copy(log, other)
    rows = betlog.read_log(other)
    rows[0]["closing_odds"] = ""
    betlog.write_log(other, rows)
    betlog.main(["--log", str(other), "add", "--book", "skybet", "--kind", "mug", "--selection", "acca",
                 "--odds", "5", "--stake", "2"])
    assert clv.merge_closing(log, other) == 1
    after = betlog.read_log(other)
    assert len(after) == 2 and after[0]["closing_odds"] == row["closing_odds"]


def test_night_stop(monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import cloud
    uk = ZoneInfo("Europe/London")
    monkeypatch.setenv("AUTO_STOP", "03:00-09:00")
    assert cloud.night_stop(datetime(2026, 12, 6, 3, 0, tzinfo=uk))
    assert cloud.night_stop(datetime(2026, 12, 6, 8, 59, tzinfo=uk))
    assert not cloud.night_stop(datetime(2026, 12, 6, 2, 55, tzinfo=uk))
    assert not cloud.night_stop(datetime(2026, 12, 6, 9, 0, tzinfo=uk))
    monkeypatch.setenv("AUTO_STOP", "")
    assert not cloud.night_stop(datetime(2026, 12, 6, 4, 0, tzinfo=uk))


def test_clv_saves_book_close_for_backtesting(tmp_path, monkeypatch):
    import betlog
    import clv
    import ev_finder as ef
    log = tmp_path / "bets.csv"
    betlog.main(["--log", str(log), "add", "--book", "livescorebet", "--event", "AS Monaco v Angers",
                 "--market", "btts", "--selection", "No", "--odds", "2.05", "--stake", "10"])
    betlog.main(["--log", str(log), "add", "--book", "bet365", "--kind", "mug", "--event", "AS Monaco v Angers",
                 "--market", "totals", "--selection", "Under 3.5", "--odds", "1.7", "--stake", "2"])
    ev = _pin_event()
    ev["bookmakers"].append({"key": "livescorebet", "title": "LiveScore", "last_update": "2030-12-05T19:50:00Z",
                             "markets": [{"key": "btts", "outcomes": [{"name": "Yes", "price": 1.85},
                                                                      {"name": "No", "price": 1.95}]}]})
    asked = []
    def fake_get(path, params):
        if path.endswith("/events"):
            return [{k: ev[k] for k in ("id", "sport_key", "commence_time", "home_team", "away_team")}] \
                if "ligue_one" in path else []
        asked.append(params["bookmakers"])
        return ev
    monkeypatch.setattr(ef, "_api_get", fake_get)
    monkeypatch.setattr(clv, "_sport_keys", lambda key: ["soccer_france_ligue_one"])
    lines = clv.capture(log, 12, key="k")
    assert asked == ["pinnacle,livescorebet"]  # bet365 isn't on the feed
    saved = {r["bet_id"]: r for r in clv.read_lines(tmp_path / "closing_lines.csv")}
    assert saved["1"]["book_close"] == "1.950" and saved["1"]["pinnacle_close"] == "1.900"
    assert float(saved["1"]["book_move_pct"]) > 0
    assert saved["2"]["book_close"] == "not on feed" and saved["2"]["kind"] == "mug"
    rows = betlog.read_log(log)
    assert rows[0]["closing_odds"] and not rows[1]["closing_odds"]  # CLV column only for value bets
    assert any("cover bet365" in ln for ln in lines)


def test_football_hours(monkeypatch):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import cloud
    uk = ZoneInfo("Europe/London")
    monkeypatch.setenv("AUTO_FOOTBALL_HOURS", "09:00-20:00")
    assert cloud.football_hours(datetime(2026, 12, 6, 20, 0, tzinfo=uk))
    assert not cloud.football_hours(datetime(2026, 12, 6, 20, 5, tzinfo=uk))
    assert not cloud.football_hours(datetime(2026, 12, 7, 0, 30, tzinfo=uk))
    assert cloud.football_hours(datetime(2026, 12, 6, 12, 0, tzinfo=uk))


def test_start_times(monkeypatch, tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import cloud
    uk = ZoneInfo("Europe/London")
    p = tmp_path / "start_times.csv"
    p.write_text("date,football,nba\n2026-12-07,11:30,18:00\n")
    monkeypatch.setattr(cloud, "START_TIMES", str(p))
    monkeypatch.setattr(cloud.start_time, "__defaults__", (None, str(p)))
    monkeypatch.setenv("AUTO_FOOTBALL_HOURS", "09:00-20:00")
    assert not cloud.football_hours(datetime(2026, 12, 7, 11, 20, tzinfo=uk))
    assert cloud.football_hours(datetime(2026, 12, 7, 11, 30, tzinfo=uk))
    assert not cloud.football_hours(datetime(2026, 12, 7, 20, 10, tzinfo=uk))
    assert cloud.football_hours(datetime(2026, 12, 8, 9, 10, tzinfo=uk))  # no row: 9am default
    assert not cloud.nba_hours(datetime(2026, 12, 7, 17, 50, tzinfo=uk))
    assert cloud.nba_hours(datetime(2026, 12, 7, 18, 0, tzinfo=uk))
    assert cloud.nba_hours(datetime(2026, 12, 8, 1, 30, tzinfo=uk))  # still 7 Dec's night
    assert cloud.nba_hours(datetime(2026, 12, 8, 12, 0, tzinfo=uk))  # no row: any time


def test_nfl_sport(monkeypatch, tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import cloud
    import ev_finder as ef
    assert ef.US_SPORTS["nfl"]["key"] == "americanfootball_nfl"
    uk = ZoneInfo("Europe/London")
    p = tmp_path / "start_times.csv"
    p.write_text("date,football,nba,nfl\n2026-12-13,12:00,20:00,15:00\n")
    monkeypatch.setattr(cloud.start_time, "__defaults__", (None, str(p)))
    assert not cloud.nfl_hours(datetime(2026, 12, 13, 14, 50, tzinfo=uk))
    assert cloud.nfl_hours(datetime(2026, 12, 13, 15, 0, tzinfo=uk))
    assert cloud.nfl_hours(datetime(2026, 12, 14, 1, 30, tzinfo=uk))
    assert cloud.nfl_hours(datetime(2026, 12, 15, 1, 30, tzinfo=uk))  # no row: any time


def test_new_leagues_7_dec():
    import leagues as lg
    n = lg.allowed_names("top5")
    k = lambda t, c, h, a: lg.keep({"sport_title": t, "competition_key": c, "home_team": h, "away_team": a}, n)
    assert k("Premiership - Scotland", "soccer_spl", "Celtic", "Rangers")
    assert not k("Championship - Scotland", "soccer_scotland_championship", "Partick Thistle", "Ayr United")
    assert k("UEFA Europa Conference League", "soccer_uefa_europa_conference_league", "Chelsea", "Legia")
    assert k("Primeira Liga - Portugal", "soccer_portugal_primeira_liga", "Benfica", "Braga")
    assert not k("Primeira Liga - Portugal", "soccer_portugal_primeira_liga", "Estoril", "Arouca")
    assert not k("Taca de Portugal", "soccer_portugal_cup", "Benfica", "Fafe")


def test_day_end_times(monkeypatch, tmp_path):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import cloud
    uk = ZoneInfo("Europe/London")
    p = tmp_path / "start_times.csv"
    p.write_text("date,football,nba,nfl\n2026-12-08,11:45,18:00-20:30,off\n")
    monkeypatch.setattr(cloud.start_time, "__defaults__", (None, str(p)))
    monkeypatch.setenv("AUTO_FOOTBALL_HOURS", "09:00-20:00")
    assert not cloud.football_hours(datetime(2026, 12, 8, 11, 40, tzinfo=uk))
    assert cloud.football_hours(datetime(2026, 12, 8, 19, 55, tzinfo=uk))
    assert not cloud.nba_hours(datetime(2026, 12, 8, 17, 55, tzinfo=uk))
    assert cloud.nba_hours(datetime(2026, 12, 8, 20, 30, tzinfo=uk))
    assert not cloud.nba_hours(datetime(2026, 12, 8, 20, 35, tzinfo=uk))
    assert not cloud.nba_hours(datetime(2026, 12, 9, 0, 30, tzinfo=uk))
    assert not cloud.nfl_hours(datetime(2026, 12, 8, 21, 0, tzinfo=uk))


def test_daily_limits_8_dec(monkeypatch):
    import betlog
    monkeypatch.delenv("DAILY_EV_LIMITS", raising=False)
    from datetime import datetime, timezone
    now = datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)
    row = lambda bk: {"book": bk, "kind": "ev", "placed_at": "2026-12-08T12:00:00+00:00"}
    for bk in ("paddypower", "skybet", "williamhill", "betfair_sb_uk", "unibet_uk", "boylesports"):
        assert betlog.daily_limit(bk) == 2
        assert not betlog.book_done([row(bk)], bk, now)
        assert betlog.book_done([row(bk), row(bk)], bk, now)
    for bk in ("virginbet", "betvictor", "livescorebet", "betano_uk", "grosvenor", "betfred_uk"):
        assert betlog.daily_limit(bk) == 1
        assert betlog.book_done([row(bk)], bk, now)
    monkeypatch.setenv("DAILY_EV_LIMITS", "paddypower:1")
    assert betlog.daily_limit("paddypower") == 1


def test_late_night_nba(monkeypatch, tmp_path):
    """Marco 9 Dec 2026: NBA 18:00-03:30 runs past the 3am night stop; next day unaffected."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    import cloud
    uk = ZoneInfo("Europe/London")
    p = tmp_path / "start_times.csv"
    p.write_text("date,football,nba,nfl\n2026-12-10,12:00,18:00-03:30,\n")
    monkeypatch.setattr(cloud.start_time, "__defaults__", (None, str(p)))
    assert cloud.late_night(["football", "nba"], datetime(2026, 12, 11, 3, 15, tzinfo=uk))
    assert cloud.nba_hours(datetime(2026, 12, 11, 3, 30, tzinfo=uk))
    assert not cloud.late_night(["nba"], datetime(2026, 12, 11, 3, 35, tzinfo=uk))
    assert not cloud.nba_hours(datetime(2026, 12, 11, 3, 35, tzinfo=uk))
    assert not cloud.late_night(["nba"], datetime(2026, 12, 10, 3, 15, tzinfo=uk))
    assert cloud.nba_hours(datetime(2026, 12, 10, 18, 0, tzinfo=uk))
    assert not cloud.nba_hours(datetime(2026, 12, 10, 17, 55, tzinfo=uk))


def test_betlog_pinn(tmp_path):
    """Marco 9 Dec 2026: store Pinnacle's raw price at the time of the bet."""
    import csv
    import betlog
    log = tmp_path / "bets.csv"
    betlog.main(["--log", str(log), "add", "--book", "skybet", "--selection", "X", "--odds", "2.1",
                 "--stake", "10", "--fair", "2.0", "--pinn", "1.95"])
    betlog.main(["--log", str(log), "edit", "1", "--pinn", "1.93"])
    row = next(csv.DictReader(open(log)))
    assert row["pinn_odds"] == "1.93" and row["fair_odds"] == "2.0"


def test_track_moves(monkeypatch, tmp_path):
    """Marco 9 Dec 2026: save bookie + Pinnacle prices 10/30/60/120 min after each value bet."""
    import csv
    from datetime import datetime, timedelta, timezone
    import betlog
    import clv
    import ev_finder as ef
    log = tmp_path / "bets.csv"
    placed = datetime(2030, 12, 9, 18, 37, tzinfo=timezone.utc)
    betlog.main(["--log", str(log), "add", "--book", "betfair_sb_uk", "--event", "Derby County v Bristol City",
                 "--market", "h2h", "--selection", "Bristol City", "--odds", "2.90", "--stake", "5",
                 "--fair", "2.795", "--pinn", "2.72", "--at", placed.isoformat()])
    ko = "2030-12-09T19:45:00Z"
    game = {"id": "g1", "sport_key": "soccer_efl_champ", "home_team": "Derby County",
            "away_team": "Bristol City", "commence_time": ko}
    monkeypatch.setattr(clv, "upcoming", lambda key, lead: [game])

    def oc(h, d, a):
        return [{"name": "Derby County", "price": h}, {"name": "Draw", "price": d},
                {"name": "Bristol City", "price": a}]
    upd = "2030-12-09T18:45:00Z"
    data = {**game, "bookmakers": [
        {"key": "pinnacle", "last_update": upd, "markets": [{"key": "h2h", "last_update": upd, "outcomes": oc(2.6, 3.4, 2.9)}]},
        {"key": "betfair_sb_uk", "last_update": upd, "markets": [{"key": "h2h", "last_update": upd, "outcomes": oc(2.5, 3.3, 2.95)}]}]}
    calls = []
    monkeypatch.setattr(ef, "_api_get", lambda path, params: calls.append(path) or data)
    assert clv.track_moves(log, key="k", now=placed + timedelta(minutes=5)) == []
    out = clv.track_moves(log, key="k", now=placed + timedelta(minutes=12))
    assert len(out) == 1 and "+10m" in out[0]
    assert clv.track_moves(log, key="k", now=placed + timedelta(minutes=17)) == []  # already saved
    clv.track_moves(log, key="k", now=placed + timedelta(minutes=65))  # missed 30: takes 60 only
    rows = list(csv.DictReader(open(tmp_path / "price_moves.csv")))
    assert [r["check"] for r in rows] == ["10", "60"]
    assert rows[0]["book_odds"] == "2.950" and rows[0]["pinnacle"] == "2.900" and rows[0]["minutes_to_ko"] == "56"
