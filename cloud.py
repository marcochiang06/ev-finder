"""Runs on GitHub Actions when you tap "Run workflow" on your phone (4 Dec 2026).

    python3 cloud.py scan   # reads SPORT, HOURS, PROVIDER from the environment
    python3 cloud.py log    # reads BETLOG_COMMAND, e.g. "python3 betlog.py settle 52 --result win"
    python3 cloud.py auto   # timed scan (5 Dec 2026): scans only when a wanted game kicks off soon

Results go to the run's summary page and, if NTFY_TOPIC is set, to your phone through ntfy.
Inputs come in through environment variables and are never passed to a shell.
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PHONE = HERE / "phone.txt"


def run_url() -> str:
    s, r, i = (os.environ.get(k, "") for k in ("GITHUB_SERVER_URL", "GITHUB_REPOSITORY", "GITHUB_RUN_ID"))
    return f"{s}/{r}/actions/runs/{i}" if s and r and i else ""


def notify(title: str, body: str, tags: str = "") -> None:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        print("(No NTFY_TOPIC secret, so no phone notification. Results are on the run page.)")
        return
    data = body.encode("utf-8")
    if len(data) > 3900:  # ntfy turns longer messages into a file attachment
        data = data[:3800].decode("utf-8", "ignore").rsplit("\n\n", 1)[0].encode() + b"\n\n(more on the GitHub run page)"
    headers = {"Title": title.encode("ascii", "ignore").decode(), "Priority": "high"}
    if tags:
        headers["Tags"] = tags
    if run_url():
        headers["Click"] = run_url()
    req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=data, headers=headers, method="POST")
    try:
        urllib.request.urlopen(req, timeout=20).read()
        print("Sent to your phone.")
    except Exception as e:  # noqa: BLE001
        print(f"Couldn't send the phone notification: {e}")


def notify_detail(name: str, f: Path | None = None) -> None:
    """Every price checked (detail.txt) to the phone as a quiet notification with the full list
    attached (Marco, 5 Dec 2026). SCAN_DETAIL=0 in the workflow turns it off."""
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    f = f or HERE / "detail.txt"
    if not topic or not f.exists():
        return
    text = f.read_text(encoding="utf-8")
    first = text.splitlines()[0] if text else "Every price checked"
    games = sum(1 for ln in text.splitlines() if ln and not ln.startswith(" ") and not ln.startswith("Every"))
    headers = {"Title": f"{name} scan detail".encode("ascii", "ignore").decode(), "Priority": "2",
               "Tags": "mag", "Filename": "detail.txt",
               "Message": f"{first.split(' (')[0]} across {games} games. Tap the attachment to read it."}
    if run_url():
        headers["Click"] = run_url()
    req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=text.encode("utf-8"), headers=headers, method="PUT")
    try:
        urllib.request.urlopen(req, timeout=30).read()
        print("Sent the detail list to your phone.")
    except Exception as e:  # noqa: BLE001
        print(f"Couldn't send the detail list: {e}")


def summary(md: str) -> None:
    p = os.environ.get("GITHUB_STEP_SUMMARY")
    if p:
        with open(p, "a", encoding="utf-8") as f:
            f.write(md + "\n")


def run(args: list[str]) -> tuple[int, str]:
    """Run a script, echo its output to the log, return (exit code, output)."""
    r = subprocess.run([sys.executable, *args], cwd=HERE, capture_output=True, text=True, timeout=540)
    out = (r.stdout or "") + (("\n" + r.stderr) if r.stderr else "")
    print(out)
    return r.returncode, out


def last_lines(text: str, n: int = 6) -> str:
    return "\n".join([ln for ln in text.strip().splitlines() if ln.strip()][-n:])


def scan(quiet_if_nothing_new: bool = False) -> int:
    sport = os.environ.get("SPORT", "football").strip().lower()
    us = sport in ("nba", "nfl")
    sfx = f"_{sport}" if us else ""  # each sport keeps its own page (NBA 5 Dec, NFL 7 Dec 2026)
    args = ["ev_finder.py", "--phone", str(PHONE), "--html", str(HERE / f"ev_bets{sfx}.html")]
    if us:
        args.append(f"--{sport}")
    hours = os.environ.get("HOURS", "").strip()
    if hours:
        try:
            args += ["--hours", f"{float(hours):g}"]
        except ValueError:
            notify("Scan not run", f"'{hours}' isn't a number of hours. Leave it blank for the usual window.", "x")
            return 1
    if os.environ.get("SCAN_DETAIL", "").strip() in ("1", "yes", "on"):
        args += ["--detail", str(HERE / f"detail{sfx}.txt")]
    if os.environ.get("OPEN_BOOKS_ONLY"):
        args.append("--open-books-only")
    provider = os.environ.get("PROVIDER", "").strip()
    if provider in ("oddsrelay", "theoddsapi"):
        args += ["--provider", provider]
    code, out = run(args)
    name = sport.upper() if us else "Football"
    window = next((ln for ln in out.splitlines() if ln.startswith("Only games kicking off")), "")
    if code != 0 or not PHONE.exists():
        notify(f"{name} scan failed", last_lines(out) or "No output.", "x")
        summary(f"## {name} scan failed\n```\n{last_lines(out, 20)}\n```")
        return 1
    text = PHONE.read_text()
    n = re.match(r"(\d+) \+EV", text)
    count = int(n.group(1)) if n else 0
    if os.environ.get("DETAIL_TO_PHONE", "").strip() in ("1", "yes", "on"):  # off: Marco, 5 Dec 16:00
        notify_detail(name, HERE / f"detail{sfx}.txt")
    if quiet_if_nothing_new:
        new = bet_ids(text) - read_seen()
        write_seen(bet_ids(text) | read_seen())
        if not new:
            print("No new +EV bets since the last timed scan, so no phone notification.")
            summary(f"## {name} timed scan: nothing new\n{window}\n\n```\n{text}\n```")
            return 0
    notify(f"{name}: {count} +EV bet{'s' if count != 1 else ''}", text + (f"\n\n{window}" if window else ""),
           "moneybag" if count else "zzz")
    summary(f"## {name} scan\n{window}\n\n```\n{text}\n```\n\n<details><summary>Full output</summary>\n\n"
            f"```\n{out}\n```\n</details>")
    return 0


# --------------------------------------------------------------------------- #
# Timed scans (Marco, 5 Dec 2026: The Odds API 100K plan, scans timed around kick-offs)
# --------------------------------------------------------------------------- #
SEEN = HERE / ".auto_seen.txt"  # kept between runs by the workflow's cache


def bet_ids(text: str) -> set[str]:
    """Each bet in phone.txt as 'book | selection | game', ignoring odds/EV that move a little."""
    ids = set()
    for block in text.split("\n\n"):
        lines = block.strip().splitlines()
        if len(lines) >= 3 and re.match(r"[+-]\d", lines[0]):
            book = re.sub(r"^[+-][\d.]+%\s+", "", lines[0]).split("  ")[0]
            ids.add(f"{book} | {lines[1]} | {lines[2].split(',')[0]}")
    return ids


def read_seen() -> set[str]:
    from datetime import date
    if not SEEN.exists():
        return set()
    lines = SEEN.read_text().splitlines()
    if not lines or lines[0] != date.today().isoformat():
        return set()  # a new day: everything counts as new again
    return set(lines[1:])


def write_seen(ids: set[str]) -> None:
    from datetime import date
    SEEN.write_text("\n".join([date.today().isoformat(), *sorted(ids)]) + "\n")


def paused(today=None) -> str:
    """AUTO_PAUSE=2026-12-15..2027-01-15 (several: comma separated). Returns the range if today is in one."""
    from datetime import date
    today = today or date.today()
    for part in os.environ.get("AUTO_PAUSE", "").split(","):
        if ".." in part:
            a, b = (date.fromisoformat(x.strip()) for x in part.split("..", 1))
            if a <= today <= b:
                return part.strip()
    return ""


def night_stop(now=None) -> bool:
    """AUTO_STOP=03:00-09:00 (UK time): Marco, 5 Dec 2026 - timed scans stop at 3am. Runs in
    that window do nothing."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    spec = os.environ.get("AUTO_STOP", "").strip()
    if "-" not in spec:
        return False
    now = now or datetime.now(ZoneInfo("Europe/London"))
    a, b = (x.strip() for x in spec.split("-", 1))
    t = now.strftime("%H:%M")
    return a <= t < b if a <= b else (t >= a or t < b)


