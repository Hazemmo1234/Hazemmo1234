#!/usr/bin/env bash
# Prints the schedule lines for this computer. Changes nothing unless you add --install (cron only).
D="$(cd "$(dirname "$0")" && pwd)"
L1="37 6 * * * bash \"$D/daily.sh\""
L2="12 7 * * 5 bash \"$D/weekly.sh\""
if [ "${1:-}" = "--install" ]; then
  { crontab -l 2>/dev/null | grep -vF "$D/"; echo "$L1"; echo "$L2"; } | crontab - && echo "Installed:" && crontab -l | grep -F "$D/"
else
  printf 'Daily 06:37 and weekly Friday 07:12, computer local time:\n%s\n%s\n\nTo install them: bash scripts/schedule.sh --install\n' "$L1" "$L2"
fi
