# Test report

25 Dec 2026, Ubuntu 24.04, Python 3.13.

## Automated: 102 passed

`.venv/bin/python -m pytest -q`, about 16 seconds, no network. Covers Arabic text handling, trend rules, scoring, confidence, outliers, gaps, injury stories, parsers, privacy cleaning, reports, backup and all dashboard sections. Reddit and the YouTube Data API are tested on saved samples only.

## Run for real

| What | Result |
|---|---|
| Clean install in an empty folder | Passed |
| Google Trends, Trending Now, autocomplete | Passed |
| YouTube search, channels, comments (no key) | Passed. A few single videos failed and were logged |
| Google News, BBC RSS, PubMed, Europe PMC | Passed. One PubMed request was throttled and succeeded on retry |
| GDELT | Partial. Often throttled, 3 records in total |
| Reddit | **Failed.** Blocked by the build environment's network |
| YouTube captions | **Failed.** YouTube refused the server's address |
| `scripts/daily.sh` | Passed, about 11 minutes with part of the data fresh |
| `scripts/weekly.sh` | Passed, about 10 minutes, report and backup written |
| Backup | Passed integrity check |
| `investigate` on a new subject | Passed. The test topic was then removed |
| `competitor` with a handle, an ID and bad input | Passed |
| `/content-research discover` in Claude Code | Passed |
| MCP servers | Both start and list their tools. No tool call was made |
| Dashboard, 9 sections in Chromium | Passed, no errors |

## Not tested

- The other seven `/content-research` modes inside Claude Code
- YouTube Data API with a real key
- `schedule.sh --install` and runs started by cron
- `WITH_CLAUDE=1` in the weekly script
- Week-over-week comparison on real history (tested with sample data)
- macOS and Windows

## Data at the end of the build

2,265 discussions · 10,543 videos · 949 channels · 383 headlines · 922 papers · 2,697 autocomplete phrases · 39 topics
