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
    # Never sit waiting for a hidden username/password prompt: fail and explain instead.
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    return subprocess.run(["git", *args], cwd=HERE, capture_output=True, text=True, timeout=timeout, env=env)


LOGIN_HELP = ("GitHub needs your login saved on this Mac. Run these two lines once:\n"
              "  git config --global credential.helper osxkeychain\n"
              "  git push\n"
              "and enter your GitHub username and token when asked. After that it uploads by itself.")


def _explain(stderr: str) -> str:
    err = stderr.strip()
    if re.search(r"terminal prompts disabled|could not read Username|Authentication failed|403", err):
        return LOGIN_HELP
    return err.splitlines()[-1] if err else "unknown error"


def _warn(msg: str) -> None:
    print(f"(sync) {msg}", file=sys.stderr)


def pull() -> bool:
    if not _enabled():
        return True
    try:
        r = _git("pull", "--rebase", "--autostash", "-q")
        if r.returncode != 0:
            _git("rebase", "--abort")
            _warn("Couldn't get the latest bets from GitHub. Using the bets on this computer.\n"
                  + _explain(r.stderr))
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
            ahead = _git("rev-list", "--count", "@{u}..HEAD").stdout.strip()
            if ahead in ("", "0"):
                print("(sync) Bet log already up to date on GitHub.", file=sys.stderr)
                return True
        else:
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
        _warn("Saved on this Mac but NOT uploaded to GitHub, so phone scans won't see it yet.\n"
              + _explain(r.stderr) + "\nOr try again later with: python3 gitsync.py")
        return False
    except Exception as e:  # noqa: BLE001
        _warn(f"Couldn't upload the bet log: {e}")
        return False


if __name__ == "__main__":
    if not _enabled():
        print("(sync) Not a git folder (or git missing), nothing to sync.")
    elif sys.argv[1:] == ["pull"]:
        pull()
    else:
        pull()
        push("Sync bets and settings")
