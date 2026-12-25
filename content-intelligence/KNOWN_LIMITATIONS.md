# Known limitations

## Not covered
- **Instagram, TikTok, Facebook.** No free, permitted research access. This matters because your audience is on Instagram: YouTube and Google stand in for it.
- **Real search volumes.** Google Trends is a 0-100 index. Autocomplete shows wording, not how many people search.

## Not proven yet
- **Reddit** has never run live. The build environment blocks it. The parser is tested on a saved sample only.
- **YouTube captions** were refused from the build server's address. Until they work, content gaps come from titles and descriptions, and the content-gap points are cut by 30% for that.
- **YouTube Data API** code has not been run with a real key.
- **Week-over-week change** needs runs at least 5 days apart.
- **macOS, Windows and a real cron schedule** are untested.

## Read the numbers with care
- **Comments come from the videos that were sampled**, mostly the most viewed ones. They are examples, not a survey. Many are years old.
- **"Egyptian" is a guess** from dialect words and place names. It misses Egyptians who write formal Arabic.
- **Very large outlier ratios** (over 100x) usually mean a tiny channel. Look at the views as well.
- **Without the key**, dates are approximate and Shorts have no view counts.
- **Gap coverage is a keyword check.** 0% means "not seen in this sample".
- **Injury stories come from headlines.** Articles are not read. A story can include a few unrelated headlines.
- **Evidence level is study design**, not quality. Read the paper before you quote it.
- **Fit (1 to 5) is an opinion** set in `topics.yaml`. Change it if it is wrong.
- **Topic matching uses keywords**, so some items land in the wrong topic.

## Privacy
The database holds public comments, some about people's health, with links to them. Names are not stored; phones, emails and handles are removed. Git ignores the database and the reports. Keep it that way in a public repository, and do not show a commenter on screen without asking them.
