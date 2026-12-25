# Installation

Needs Python 3.11 or newer and about 1 GB of disk. No account, card or paid key. Tested on Ubuntu 24.04 with Python 3.13. The scripts are written for macOS too but have not been run there. On Windows, use WSL.

## 1. Install

```bash
cd content-intelligence
bash scripts/install.sh
```

Everything goes into `.venv` inside this folder.

**To start with the research already collected**, put the `research_*.db.gz` file you were sent into `data/seed/` before you run the installer. To add it later, move `data/research.db` away and run `./ci restore data/seed/FILE.db.gz`.

## 2. First run

```bash
./ci daily       # 15 to 40 minutes from empty, a few minutes when most data is fresh
./ci dashboard
```

You can stop it with Ctrl+C and run it again. It continues where it stopped.

## 3. YouTube API key (free)

Without a key, the engine reads YouTube's public pages through yt-dlp. The API is the route YouTube's terms prefer, and it adds exact dates, Shorts views and subscriber counts.

1. Open console.cloud.google.com and create a project. No billing account is needed.
2. APIs & Services → Library → **YouTube Data API v3** → Enable.
3. APIs & Services → Credentials → Create credentials → **API key**.
4. Open the key → API restrictions → Restrict key → choose only **YouTube Data API v3** → Save. Leave application restrictions on None.
5. In `content-intelligence`: `cp .env.example .env`, then open `.env` in a text editor and fill in `YOUTUBE_API_KEY` and `YOUTUBE_CHANNEL`.
6. Test, then collect:

```bash
./ci youtube test     # one search and four other calls
./ci youtube mine     # your own channel, public numbers
./ci youtube quota    # what was used today
```

Limits since 1 June 2026: 100 searches a day, and separately 10,000 units a day for everything else. The engine stops at 90 and 9,000. It asks for no Google login.

If the key is refused, that run uses the old collector and labels its records "Fallback, no key". If the daily quota is used up, it waits for the next day.

## 4. Your Instagram account (free, read-only)

Uses Meta's Instagram API with Instagram Login. Your account must be Business or Creator, and public while you connect it. No Facebook Page, App Review or Business Verification is needed for your own account.

**Create the app**

1. developers.facebook.com → log in → My Apps → **Create App**. If it asks for a use case, choose Other, then type **Business**.
2. In the app dashboard, add the product **Instagram** → **API setup with Instagram login**.
3. Add your account when it asks for one. If it asks for a role, add it as Instagram Tester, then accept in Instagram → Settings → Website permissions → Apps and websites → Tester invites.
4. In **Set up Instagram business login**, set the redirect address to `https://localhost:8765/callback`.
5. In the business login settings, copy the **Instagram app ID** and **Instagram app secret** into `.env`. They are different from the Meta app ID at the top of the page.

Meta moves these menus around. If a name differs, look for "API setup with Instagram login".

**Connect**

```bash
./ci instagram login             # or: login --comments
./ci instagram test
./ci instagram collect
```

`login` opens Instagram's own page. After you approve, the browser shows a page that cannot load. That is expected: copy its full address and paste it in the terminal, where it stays invisible.

| Permission | Asked | For |
|---|---|---|
| `instagram_business_basic` | Always | Account, posts, likes, comment counts |
| `instagram_business_manage_insights` | Always | Reach, views, saves, shares, watch time |
| `instagram_business_manage_comments` | Only with `--comments` | The text of comments. Meta has no read-only version: it also allows replying and deleting. This code only reads |

Messages and publishing are never requested.

**If Meta refuses the localhost address**, use an HTTPS address you own, in the dashboard and in `INSTAGRAM_REDIRECT_URI`. Or press **Generate token** in the dashboard and run `./ci instagram token`. That button decides the permissions itself, so untick messages and publishing if it offers them.

The token is kept in `data/private/instagram_token.json`, readable by your user only. It lasts 60 days and the daily run renews it. If nothing runs for 60 days, log in again.

`./ci instagram disconnect` deletes the token. Add `--delete-data` to delete the stored numbers too. To withdraw access at Instagram: Settings → Website permissions → Apps and websites.

## 5. Claude Code

Open Claude Code at the **repository root**. It finds the skill in `.claude/skills/content-research/`. It also offers two optional MCP servers from `.mcp.json` (Google Trends, YouTube), which need [uv](https://docs.astral.sh/uv/). The skill works without them.

## 6. Automatic runs

```bash
bash scripts/schedule.sh             # prints the lines, changes nothing
bash scripts/schedule.sh --install   # adds them to cron: daily 06:37, weekly Friday 07:12
```

The computer must be awake. `WITH_CLAUDE=1 bash scripts/weekly.sh` also has Claude write the angles, which uses your own Claude plan.

## Problems

| You see | Do |
|---|---|
| `Not installed yet` | `bash scripts/install.sh` |
| Reddit or GDELT failed | See `./ci health`. Try later. The rest of the run is unaffected |
| `not enabled in its Google Cloud project` | Step 3.2, then wait a few minutes |
| Instagram: `permission missing` | `./ci instagram login` again and approve both permissions |
| Instagram: `token is expired or was revoked` | `./ci instagram login`. A password change also ends a token |
| YouTube refuses requests | Wait a few hours, or add the free key |
| `Another run is active` after a crash | `rmdir logs/run.lock` (it also expires after 4 hours) |

Backup: `./ci backup`. The weekly script does it for you, into `data/backups/`. It never contains your own account data. For that: `./ci backup --private`.
