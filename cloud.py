"""Runs on GitHub Actions when you tap "Run workflow" on your phone (4 Dec 2026).

    python3 cloud.py scan   # reads SPORT, HOURS, PROVIDER from the environment
    python3 cloud.py log    # reads BETLOG_COMMAND, e.g. "python3 betlog.py settle 52 --result win"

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
BOARD = HERE / "everything_considered.txt"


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


def notify_file(title: str, message: str, path: Path) -> None:
    """Send a text file to the phone as an ntfy attachment (tap to open it)."""
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic or not path.exists():
        return
    headers = {"Title": title.encode("ascii", "ignore").decode(), "Filename": path.name,
               "Message": message.encode("ascii", "ignore").decode(), "Tags": "page_facing_up"}
    req = urllib.request.Request(f"https://ntfy.sh/{topic}", data=path.read_bytes(), headers=headers, method="PUT")
    try:
        urllib.request.urlopen(req, timeout=30).read()
        print("Sent the full list to your phone.")
    except Exception as e:  # noqa: BLE001
        print(f"Couldn't send the full list: {e}")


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


def scan() -> int:
    sport = os.environ.get("SPORT", "football").strip().lower()
    args = ["ev_finder.py", "--phone", str(PHONE), "--board", str(BOARD)]
    if sport == "nba":
        args.append("--nba")
    hours = os.environ.get("HOURS", "").strip()
    if hours:
        try:
            args += ["--hours", f"{float(hours):g}"]
        except ValueError:
            notify("Scan not run", f"'{hours}' isn't a number of hours. Leave it blank for the usual window.", "x")
            return 1
    provider = os.environ.get("PROVIDER", "").strip()
    if provider in ("oddsrelay", "theoddsapi"):
        args += ["--provider", provider]
    code, out = run(args)
    name = "NBA" if sport == "nba" else "Football"
    window = next((ln for ln in out.splitlines() if ln.startswith("Only games kicking off")), "")
    if code != 0 or not PHONE.exists():
        notify(f"{name} scan failed", last_lines(out) or "No output.", "x")
        summary(f"## {name} scan failed\n```\n{last_lines(out, 20)}\n```")
        return 1
    text = PHONE.read_text()
    n = re.match(r"(\d+) \+EV", text)
    count = int(n.group(1)) if n else 0
    notify(f"{name}: {count} +EV bet{'s' if count != 1 else ''}", text + (f"\n\n{window}" if window else ""),
           "moneybag" if count else "zzz")
    if BOARD.exists():
        n_prices = max(0, len(BOARD.read_text().splitlines()) - 3)
        notify_file(f"{name}: everything considered", f"{n_prices} prices, best EV first. Tap to open.", BOARD)
    board = BOARD.read_text() if BOARD.exists() else ""
    summary(f"## {name} scan\n{window}\n\n```\n{text}\n```\n\n<details><summary>Everything considered</summary>\n\n"
            f"```\n{board[:400000]}\n```\n</details>\n\n<details><summary>Full output</summary>\n\n"
            f"```\n{out}\n```\n</details>")
    return 0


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
    sys.exit({"scan": scan, "log": log}[sys.argv[1]]())
