#!/bin/sh
# NFL scan: moneyline, spreads, totals (+ alt lines near Pinnacle's); next 6 hours. Extra flags pass through.
cd "$(dirname "$0")" || exit 1
python3 gitsync.py pull  # latest bets (incl. ones logged from your phone)
python3 ev_finder.py --html --nfl "$@"