def late_night(sports, now=None) -> bool:
    """True when a sport's start_times.csv range runs past the 3am night stop and covers now,
    e.g. nba "18:00-03:30" (Marco, 9 Dec 2026). Only an explicit end lifts the night stop."""
    for sp in sports:
        cell = start_time(sp, now).lower()
        if "-" not in cell:
            continue
        a, b = (x.strip() for x in cell.split("-", 1))
        if b < a and b > "03:00" and in_window(cell, now):
            return True
    return False


def in_window(spec: str, now=None) -> bool:
    """'HH:MM-HH:MM' in UK time, end included; a window past midnight (18:00-03:00) wraps.
    Empty = any time."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    spec = (spec or "").strip()
    if "-" not in spec:
        return True
    now = now or datetime.now(ZoneInfo("Europe/London"))
    a, b = (x.strip() for x in spec.split("-", 1))
    t = now.strftime("%H:%M")
    return a <= t <= b if a <= b else (t >= a or t <= b)


START_TIMES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "start_times.csv")


def start_time(sport: str, now=None, path: str = START_TIMES) -> str:
    """That day's start time (HH:MM, UK) for timed scans of a sport, from start_times.csv
    (date,football,nba). Marco, 7 Dec 2026: set day by day from the day's games. Runs before
    4am count as the previous day (an NBA night can run to 03:30). No row or empty cell = no
    start time."""
    import csv
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    now = now or datetime.now(ZoneInfo("Europe/London"))
    day = (now - timedelta(hours=4)).strftime("%Y-%m-%d")
    try:
        with open(path, newline="") as f:
            for row in csv.DictReader(f):
                if (row.get("date") or "").strip() == day:
                    return (row.get(sport) or "").strip()
    except FileNotFoundError:
        pass
    return ""


def _day_window(sport: str, default_end: str, default_spec: str, now=None) -> bool:
    """A day's cell in start_times.csv: "HH:MM" (start, until default_end), "HH:MM-HH:MM"
    (start and end, Marco 8 Dec 2026), or "off" (no timed scans that day). Empty: default_spec."""
    cell = start_time(sport, now).lower()
    if cell in ("off", "no", "none", "x"):
        return False
    if "-" in cell:
        return in_window(cell, now)
    return in_window(f"{cell}-{default_end}" if cell else default_spec, now)


def football_hours(now=None) -> bool:
    """AUTO_FOOTBALL_HOURS=09:00-20:00 (UK): Marco, 6 Dec 2026 - last football timed scan at 8pm.
    The day's cell in start_times.csv replaces the start (or start and end)."""
    spec = os.environ.get("AUTO_FOOTBALL_HOURS", "").strip()
    end = spec.split("-", 1)[1].strip() if "-" in spec else "23:59"
    return _day_window("football", end, spec, now)


