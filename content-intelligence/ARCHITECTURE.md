# Architecture

```
config/*.yaml ─► collectors ─► SQLite (data/research.db) ─► signals ─► scoring ─► report / dashboard
                                        ▲                                              │
                                        └── annotations ◄── Claude Code skill ◄────────┘
```

| File | Job |
|---|---|
| `config/topics.yaml` | 39 topics, 379 seed phrases (Egyptian, Arabic, English, Arabizi), matching rules, PubMed queries, fit |
| `config/aspects.yaml` | 14 kinds of question used to measure content gaps |
| `config/settings.yaml` | Limits, pauses, feeds, thresholds |
| `engine/collectors/` | One module per source family. Resumable, rate-limited, logs every run |
| `engine/collectors/youtube_api.py` | Official YouTube API. Own file with a 30-day limit; never read by the scoring |
| `engine/usage.py` | Daily count of API calls and the limits it stops at |
| `engine/safety.py` | Hides keys and tokens in every log line and error |
| `engine/instagram.py` | Your own account: token, renewal, read-only client, collection |
| `engine/accounts.py` | `data/private/accounts.db`: your history, comparisons, comment questions |
| `engine/text.py` | Arabic normalisation, dialect and Egypt signals, intent, spam, removal of phones, emails and handles |
| `engine/trends.py` | Trend classes |
| `engine/signals.py` | Outliers, gaps, injury stories, evidence |
| `engine/scoring.py` | Points, reasons and confidence |
| `engine/report.py` | Reports, and the check that every cited link is in the database |
| `dashboard/app.py` | Streamlit, 11 sections, listens on this computer only |

## Rules built into the code

- **Missing is not zero.** A component without data is shown as missing.
- **No invented links.** `annotate` rejects any URL that is not in the database.
- **Trends need history.** Google's two newest weekly points are ignored because they jump. Sparse series are "insufficient". News attention is "event", never a trend.
- **Outliers are relative.** A video is compared with videos of similar age and format on its own channel, with at least 5 of them. It must also stand clear of that channel's usual ups and downs.
- **One YouTube route at a time.** With a key only the official API is used; without one, public pages. The two are never mixed.
- **Three databases.** Public research, official YouTube data and your own accounts never share a file. Your own channel is removed from competitor lists.
- **Database changes are backed up first**, in `data/backups/`.
- **Papers must be about the topic.** Only papers whose title matches count as evidence.
- **No diagnosis.** If headlines disagree about an injury, the story is filed as general return to sport.
- **Blocked means stop.** The client never works around a login, CAPTCHA or block.

Times are stored in UTC and shown in Cairo time. Every analysis is kept, so later runs can be compared with earlier ones.

To add a topic, copy a block in `topics.yaml` and run `./ci sync`, or use `./ci investigate`.
