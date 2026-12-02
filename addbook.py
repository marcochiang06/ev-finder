"""Add a bookie to your .env (BOOKS, WEEKLY_EV_LIMITS, ACCAS_PER_EV). Safe to run twice.

    python3 addbook.py sportingbet          # 3 value bets a week, 1 £2 acca per 2
    python3 addbook.py paddypower 5 0.34    # custom weekly limit and acca rate
"""
import sys
from pathlib import Path

env = Path(__file__).resolve().parent / ".env"
book = sys.argv[1].strip().lower()
limit = sys.argv[2] if len(sys.argv) > 2 else "3"
accas = sys.argv[3] if len(sys.argv) > 3 else "0.5"
want = {"BOOKS": book, "WEEKLY_EV_LIMITS": f"{book}:{limit}", "ACCAS_PER_EV": f"{book}:{accas}"}
lines = env.read_text().splitlines() if env.exists() else []
for k, item in want.items():
    for i, line in enumerate(lines):
        if line.strip().startswith(k + "="):
            val = line.split("=", 1)[1].strip()
            names = [p.split(":")[0].strip() for p in val.split(",") if p.strip()]
            if book not in names:
                lines[i] = f"{k}={val + ',' if val else ''}{item}"
            break
    else:
        pass  # setting not in .env: the built-in default already includes the main books
env.write_text("\n".join(lines) + "\n")
for k in want:
    print(next((l for l in lines if l.startswith(k + "=")), f"{k} not set in .env (using the built-in default)"))