def nba_hours(now=None) -> bool:
    """NBA timed scans: the day's cell in start_times.csv (Marco, 7-8 Dec 2026); a start alone
    runs until 03:00. No cell = any time. The 3am night stop still applies."""
    return _day_window("nba", "03:00", "", now)


def nfl_hours(now=None) -> bool:
    """NFL timed scans: same rules as NBA (Marco, 7 Dec 2026)."""
    return _day_window("nfl", "03:00", "", now)


def kickoff_soon(lead_hours: float, sport_name: str = "football") -> list[str]:
    """Wanted games (football, or NBA) kicking off within lead_hours. Uses The Odds API's events
    list, which costs no credits."""
    import json
    import urllib.parse
    from datetime import datetime, timedelta, timezone
    import ev_finder as ef
    import leagues as lg
    key = ef.load_api_key()
    spec = ef._env_setting("LEAGUES", "top5")
    names = lg.allowed_names(spec)
    now = datetime.now(timezone.utc)
    fmt = "%Y-%m-%dT%H:%M:%SZ"
    games = []
    us = ef.US_SPORTS.get(sport_name)
    for sport in ([us["key"]] if us else ef.football_sport_keys(key, spec)):
        q = urllib.parse.urlencode({"apiKey": key, "commenceTimeFrom": now.strftime(fmt),
                                    "commenceTimeTo": (now + timedelta(hours=lead_hours)).strftime(fmt)})
        try:
            with urllib.request.urlopen(f"{ef.API_BASE}/sports/{sport}/events?{q}", timeout=30) as r:
                evs = json.load(r)
        except Exception as e:  # noqa: BLE001
            print(f"  {sport}: couldn't list games ({e})")
            continue
        games += [f"{ef.uk_time(e.get('commence_time'))} {e['home_team']} v {e['away_team']}"
                  for e in evs if (us or lg.keep(e, names))]
    return sorted(games)


