# Implementation log

## Policy review before the first real connection, 25 Dec 2026

`research.db` was copied first (`data/backups/research_before_policy_review_20261225.db`). Its structure did not change.

| Found | Done |
|---|---|
| Outlier ratios, medians and scores used YouTube API data, which YouTube does not allow without approval | API data moved to its own file, outside the scoring. Raw values only |
| The 30-day limit was applied only while collecting, and numbers were copied into reports and evidence | Applied whenever the files are opened. API data never enters reports, evidence or backups |
| A refused key switched to reading public pages | Removed. With a key only the API is used |
| Meta closed Instagram Login to new apps | Unified Login added; the token shows which one applies |
| The guide assumed that Meta accepts a localhost redirect | Removed. A dashboard token needs no redirect |
| Insights was always requested and comments were always tried | Basic only by default. Each extra needs its own flag |
| `.env.bak`, `.env.local` and stray databases were not ignored by Git; crash output was not cleaned | Fixed and tested |
| The optional YouTube MCP server read captions outside the API | Removed from `.mcp.json` |

## Official YouTube and Instagram connections, 25 Dec 2026

The research engine was extended, not rebuilt. `research.db` was copied before its structure changed, and 10,543 stored videos kept their data and got a source label.

| Found | Done |
|---|---|
| The old API code counted a search as 100 units. Since June 2026 searches have their own limit of 100 a day | Two counters, both stored |
| A 3x ratio alone flagged channels whose views always swing | The spread of the channel now counts too: 286 flagged videos became 140 |
| YouTube forbids keeping key-only numbers beyond 30 days | Refresh and automatic deletion |
| Meta's "next page" address contains the token | Pages are followed by cursor instead |
| One unsupported Instagram metric makes the whole request fail | Each metric is then asked alone and the refused one is listed |

## First version

Built on 25 Dec 2026.

1. **Audit.** Checked the repository and each suggested project. Nothing existing was changed: `arabic-content-system/` is untouched, and no `.mcp.json` or `.claude/` existed before.
2. **Foundation.** SQLite schema, configuration, rate-limited HTTP client, run log.
3. **Collectors.** Search, news, science, YouTube, Reddit. Each was run live, except where [DATA_SOURCES](DATA_SOURCES.md) says otherwise.
4. **Analysis.** Trend classes, outliers, gaps, injury stories, score, confidence.
5. **Output.** Report, dashboard, Claude Code skill, daily and weekly scripts.
6. **Review on real data.** Main problems found and fixed:

| Problem | Fix |
|---|---|
| Google's newest weekly points created false rises | The last two points are ignored |
| Papers on jaw pain and NFL "running back" headlines counted as back-pain evidence | Paper titles must match the topic; exclusions added |
| YouTube returned machine-translated English titles for Arabic videos, so Arabic coverage was undercounted | Titles of Arabic channels are read from the Arabic page |
| The first version of that fix read «203 ألف» as 203 views | The bad rows were deleted, the runs marked as failed, the data collected again, and tests added. Analysis run 8 used the bad data: ignore it |
| `annotate` refused papers that were in the database but not in the top evidence list | It now checks the whole database |
| The repository is public and reports contain comments about health | Database and reports are ignored by git |
