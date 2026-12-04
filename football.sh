#!/bin/sh
# Football scan (same as ./run.sh). Extra flags pass through, e.g. ./football.sh --tokens
cd "$(dirname "$0")" || exit 1
python3 gitsync.py pull  # latest bets (incl. ones logged from your phone)
python3 ev_finder.py --html "$@"