def clv_step() -> None:
    """Save Pinnacle's fair closing price for open value bets kicking off in the next few minutes
    (Marco, 5 Dec 2026). A few credits per bet; never stops the scan."""
    if os.environ.get("AUTO_CLV", "1").strip().lower() in ("0", "no", "off"):
        return
    try:
        import betlog
        import clv
        log = Path(__file__).resolve().parent / "bets.csv"
        lines = clv.capture(log)
        try:
            for ln in clv.track_moves(log):  # Marco, 9 Dec 2026: price moves after each bet
                print(ln)
        except Exception as e:  # noqa: BLE001
            print(f"Moves: couldn't check prices after bets ({e})")
        for ln in lines:
            print(ln)
        if lines:
            print(betlog.clv_summary(betlog.read_log(log)))
    except Exception as e:  # noqa: BLE001
        print(f"CLV: couldn't check closing prices ({e})")


def open_books() -> list[str]:
    """Books on The Odds API still under today's value-bet limit (bets.csv as synced to GitHub)."""
    import ev_finder as ef
    from betlog import book_done, read_log
    rows = read_log(HERE / "bets.csv")
    paused_books = {b.strip() for b in ef._env_setting("PAUSED_BOOKS", "").split(",") if b.strip()}
    return [b for b in (x.strip() for x in ef.DEFAULT_BOOKS.split(",")) if b and b not in ef.NOT_ON_ODDS_API
            and b not in paused_books and not book_done(rows, b)]


def auto() -> int:
    """Timed scan of every sport in AUTO_SPORTS (default football,nba; SPORT=nba does NBA only).
    Each sport is scanned only if a wanted game kicks off soon: football within AUTO_LEAD_HOURS
    (default 6), NBA within AUTO_NBA_LEAD_HOURS (default 6). Checking is free. Only books with no
    value bet today are fetched. Phone notification only for new +EV bets."""
    sport = os.environ.get("SPORT", "football").strip().lower()
    sports = [sport] if sport in ("nba", "nfl") else \
        [x.strip() for x in os.environ.get("AUTO_SPORTS", "football").split(",") if x.strip()]
    if os.environ.get("AUTO_ON", "yes").strip().lower() not in ("yes", "on", "true", "1") \
            and os.environ.get("GITHUB_EVENT_NAME") == "schedule":
        print("Timed scans are switched off (AUTO_ON in auto-scan.yml). Nothing to do.")
        return 0
    if night_stop() and not late_night(sports):
        # Marco, 6 Dec 2026: don't switch the workflow off (cron-job.org then fails and disables
        # itself). The cron job's own hours stop the calls at 3am; this is just a safety net.
        print(f"Night time (after {os.environ['AUTO_STOP'].split('-')[0]} UK), so no scan (cost: 0 credits).")
        return 0
    p = paused()
    if p:
        print(f"Timed scans are paused ({p}). Nothing to do.")
        return 0
    import ev_finder as ef
    clv_step()
    left_books = open_books()
    all_books = os.environ.get("AUTO_ALL_BOOKS", "").strip() in ("1", "yes", "on")
    if not left_books and not all_books:
        print("Every book has its value bet for today, so no scan (cost: 0 credits).")
        summary("## No scan\nEvery book has its value bet for today.")
        return 0
    print("Books still open today: " + ", ".join(ef.BOOK_NAMES.get(b, b) for b in left_books))
    ef.odds_api_sports(ef.load_api_key())  # free: reads the credit balance
    left = ef.CREDITS.get("remaining")
    floor = int(os.environ.get("AUTO_MIN_CREDITS", "5000") or 0)
    if left is not None and float(left) < floor:
        msg = f"Only {float(left):.0f} Odds API credits left (keeping {floor} for scans you start yourself)."
        print(msg)
        summary(f"## Timed scan skipped\n{msg}")
        return 0
    os.environ["PROVIDER"] = "theoddsapi"
    if all_books:
        # Marco, 5 Dec 2026: show every book (done ones marked) while he learns the feed. Costs ~2x
        # (13 bookies incl. Pinnacle = 2 Odds API regions instead of 1).
        os.environ["SHOW_DONE_BOOKS"] = "1"
    else:
        os.environ["OPEN_BOOKS_ONLY"] = "1"
    code = 0
    for sp in sports:
        name = sp.upper() if sp in ("nba", "nfl") else "Football"
        lead = float(os.environ.get({"nba": "AUTO_NBA_LEAD_HOURS", "nfl": "AUTO_NFL_LEAD_HOURS"}.get(
            sp, "AUTO_LEAD_HOURS"), "6") or 6)
        if sp == "nfl" and not nfl_hours():
            print(f"NFL: outside today's timed-scan hours ({start_time('nfl')} UK), so no scan (cost: 0 credits).")
            continue
        if sp not in ("nba", "nfl") and not football_hours():
            st = start_time("football")
            print(f"Football: outside {(st + '-' + os.environ.get('AUTO_FOOTBALL_HOURS', '-').split('-')[1]) if st else os.environ.get('AUTO_FOOTBALL_HOURS')} UK, so no scan (cost: 0 credits).")
            continue
        if sp == "nba" and not nba_hours():
            print(f"NBA: outside today's timed-scan hours ({start_time('nba')} UK), so no scan (cost: 0 credits).")
            continue
        games = kickoff_soon(lead, sp)
        if not games:
            print(f"{name}: no wanted games kick off in the next {lead:g} hours, so no scan (cost: 0 credits).")
            summary(f"## {name}: no scan\nNo wanted games kick off in the next {lead:g} hours.")
            continue
        print(f"{name}: {len(games)} game(s) kick off in the next {lead:g} hours:\n  " + "\n  ".join(games))
        os.environ["SPORT"] = sp
        code = max(code, scan(quiet_if_nothing_new=True))
    return code


