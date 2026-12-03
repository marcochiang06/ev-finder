#!/bin/sh
# Football scan (same as ./run.sh). Extra flags pass through, e.g. ./football.sh --tokens
cd "$(dirname "$0")" && python3 ev_finder.py --html "$@"
