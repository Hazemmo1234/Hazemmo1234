# Data sources

All free. Status is from the build on 25 Dec 2026. `./ci health` shows the status on your computer.

| Source | Gives | Access | Status |
|---|---|---|---|
| Google Trends, Egypt | 5-year weekly interest, web and YouTube, related searches | `trendspyg`, no key | Working |
| Google Trending Now, Egypt | What Egypt searches today | `trendspyg`, no key | Working |
| Google and YouTube autocomplete | The words people type | Public suggest address, no key | Working |
| YouTube public pages | Search results, channel lists, views | `yt-dlp`, no key | Working |
| YouTube comments | Audience questions | `yt-dlp`, no key | Working |
| YouTube Data API v3 | Exact dates, Shorts views, subscribers | Optional free key | Not run: no key |
| YouTube captions | Spoken text | `youtube-transcript-api` | **Refused by YouTube** from the build server |
| Google News RSS, Egypt | Injury headlines | RSS, no key | Working |
| BBC Sport, BBC Arabic Sport | Headlines | RSS, no key | Working |
| GDELT | News in many languages | Free API, no key | **Unreliable**: strict limits, 3 records collected |
| PubMed, Europe PMC | Papers and abstracts | Free APIs, no key | Working |
| Reddit | Questions, discussions | Public RSS, no key | **Not run live**: blocked in the build environment |

## Terms

- **YouTube.** Its terms restrict automated access outside the API. The keyless path reads public pages slowly and downloads no videos. The free key is the cleaner option.
- **Google Trends and autocomplete** have no official public API here. They can change or limit access at any time.
- **Reddit.** Only public feeds are read, slowly. Check Reddit's current data terms before any commercial use beyond your own research.
- **Papers.** Abstracts are stored for reading. Cite the paper, do not republish the abstract.

When a source refuses, the engine stops, records it and moves on. It uses no logins, cookies, CAPTCHA solving or rotating proxies.

## Projects reviewed

| Project | Decision |
|---|---|
| mvanhorn/last30days-skill (MIT) | Not used. Most of its sources need keys or browser cookies. The idea of ranking recent discussion by engagement is applied here in our own code |
| Kaizen-Step/trendspyg | That address does not exist. The maintained project is flack0x/trendspyg (MIT), and it is used |
| anarcyst/youtube-mcp-server (MIT) | Used only as an optional interactive MCP server. It needs the YouTube key |
| pytrends | Not used: no longer maintained |

Paid services: none.