DASHES = {"—": "--", "–": "--", "−": "-", "“": '"', "”": '"', "‘": "'", "’": "'"}
ALLOWED = {"add", "settle", "edit", "list", "report", "bankroll"}


def parse_commands(text: str) -> list[list[str]]:
    """'python3 betlog.py settle 52 --result win; settle 53 --result loss' -> argument lists.

    Fixes iPhone autocorrect (— to --, curly quotes). Each command may start with
    'python3 betlog.py' or just the subcommand. Separate several with ; or && or new lines.
    """
    for a, b in DASHES.items():
        text = text.replace(a, b)
    cmds = []
    for part in re.split(r";|&&|\n", text):
        words = shlex.split(part.strip())
        while words and (words[0] in ("python3", "python", "./betlog.py") or words[0].endswith("betlog.py")):
            words = words[1:]
        if not words:
            continue
        if words[0] not in ALLOWED:
            raise ValueError(f"'{words[0]}' isn't a betlog command. Use add, settle, edit, list or bankroll.")
        cmds.append(words)
    return cmds


def log() -> int:
    if not (HERE / "bets.csv").exists():
        notify("Bet not logged", "Your bet log isn't on GitHub yet. On your Mac, run: python3 gitsync.py", "x")
        return 1
    raw = os.environ.get("BETLOG_COMMAND", "")
    try:
        cmds = parse_commands(raw)
    except ValueError as e:
        notify("Bet not logged", str(e), "x")
        return 1
    if not cmds:
        notify("Bet not logged", "The command box was empty.", "x")
        return 1
    outputs, failed = [], False
    for c in cmds:
        code, out = run(["betlog.py", *c])
        failed |= code != 0
        outputs.append(f"> {' '.join(c)}\n{last_lines(out, 12)}")
        if code != 0:
            break
    body = "\n\n".join(outputs)
    title = "Betlog error" if failed else ("Betlog" if all(c[0] in ("list", "report", "bankroll") for c in cmds)
                                           else "Bet log updated")
    notify(title, body, "x" if failed else "white_check_mark")
    summary(f"## {title}\n```\n{body}\n```")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit({"scan": scan, "log": log, "auto": auto}[sys.argv[1]]())
