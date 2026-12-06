#!/bin/sh
# NBA scan: moneyline, spreads, totals; next 3 hours. Extra flags pass through, e.g. ./nba.sh --tokens
cd "$(dirname "$0")" || exit 1
python3 gitsync.py pull  # latest bets (incl. ones logged from your phone)
python3 ev_finder.py --html --nba "$@"
