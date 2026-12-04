"""Add a bookie to your .env (BOOKS, WEEKLY_EV_LIMITS, ACCAS_PER_EV). Safe to run twice.

    python3 addbook.py sportingbet          # 3 value bets a week, 1 £2 acca per 2
    python3 addbook.py paddypower 5 0.34    # custom weekly limit and acca rate
    python3 addbook.py --remove unibet_uk   # take a closed account out (bet history is kept)
"""
import sys
from pathlib import Path

env = Path(__file__).resolve().parent / ".env"
remove = "--remove" in sys.argv
args = [a for a in sys.argv[1:] if a != "--remove"]
book = args[0].strip().lower()
limit = args[1] if len(args) > 1 else "3"
accas = args[2] if len(args) > 2 else "0.5"
want = {"BOOKS": book, "WEEKLY_EV_LIMITS": f"{book}:{limit}", "ACCAS_PER_EV": f"{book}:{accas}"}
lines = env.read_text().splitlines() if env.exists() else []
for k, item in want.items():
    for i, line in enumerate(lines):
        if line.strip().startswith(k + "="):
            val = line.split("=", 1)[1].strip()
            names = [p.split(":")[0].strip() for p in val.split(",") if p.strip()]
            if remove:
                kept = [p for p in val.split(",") if p.strip() and p.split(":")[0].strip() != book]
                lines[i] = f"{k}={','.join(kept)}"
            elif book not in names:
                lines[i] = f"{k}={val + ',' if val else ''}{item}"
            break
    else:
        if k == "BOOKS" and not remove:
            # Not in .env yet: start from the built-in list, else the new book would never be scanned (4 Dec 2026)
            from ev_finder import DEFAULT_BOOKS
            names = [b for b in DEFAULT_BOOKS.split(",") if b]
            lines.append(f"BOOKS={','.join(names + ([book] if book not in names else []))}")
        elif k == "BOOKS" and remove:
            from ev_finder import DEFAULT_BOOKS
            lines.append(f"BOOKS={','.join(b for b in DEFAULT_BOOKS.split(',') if b and b != book)}")
env.write_text("\n".join(lines) + "\n")
for k in want:
    print(next((l for l in lines if l.startswith(k + "=")), f"{k} not set in .env (using the built-in default)"))

import gitsync  # noqa: E402  (phone scans use the same books: settings.env, 4 Dec 2026)
gitsync.push(f"addbook {'--remove ' if remove else ''}{book}")
