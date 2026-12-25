#!/usr/bin/env bash
# Weekly run: collect, compare, write reports/weekly_DATE.md, back up the database.
# WITH_CLAUDE=1 also lets Claude Code write the angles and hooks (uses your own Claude plan).
cd "$(dirname "$0")/.." || exit 1
bash scripts/daily.sh weekly
./ci backup >> logs/scheduled.log 2>&1
if [ "${WITH_CLAUDE:-0}" = 1 ]; then
  (cd .. && claude -p "/content-research weekly. The data was collected today, so use weekly --no-collect.") >> logs/scheduled.log 2>&1
fi
