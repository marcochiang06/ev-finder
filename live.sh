#!/bin/sh
# Keeps the latest timed-scan results open in your browser. Ctrl+C to stop.
cd "$(dirname "$0")" || exit 1
python3 live.py
