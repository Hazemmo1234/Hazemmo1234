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

## 3. Recommended: free YouTube key

Without a key, the engine reads YouTube's public pages through yt-dlp. YouTube's terms prefer the official API, and the API also gives exact dates, Shorts views and subscriber counts.

1. Open console.cloud.google.com and create a project.
2. Enable **YouTube Data API v3**.
3. Credentials → Create credentials → API key. No billing account is needed.
4. `cp .env.example .env` and paste the key there. Git ignores `.env`.

The free quota is 10,000 units a day. This path is written and unit-tested, but has not been run with a real key.

## 4. Claude Code

Open Claude Code at the **repository root**. It finds the skill in `.claude/skills/content-research/`. It also offers two optional MCP servers from `.mcp.json` (Google Trends, YouTube), which need [uv](https://docs.astral.sh/uv/). The skill works without them.

## 5. Automatic runs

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
| YouTube refuses requests | Wait a few hours, or add the free key |
| `Another run is active` after a crash | `rmdir logs/run.lock` (it also expires after 4 hours) |

Backup: `./ci backup`. The weekly script does it for you, into `data/backups/`.
