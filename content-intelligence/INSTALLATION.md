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

Checked against Google's documentation on 25 Dec 2026.

**Decide first.** A key switches the YouTube part to official data only. YouTube then allows no outlier ratios, no scoring and no storage past 30 days, so those points show as missing. [DATA_SOURCES](DATA_SOURCES.md) explains why and how to apply for permission, which is free. To go back, empty `YOUTUBE_API_KEY` in `.env`: your older research was only hidden.

1. Open console.cloud.google.com and create a project. Name it without "YouTube" or "YT", for example `Content Research`. No billing account is needed.
2. APIs & Services → Library → **YouTube Data API v3** → **Enable**. Do this before the key, or the next step does not list it.
3. APIs & Services → Credentials → **Create credentials** → **API key**.
4. Under API restrictions choose only **YouTube Data API v3** (Google requires a restriction). Leave the service account box empty and application restrictions on None. **Create**, then copy the key.
5. In `content-intelligence`:

```bash
./ci youtube key                 # paste the key; it stays invisible and goes into .env only
./ci youtube test                # must print OK four times
./ci youtube mine @yourhandle    # your own channel, public numbers
```

Limits: 100 searches a day, and separately 10,000 units a day for everything else. The engine stops at 90 and 9,000. `./ci youtube quota` shows today's use. No Google login is requested. If the key is refused or the quota is used up, the engine stops and says so. It never switches to another route.

`./ci youtube disconnect --delete-data` deletes everything read through the API from this computer. It does not change anything on YouTube.

## 4. Your Instagram account (free, read-only)

Checked against Meta's documentation on 25 Dec 2026. **Do this after YouTube works.**

Meta has two setups. Which one you get depends on the age of your Meta app, and the engine recognises both by the token:

| Your Meta app | Setup in the dashboard |
|---|---|
| New | **API setup with Unified login**. Meta no longer offers the older one to new apps |
| Made before late October 2026, already with Instagram login | **API setup with Instagram login** |

Both have a **Generate token** button. It needs no redirect address and no app secret, so this guide uses it. Meta requires HTTPS redirect addresses and does not say that `localhost` is accepted; developers report that it is refused. The engine therefore does not rely on it.

**New app**

1. Your Instagram account must be Business or Creator. You also need a business portfolio (business.facebook.com, free) that owns the account: Settings → Accounts → Instagram accounts → Add, then assign it to yourself.
2. developers.facebook.com → My Apps → **Create App** → use case **Manage messaging & content on Instagram** → choose your portfolio.
3. Use cases → Customize → **API setup with Unified login** → Create configuration → **Edit permissions**. Keep only `instagram_basic`. Remove publishing, comments and ads.

**Stop here if it will not let you remove `instagram_manage_messages`.** Meta's page describes it as required in the default configuration. We could not check this without an account. The engine never reads messages, but the token would be able to. Decide before you continue.

4. Generate access tokens → Add account (as Instagram Tester). Accept at instagram.com → Settings → Website permissions → Apps and websites → Tester invites.
5. **Generate token**, copy it once, then:

```bash
./ci instagram token       # paste it; it stays invisible
./ci instagram test
./ci instagram collect
```

If it asks for the account id, copy the number next to your account in that dashboard into `INSTAGRAM_ACCOUNT_ID` in `.env`.

**Older app:** API setup with Instagram login → Generate access tokens → add your account → Generate token, then the same three commands.

**Permissions, one step at a time**

| Step | New app | Older app | Command | Adds |
|---|---|---|---|---|
| 1 | `instagram_basic` | `instagram_business_basic` | `./ci instagram token` | Account, posts, likes, comment counts |
| 2 | `instagram_manage_insights` | `instagram_business_manage_insights` | `./ci instagram token --insights` | Reach, views, saves, shares, comparisons |
| Optional | `instagram_manage_comments` | `instagram_business_manage_comments` | `… --insights --comments` | Text of comments. Meta has no read-only version; this code only reads |

Add the permission in the dashboard and generate a new token before each step. The engine does not call anything you did not ask for.

The token is kept in `data/private/instagram_token.json`, readable by your user only. An older-app token lasts 60 days and the daily run renews it. A new-app token lasts as long as the dashboard says; the engine cannot renew it.

`./ci instagram disconnect` deletes the token. Add `--delete-data` to delete the stored numbers too. To withdraw access at Instagram: Settings → Website permissions → Apps and websites.

## 5. Claude Code

Open Claude Code at the **repository root**. It finds the skill in `.claude/skills/content-research/`. It also offers an optional Google Trends MCP server from `.mcp.json`, which needs [uv](https://docs.astral.sh/uv/). The skill works without it.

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
| Instagram: `permission missing` | Add the permission in the Meta dashboard, generate a new token, run `./ci instagram token` again |
| Instagram: `token is expired or was revoked` | Generate a new token, then `./ci instagram token`. A password change also ends a token |
| YouTube refuses requests (no key) | Wait a few hours |
| `Another run is active` after a crash | `rmdir logs/run.lock` (it also expires after 4 hours) |

Backup: `./ci backup`. The weekly script does it for you, into `data/backups/`. It never contains your own account data or YouTube API data. For that: `./ci backup --private`.
