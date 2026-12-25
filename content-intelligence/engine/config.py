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
    for k, v in os.environ.items():         # any key or secret, also one this tool does not use
        if k.startswith(("YOUTUBE_", "INSTAGRAM_", "META_", "GOOGLE_", "FACEBOOK_")) and k.endswith(("_KEY", "_SECRET", "_TOKEN")):
            safety.register(v)


def save_env(key, value):
    """Write one line of .env, keeping the rest. The file is readable by your user only."""
    f = ROOT / ".env"
    old = f if f.exists() else ROOT / ".env.example"
    lines = old.read_text(encoding="utf-8").splitlines() if old.exists() else []
    hit = [i for i, x in enumerate(lines) if x.split("=", 1)[0].strip() == key]
    for i in hit or [len(lines)]:
        lines[i:i + 1] = [f"{key}={value}"]
    tmp = f.with_name(".env.tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as h:
        h.write("\n".join(lines) + "\n")
    os.replace(tmp, f)
    os.environ[key] = value
    if key.endswith(("_KEY", "_SECRET", "_TOKEN")):
        safety.register(value)


def once(k):
    """Tablets can paste the same text two or more times. Keep one copy."""
    return next((k[:n] for n in range(30, len(k) // 2 + 1) if len(k) % n == 0 and k == k[:n] * (len(k) // n)), k)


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
