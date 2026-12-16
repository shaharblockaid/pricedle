#!/bin/bash
# Run by launchd every 30 min + at login. Idempotent: build_puzzle.py exits early once today's puzzle exists.
export USER=$(id -un) LOGNAME=$(id -un) TZ=Asia/Jerusalem PATH=$HOME/.local/bin:/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin
cd "$(dirname "$0")" || exit 1
[ "$(date +%H%M)" -lt 0720 ] && exit 0 # Super-Pharm publishes ~07:01-07:15
git pull -q --rebase || exit 1
python3 build_puzzle.py || exit 1
git add puzzle.json puzzle.js used.json
git diff --cached --quiet || { git commit -q -m "puzzle $(date +%F)" && git push -q; }
