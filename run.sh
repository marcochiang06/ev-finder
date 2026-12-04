#!/bin/sh
# Mac/Linux: double-click or run ./run.sh
cd "$(dirname "$0")" || exit 1
python3 gitsync.py pull  # latest bets (incl. ones logged from your phone)
python3 ev_finder.py --html "$@"
