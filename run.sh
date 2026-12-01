#!/bin/sh
# Mac/Linux: double-click or run ./run.sh
cd "$(dirname "$0")" && python3 ev_finder.py --doubles --html "$@"
