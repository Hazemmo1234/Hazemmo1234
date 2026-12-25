# Data sources

All free. Status is from the build on 25 Dec 2026. `./ci health` shows the status on your computer.

| Source | Gives | Access | Status |
|---|---|---|---|
| Google Trends, Egypt | 5-year weekly interest, web and YouTube, related searches | `trendspyg`, no key | Working |
| Google Trending Now, Egypt | What Egypt searches today | `trendspyg`, no key | Working |
| Google and YouTube autocomplete | The words people type | Public suggest address, no key | Working |
| YouTube public pages | Search results, channel lists, views | `yt-dlp`, no key | Working |
| YouTube comments | Audience questions | `yt-dlp`, no key | Working |
| YouTube Data API v3 | Exact dates, Shorts views, subscribers | Free key | **Waiting for a real key.** Error handling checked live with a wrong key |
| Instagram, your own account | Account, posts, insights, optional comments | Instagram API with Instagram Login, v27.0 | **Waiting for your authorization** |
| YouTube captions | Spoken text | `youtube-transcript-api` | **Refused by YouTube** from the build server |
| Google News RSS, Egypt | Injury headlines | RSS, no key | Working |
| BBC Sport, BBC Arabic Sport | Headlines | RSS, no key | Working |
| GDELT | News in many languages | Free API, no key | **Unreliable**: strict limits, 3 records collected |
| PubMed, Europe PMC | Papers and abstracts | Free APIs, no key | Working |
| Reddit | Questions, discussions | Public RSS, no key | **Not run live**: blocked in the build environment |

## Terms

- **YouTube API.** Two rules matter here. Numbers read with a key alone may be kept for 30 days, so the engine refreshes them and deletes what is older. And the policy says API data may not be used to create new metrics unless YouTube has approved it. **The outlier ratio is such a metric**, even in a private tool. It is labelled as calculated here, not by YouTube. If you ever publish or sell this tool, apply for YouTube's "additional policies for derived metrics" first.
- **YouTube public pages.** YouTube's terms restrict automated access outside the API. The keyless path reads public pages slowly and downloads no videos. The free key is the cleaner option.
- **Google Trends and autocomplete** have no official public API here. They can change or limit access at any time.
- **Reddit.** Only public feeds are read, slowly. Check Reddit's current data terms before any commercial use beyond your own research.
- **Papers.** Abstracts are stored for reading. Cite the paper, do not republish the abstract.

When a source refuses, the engine stops, records it and moves on. It uses no logins, cookies, CAPTCHA solving or rotating proxies.

## Instagram: what the official routes allow

Checked in Meta's documentation on 25 Dec 2026.

| Route | Other accounts? | Needs | Used here |
|---|---|---|---|
| Instagram Login | No. Only the account that logs in | Professional account | **Yes** |
| Business Discovery | Yes, other Business and Creator accounts: followers, post count, and per post likes, comments and, for some posts, views. No reach, saves or shares. No personal or age-restricted accounts | Facebook Login with a linked Facebook Page, or Unified Login with a business portfolio. `instagram_basic`, `instagram_manage_insights`, with a Page also `pages_read_engagement` | No |
| Hashtag Search | Public posts under a hashtag, without who posted them. 30 hashtags per 7 days | The same login, plus App Review for Instagram Public Content Access | No |

Business Discovery is the only official way to get Instagram competitor numbers. It does not work with the login used here and would be a second, separate connection. Meta now recommends Unified Login for new integrations, but its default setup also asks for messages and publishing, which this project must not have.

## Projects reviewed

| Project | Decision |
|---|---|
| mvanhorn/last30days-skill (MIT) | Not used. Most of its sources need keys or browser cookies. The idea of ranking recent discussion by engagement is applied here in our own code |
| Kaizen-Step/trendspyg | That address does not exist. The maintained project is flack0x/trendspyg (MIT), and it is used |
| anarcyst/youtube-mcp-server (MIT) | Used only as an optional interactive MCP server. It needs the YouTube key |
| pytrends | Not used: no longer maintained |

Paid services: none.
