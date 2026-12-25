# Data sources

All free. Status is from the build on 25 Dec 2026. `./ci health` shows the status on your computer.

| Source | Gives | Access | Status |
|---|---|---|---|
| Google Trends, Egypt | 5-year weekly interest, web and YouTube, related searches | `trendspyg`, no key | Working |
| Google Trending Now, Egypt | What Egypt searches today | `trendspyg`, no key | Working |
| Google and YouTube autocomplete | The words people type | Public suggest address, no key | Working |
| YouTube public pages | Search results, channel lists, views | `yt-dlp`, no key | Working |
| YouTube comments | Audience questions | `yt-dlp`, no key | Working |
| YouTube Data API v3 | Exact dates, Shorts views, subscribers | Free key | **Waiting for a real key.** A wrong key was checked live |
| Instagram, your own account | Account, posts, insights, optional comments | Unified Login or Instagram Login, v27.0 | **Waiting for your authorization** |
| YouTube captions | Spoken text | `youtube-transcript-api` | **Refused by YouTube** from the build server |
| Google News RSS, Egypt | Injury headlines | RSS, no key | Working |
| BBC Sport, BBC Arabic Sport | Headlines | RSS, no key | Working |
| GDELT | News in many languages | Free API, no key | **Unreliable**: strict limits, 3 records collected |
| PubMed, Europe PMC | Papers and abstracts | Free APIs, no key | Working |
| Reddit | Questions, discussions | Public RSS, no key | **Not run live**: blocked in the build environment |

## Terms

- **YouTube API.** See the next section.
- **YouTube public pages.** Used only while no key is set. YouTube's terms restrict automated access outside the API, so this route conflicts with them even though it is slow and downloads no videos. Taking outlier ratios from public pages does not make them allowed. Use it knowing that.
- **Google Trends and autocomplete** have no official public API here. They can change or limit access at any time.
- **Reddit.** Only public feeds are read, slowly. Check Reddit's current data terms before any commercial use beyond your own research.
- **Papers.** Abstracts are stored for reading. Cite the paper, do not republish the abstract.

When a source refuses, the engine stops, records it and moves on. It uses no logins, cookies, CAPTCHA solving or rotating proxies.

## YouTube's Developer Policies and what the code does

Policies of 6 Nov 2026, compliance guide and derived-metrics page of 14 Sep 2026.

| Rule | In the code |
|---|---|
| III.E.4: data read with a key alone is kept 30 days at most | Separate file, `data/youtube_api.db`. Old rows are deleted whenever any command or the dashboard opens it. Never in reports or backups |
| III.E.4.h: no new or derived metrics from API data | No outlier ratio, channel median, views per day, engagement rate or score. YouTube's own values, sorted. Your own channel too |
| III.E.6, III.I.14: no scraped data, only the API | With a key, public pages, captions and YouTube autocomplete are off, and older rows from them are hidden |
| Show the source; separate your own figures | "Source: YouTube", links and dates in the dashboard; a note that scores are this tool's own |
| Delete on request | `./ci youtube disconnect --delete-data` |

**Getting outliers back, officially and free.** YouTube accepts requests through its [audit and quota form](https://support.google.com/youtube/contact/yt_api_form): use case Analytics & Reporting, default quota, tick the derived-metrics acknowledgement. Its staff have said that internal tools may apply. It asks for a public page about the tool, a privacy policy and a screen recording of real API calls, so it comes after the key works. If YouTube agrees, clearly labelled ratios are allowed and statistics may be kept for 36 months. The engine has no switch for this yet; it would be added after the approval.

## Instagram: what the official routes allow

Checked in Meta's documentation on 25 Dec 2026.

| Route | Other accounts? | Needs | Used here |
|---|---|---|---|
| Instagram Login | No. Only the account that logs in | Professional account, and a Meta app from before late October 2026 | **Yes, for older apps** |
| Unified Login | Your own account | Professional account in a business portfolio | **Yes, for new apps**, own account only |
| Business Discovery | Yes, other Business and Creator accounts: followers, post count, and per post likes, comments and, for some posts, views. No reach, saves or shares. No personal or age-restricted accounts | Facebook Login with a linked Facebook Page, or Unified Login with a business portfolio. `instagram_basic`, `instagram_manage_insights`, with a Page also `pages_read_engagement` | No |
| Hashtag Search | Public posts under a hashtag, without who posted them. 30 hashtags per 7 days | The same login, plus App Review for Instagram Public Content Access | No |

Business Discovery is the only official way to get Instagram competitor numbers. It is not built here: this engine reads your own account only.

## Projects reviewed

| Project | Decision |
|---|---|
| mvanhorn/last30days-skill (MIT) | Not used. Most of its sources need keys or browser cookies. The idea of ranking recent discussion by engagement is applied here in our own code |
| Kaizen-Step/trendspyg | That address does not exist. The maintained project is flack0x/trendspyg (MIT), and it is used |
| anarcyst/youtube-mcp-server (MIT) | Removed. It reads captions outside the official API and has no 30-day limit |
| pytrends | Not used: no longer maintained |

Paid services: none.
