# Known limitations

## Not covered
- **Other people's Instagram.** The connection covers your own account only. Business Discovery could add public competitor numbers, but needs another login: see [DATA_SOURCES](DATA_SOURCES.md).
- **TikTok and Facebook.** No free, permitted research access.
- **YouTube watch time, retention and traffic sources**, even for your own channel. They need a Google login, which is not requested.
- **Real search volumes.** Google Trends is a 0-100 index. Autocomplete shows wording, not how many people search.

## Not proven yet
- **Reddit** has never run live. The build environment blocks it. The parser is tested on a saved sample only.
- **YouTube captions** were refused from the build server's address. Until they work, content gaps come from titles and descriptions, and the content-gap points are cut by 30% for that.
- **YouTube Data API** and **Instagram** have not run with your real accounts yet. Until `./ci youtube test` and `./ci instagram test` pass, treat both as unfinished.
- **Removing the messages permission in Meta's new setup.** Meta's page calls it required in the default configuration. Check it on the screen before you generate a token.
- **`./ci instagram login`** (redirect flow) is untested with Meta. Use `./ci instagram token`.
- **Week-over-week change** needs runs at least 5 days apart.
- **macOS, Windows and a real cron schedule** are untested.

## With a YouTube API key
- **No outliers, no content gap and no YouTube comments in the score.** About 40 of the 100 points show as missing and confidence is usually LOW. This is YouTube's rule, not a fault. See [DATA_SOURCES](DATA_SOURCES.md).
- **YouTube data disappears after 30 days** unless a run refreshes it.
- **Captions** of other people's videos are not available from the API.

## Read the numbers with care
- **Comments come from the videos that were sampled**, mostly the most viewed ones. They are examples, not a survey. Many are years old.
- **"Egyptian" is a guess** from dialect words and place names. It misses Egyptians who write formal Arabic.
- **Very large outlier ratios** (over 100x) usually mean a tiny channel. Look at the views as well.
- **Without a YouTube key**, dates are approximate and Shorts have no view counts.
- **Gap coverage is a keyword check.** 0% means "not seen in this sample".
- **Injury stories come from headlines.** Articles are not read. A story can include a few unrelated headlines.
- **Evidence level is study design**, not quality. Read the paper before you quote it.
- **Fit (1 to 5) is an opinion** set in `topics.yaml`. Change it if it is wrong.
- **Topic matching uses keywords**, so some items land in the wrong topic.

- **"Weak baseline"** outliers rest on fewer than 15 videos or a very small channel.
- **YouTube views changed meaning in 2026**: counted from the first frame since 27 August, and shared viewing included since 16 November. Older and newer videos are not strictly comparable.

## Your own accounts
- **Instagram insights can be 48 hours late** and go back two years at most. Posts from before the account became professional have none.
- **Missing means missing.** A metric Instagram does not return stays empty, and the dashboard lists it.
- **"What stood out" is not a cause.** More saves than usual came with a strong post. They do not prove why it was strong.
- **Posts with fewer than 5 comparable posts** get no comparison.
- **Your YouTube history is limited to 30 days** and your videos are not rated, by YouTube's rules for data read with a key.
- **Instagram comparisons need the insights permission.** With the basic one you get likes and comment counts only.
- **Collaboration posts** owned by the other account do not give their comments.
- **Stories** are not collected.

## Privacy
Your own numbers, comments and Instagram token are in `data/private/`, apart from the research. They never enter reports or research backups. Usernames of commenters are not stored. The token file is not encrypted: anyone who can open your user account on this computer can read it.


The database holds public comments, some about people's health, with links to them. Names are not stored; phones, emails and handles are removed. Git ignores the database and the reports. Keep it that way in a public repository, and do not show a commenter on screen without asking them.
