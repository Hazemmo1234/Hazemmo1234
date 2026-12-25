"""Paths, settings and topic library loading."""
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"
DATA = Path(os.environ.get("CI_DATA_DIR", ROOT / "data"))
REPORTS = Path(os.environ.get("CI_REPORTS_DIR", ROOT / "reports"))
DB_PATH = Path(os.environ.get("CI_DB", DATA / "research.db"))
TZ = "Africa/Cairo"


def load_env():
    """Read .env (KEY=value lines). Real environment variables win."""
    f = ROOT / ".env"
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip("\"'"))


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
