"""Keep the latest timed-scan results open in a browser tab on your Mac (5 Dec 2026).

    python3 live.py      (or ./live.sh)   - leave Terminal open; Ctrl+C stops it

Opens three tabs, football, NBA and NFL. Every minute it fetches the pages the timed scans save on GitHub (the private 'results'
branch, using your normal git login) into ev_live_football.html / _nba / _nfl. The tab reloads itself every minute.
"""
from __future__ import annotations

import subprocess
import time
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAGES = {"ev_bets.html": HERE / "ev_live_football.html", "ev_bets_nba.html": HERE / "ev_live_nba.html",
         "ev_bets_nfl.html": HERE / "ev_live_nfl.html"}  # football, NBA, NFL (7 Dec 2026)
OUT = PAGES["ev_bets.html"]
EVERY = 60  # seconds


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True)


def sport_name(src: str) -> str:
    return "NBA" if "nba" in src else "NFL" if "nfl" in src else "Football"


def refresh(src: str = "ev_bets.html") -> str:
    out = PAGES[src]
    r = git("fetch", "-q", "origin", "results")
    if r.returncode != 0:
        err = (r.stderr.strip().splitlines() or ["?"])[-1]
        if "couldn't find remote ref" in err:
            msg = "Waiting for the first timed scan to save its results (checking every minute)."
        else:
            msg = "Couldn't reach GitHub: " + err
        if not out.exists() or "Waiting" in msg:
            out.write_text(f"<meta http-equiv=refresh content={EVERY}><p style='font:16px sans-serif'>{msg}</p>",
                           encoding="utf-8")
        return msg
    page = git("show", f"FETCH_HEAD:{src}")
    if page.returncode != 0:
        if not out.exists():
            out.write_text(f"<meta http-equiv=refresh content={EVERY}><p style='font:16px sans-serif'>"
                           "No results yet for this sport (checking every minute).</p>", encoding="utf-8")
        return f"No {src} yet (a timed scan saves one when it scans)."
    when = git("log", "-1", "--format=%s", "FETCH_HEAD").stdout.strip()
    name = sport_name(src)
    banner = (f"<title>{name} EV bets</title><meta http-equiv=refresh content={EVERY}>"
              f"<div style='background:#fff3cd;padding:6px 10px;font:14px sans-serif'>"
              f"{name}: {when}. Checks GitHub every minute. Timed scans only re-scan when a game kicks off soon "
              f"(football within 3 hours, NBA/NFL 6; football until 8pm; start times set per day) and a book is still open, so an older time can be normal.</div>")
    out.write_text(banner + page.stdout, encoding="utf-8")
    return f"Updated: {when}"


def main() -> None:
    for src, out in PAGES.items():
        print(f"{sport_name(src)}: " + refresh(src))
        webbrowser.open(out.resolve().as_uri())
    print("Leave this window open. Press Ctrl+C to stop.")
    last = ""
    try:
        while True:
            time.sleep(EVERY)
            msg = " | ".join(refresh(src) for src in PAGES)
            if msg != last:
                print(time.strftime("%H:%M"), msg)
                last = msg
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
