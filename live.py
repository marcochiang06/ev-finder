"""Keep the latest timed-scan results open in a browser tab on your Mac (5 Dec 2026).

    python3 live.py      (or ./live.sh)   - leave Terminal open; Ctrl+C stops it

Every minute it fetches the page the timed scans save on GitHub (the private 'results'
branch, using your normal git login) into ev_live.html. The tab reloads itself every minute.
"""
from __future__ import annotations

import subprocess
import time
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "ev_live.html"
EVERY = 60  # seconds


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True)


def refresh() -> str:
    r = git("fetch", "-q", "origin", "results")
    if r.returncode != 0:
        err = (r.stderr.strip().splitlines() or ["?"])[-1]
        if "couldn't find remote ref" in err:
            msg = "Waiting for the first timed scan to save its results (checking every minute)."
        else:
            msg = "Couldn't reach GitHub: " + err
        if not OUT.exists() or "Waiting" in msg:
            OUT.write_text(f"<meta http-equiv=refresh content={EVERY}><p style='font:16px sans-serif'>{msg}</p>",
                           encoding="utf-8")
        return msg
    page = git("show", "FETCH_HEAD:ev_bets.html")
    if page.returncode != 0:
        return "No results page yet (a timed scan saves one when it runs a scan)."
    when = git("log", "-1", "--format=%s", "FETCH_HEAD").stdout.strip()
    banner = (f"<meta http-equiv=refresh content={EVERY}>"
              f"<div style='background:#fff3cd;padding:6px 10px;font:14px sans-serif'>"
              f"Live: {when}. Checks GitHub every minute. Timed scans only re-scan when a game kicks off "
              f"within 2 hours and a book is still open, so an older time can be normal.</div>")
    OUT.write_text(banner + page.stdout, encoding="utf-8")
    return f"Updated: {when}"


def main() -> None:
    print(refresh())
    webbrowser.open(OUT.resolve().as_uri())
    print("Leave this window open. Press Ctrl+C to stop.")
    last = ""
    try:
        while True:
            time.sleep(EVERY)
            msg = refresh()
            if msg != last:
                print(time.strftime("%H:%M"), msg)
                last = msg
    except KeyboardInterrupt:
        print("Stopped.")


if __name__ == "__main__":
    main()
