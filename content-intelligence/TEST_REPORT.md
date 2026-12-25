# Test report

25 Dec 2026, Ubuntu 24.04, Python 3.13.

## Official connections: not finished

| What | Result |
|---|---|
| YouTube API with a real key | **Passed** on 25 Dec 2026, run by the owner in GitHub Codespaces from an iPad: key accepted, 5 Arabic search results with date, duration and views, 1 channel, 5 comments. 1 search and 4 units used |
| Own YouTube channel with a real key | Not run. The owner has no channel |
| Instagram with the real account | **Not run yet.** Waiting for authorization |
| Google's live answer to a wrong key | Passed: clear message, nothing stored, no other route used, key absent from logs |
| Installer and YouTube commands in a fresh copy | Passed |
| Real research data analysed with a key set | Passed: no public-page video data in scores or report; the original file unchanged |
| `youtube mine` without a key, on a public test channel | Passed in the first version, not repeated |
| Database upgrade on the real data | Passed: copy saved, all rows kept and labelled, integrity check ok |
| Public-page collector in the first version | Passed: 68 requests worked, 11 single videos failed; stopped by hand after 8 minutes |
| Own-account screens in Chromium | Passed with made-up data in a temporary folder |

## Automated: 155 passed

`.venv/bin/python -m pytest -q`, about 30 seconds, no network. Covers the official connections with answers shaped like Google's and Meta's documentation: error types, quotas, token renewal, login checks, missing metrics, missing permissions, history, separation of own and competitor data, and that no token reaches an address, log, report or Git. Also covers Arabic text handling, trend rules, scoring, confidence, outliers, gaps, injury stories, parsers, privacy cleaning, reports, backup and all dashboard sections. Reddit and the YouTube Data API are tested on saved samples only.

## First version, run for real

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
- `schedule.sh --install` and runs started by cron
- `WITH_CLAUDE=1` in the weekly script
- Week-over-week comparison on real history (tested with sample data)
- macOS and Windows

## Data at the end of the build

2,265 discussions · 10,543 videos · 949 channels · 383 headlines · 922 papers · 2,697 autocomplete phrases · 39 topics
