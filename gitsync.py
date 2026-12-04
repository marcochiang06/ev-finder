"""Keep bets.csv (and your non-secret settings) the same on your Mac and in the phone scans.

The phone scans run on GitHub, so they read bets.csv from the repo. This file:
  - pull: fetch the latest bets.csv (and code) before a scan or before logging a bet
  - push: save bets.csv to GitHub after you log, settle or edit a bet

Your .env is never uploaded. Only its non-secret lines (no keys) are copied to
settings.env, which the phone scan uses so it checks the same books and limits.

    python3 gitsync.py          # pull, then save bets.csv + settings to GitHub
    python3 gitsync.py pull     # just pull
It never stops a scan or a bet log: if syncing fails it prints a warning and carries on.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SECRET = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|TOPIC)", re.I)


def _enabled() -> bool:
    return (HERE / ".git").exists() and shutil.which("git") is not None and not os.environ.get("EVF_NO_SYNC")


def _git(*args: str, timeout: int = 30) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True, timeout=timeout)


def _warn(msg: str) -> None:
    print(f"(sync) {msg}", file=sys.stderr)


def pull() -> bool:
    if not _enabled():
        return True
    try:
        r = _git("pull", "--rebase", "--autostash", "-q")
        if r.returncode != 0:
            _git("rebase", "--abort")
            _warn("Couldn't get the latest bets from GitHub (offline?). Using the bets on this computer. "
                  + (r.stderr.strip().splitlines() or [""])[-1])
            return False
        return True
    except Exception as e:  # noqa: BLE001 - never block a scan
        _warn(f"Couldn't get the latest bets from GitHub: {e}")
        return False


def write_settings() -> None:
    """Copy .env's non-secret settings to settings.env for the phone scans."""
    env = HERE / ".env"
    if not env.exists():
        return
    keep = [ln for ln in env.read_text().splitlines()
            if "=" in ln and not ln.lstrip().startswith("#") and not SECRET.search(ln.split("=", 1)[0])]
    text = "# Copied from your .env by gitsync.py (no keys). Used by the phone scans.\n" + "\n".join(keep) + "\n"
    out = HERE / "settings.env"
    if not out.exists() or out.read_text() != text:
        out.write_text(text)


def push(message: str = "Update bets") -> bool:
    if not _enabled():
        return True
    try:
        write_settings()
        files = [f for f in ("bets.csv", "settings.env") if (HERE / f).exists()]
        if not files:
            return True
        _git("add", *files)
        if _git("diff", "--cached", "--quiet").returncode == 0:
            return True  # nothing changed
        r = _git("commit", "-q", "-m", message)
        if r.returncode != 0:
            _warn("Couldn't save the bet log to git: " + r.stderr.strip())
            return False
        for _ in range(3):
            r = _git("push", "-q", timeout=60)
            if r.returncode == 0:
                print("(sync) Bet log saved to GitHub, phone scans will see it.", file=sys.stderr)
                return True
            pull()
        _warn("Saved here but couldn't upload to GitHub yet. It will go up next time you log a bet "
              "or run python3 gitsync.py. " + (r.stderr.strip().splitlines() or [""])[-1])
        return False
    except Exception as e:  # noqa: BLE001
        _warn(f"Couldn't upload the bet log: {e}")
        return False


if __name__ == "__main__":
    if sys.argv[1:] == ["pull"]:
        pull()
    else:
        pull()
        push("Sync bets and settings")
