"""Paths, settings and topic library loading."""
import os
from pathlib import Path

import yaml

from . import safety

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = Path(os.environ.get("CI_DATA_DIR", ROOT / "data"))
PRIVATE = DATA / "private"      # own-account data and tokens; never committed, never in research.db
REPORTS = Path(os.environ.get("CI_REPORTS_DIR", ROOT / "reports"))
DB_PATH = Path(os.environ.get("CI_DB", DATA / "research.db"))
TZ = "Africa/Cairo"


def load_env():
    """Read .env (KEY=value lines). Real environment variables win."""
    f = ROOT / ".env"
    if f.exists():
        if os.name == "posix" and f.stat().st_mode & 0o077:
            f.chmod(0o600)          # it holds keys: readable by your user only
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("\"'"))
    for k in ("YOUTUBE_API_KEY", "INSTAGRAM_APP_SECRET"):
        safety.register(os.environ.get(k))


def _yaml(name):
    p = CONFIG / name
    return (yaml.safe_load(p.read_text(encoding="utf-8")) or {}) if p.exists() else {}


def settings():
    return _yaml("settings.yaml")


def topics():
    """Library topics plus topics added through `investigate`."""
    base = _yaml("topics.yaml")
    user = _yaml("topics_user.yaml")
    seen, out = set(), []
    for t in (user.get("topics") or []) + (base.get("topics") or []):
        if t["id"] not in seen:
            seen.add(t["id"])
            out.append(t)
    return out, base.get("groups", {})


load_env()
