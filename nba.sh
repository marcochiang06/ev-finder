#!/bin/sh
# NBA scan: moneyline, spreads, totals; next 8 hours. Extra flags pass through, e.g. ./nba.sh --tokens
cd "$(dirname "$0")" && python3 ev_finder.py --html --nba "$@"
