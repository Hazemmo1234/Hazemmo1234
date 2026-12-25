#!/usr/bin/env bash
# Daily run for cron or launchd. A lock stops two runs from overlapping.
cd "$(dirname "$0")/.." || exit 1
mkdir logs/run.lock 2>/dev/null || { [ -n "$(find logs/run.lock -maxdepth 0 -mmin +240)" ] || { echo "Another run is active"; exit 0; }; }
trap 'rmdir logs/run.lock' EXIT
./ci "${1:-daily}" >> logs/scheduled.log 2>&1
