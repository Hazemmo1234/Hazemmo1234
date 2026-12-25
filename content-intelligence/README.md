# Content Intelligence Engine

A free research system that runs on your own computer. It answers one question for every idea:
**what is the evidence that this deserves a Reel?**

It collects search interest, audience questions, YouTube performance, injury news and research papers, with a focus on Egypt.
It stores them in SQLite, scores each topic out of 100 and explains every point. When a source fails, it says so and leaves the points empty.

## Use it

| I want to | Run |
|---|---|
| Install | `bash scripts/install.sh` |
| Do today's research | `./ci daily` |
| Get the weekly report | `./ci weekly` → `reports/weekly_DATE.md` |
| Open the dashboard | `./ci dashboard` → http://localhost:8501 |
| Research one subject | `./ci investigate "وجع الكوع"` |
| Follow a competitor | `./ci competitor @handle` |
| See which sources worked | `./ci health` |
| See my own Instagram or YouTube results | `./ci dashboard`, or `./ci instagram posts` and `./ci youtube posts` |
| Check the connections | `./ci youtube test`, `./ci youtube quota`, `./ci instagram status` |

In Claude Code, opened at the repository root:

`/content-research discover | egypt | rehab | youtube | competitors | controversies | weekly | investigate <topic>`

The engine collects and scores. Claude reads the result and writes the angles and hooks. Without Claude, those two sections stay marked "not written yet".

## The score

| Component | Points | Based on |
|---|---|---|
| Search demand | 20 | Google Trends in Egypt, relative to «وجع الظهر», plus autocomplete phrases |
| Trend momentum | 20 | Settled weeks against the weeks before and the same weeks last year, plus injury news |
| Engagement | 20 | Videos against their own channel's median (only without a YouTube key), plus discussions weighted by age |
| Content gap | 15 | What people ask against what sampled Arabic videos cover |
| Audience relevance | 15 | Fit with your field, Egyptian signals |
| Science or story | 10 | Papers about the topic, current injury stories |

With a YouTube API key, YouTube's rules keep its data out of the score: see [DATA_SOURCES](DATA_SOURCES.md).

Missing data earns nothing and is shown as missing. Confidence (HIGH, MEDIUM, LOW) is separate from the score.
A high score with LOW confidence means "promising, check it first".

## Read next

[INSTALLATION](INSTALLATION.md) · [ARCHITECTURE](ARCHITECTURE.md) · [DATA_SOURCES](DATA_SOURCES.md) · [KNOWN_LIMITATIONS](KNOWN_LIMITATIONS.md) · [TEST_REPORT](TEST_REPORT.md) · [IMPLEMENTATION_LOG](IMPLEMENTATION_LOG.md)
