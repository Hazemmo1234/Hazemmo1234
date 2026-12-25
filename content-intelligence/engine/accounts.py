"""Your own accounts: private database, history and comparisons with your own past posts.

Kept in data/private/accounts.db, apart from the public research in research.db. Nothing here is used as competitor data,
and nothing from research.db is used here. A metric the platform did not return has no row. It is never written as 0.
"""
import logging
import os
import re
import sqlite3
from collections import Counter, defaultdict
from statistics import median

from . import config, safety
from .http import SourceError
from .text import normalize
from .timeutil import age_days, days_ago, iso, parse, utcnow

log = logging.getLogger("ci")
VERSION = 1
SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY, platform TEXT NOT NULL, external_id TEXT NOT NULL, username TEXT, name TEXT, account_type TEXT, url TEXT,
  first_seen TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(platform, external_id));
CREATE TABLE IF NOT EXISTS account_snapshots(account_id INTEGER NOT NULL REFERENCES accounts(id), taken_at TEXT NOT NULL, metric TEXT NOT NULL, value REAL NOT NULL, source TEXT NOT NULL,
  PRIMARY KEY(account_id, taken_at, metric));
CREATE TABLE IF NOT EXISTS account_days(account_id INTEGER NOT NULL REFERENCES accounts(id), day TEXT NOT NULL, metric TEXT NOT NULL, value REAL NOT NULL, fetched_at TEXT NOT NULL,
  PRIMARY KEY(account_id, day, metric));
CREATE TABLE IF NOT EXISTS media(id INTEGER PRIMARY KEY, account_id INTEGER NOT NULL REFERENCES accounts(id), external_id TEXT NOT NULL, url TEXT, title TEXT, kind TEXT NOT NULL, published_at TEXT,
  duration_s INTEGER, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, metrics_at TEXT, comments_at TEXT, UNIQUE(account_id, external_id));
CREATE TABLE IF NOT EXISTS media_snapshots(media_id INTEGER NOT NULL REFERENCES media(id), taken_at TEXT NOT NULL, metric TEXT NOT NULL, value REAL NOT NULL, source TEXT NOT NULL,
  PRIMARY KEY(media_id, metric, taken_at));
CREATE TABLE IF NOT EXISTS comments(media_id INTEGER NOT NULL REFERENCES media(id), comment_hash TEXT NOT NULL, text TEXT NOT NULL, is_question INTEGER NOT NULL, likes INTEGER, published_at TEXT,
  last_seen TEXT NOT NULL, PRIMARY KEY(media_id, comment_hash));
CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, platform TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, status TEXT, detail TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS notes(platform TEXT NOT NULL, item TEXT NOT NULL, status TEXT NOT NULL, message TEXT, at TEXT NOT NULL, PRIMARY KEY(platform, item));
CREATE VIEW IF NOT EXISTS media_latest AS SELECT media_id, metric, value, taken_at, source FROM (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY media_id, metric ORDER BY taken_at DESC) rn FROM media_snapshots) WHERE rn=1;
"""


def private_dir():
    d = config.PRIVATE
    d.mkdir(parents=True, exist_ok=True)
    os.chmod(d, 0o700)
    return d


def db_path():
    return config.PRIVATE / "accounts.db"


def connect():
    p = private_dir() / "accounts.db"
    if not p.exists():
        os.close(os.open(p, os.O_CREAT | os.O_WRONLY, 0o600))
    con = sqlite3.connect(p, timeout=30)
    con.row_factory = sqlite3.Row
    old = con.execute("PRAGMA user_version").fetchone()[0]
    if 0 < old < VERSION:
        backup(con, p.with_name(f"accounts_before_v{VERSION}_{utcnow().replace(':', '')}.db"))
    con.executescript(SCHEMA)
    con.execute(f"PRAGMA user_version={max(old, VERSION)}")
    purge_youtube(con)
    con.commit()
    return con


def purge_youtube(con, days=30):
    """YouTube's policy III.E.4.d: data read with a key alone (no Google login) is kept for 30 days at most. Checked every time the file is opened."""
    old = days_ago(days) if days else "9999"
    for t in ("media_snapshots", "account_snapshots"):
        con.execute(f"DELETE FROM {t} WHERE source='youtube_api' AND taken_at<?", (old,))
    gone = "SELECT m.id FROM media m JOIN accounts a ON a.id=m.account_id WHERE a.platform='youtube' AND m.last_seen<? AND NOT EXISTS(SELECT 1 FROM media_snapshots s WHERE s.media_id=m.id AND s.source!='youtube_api')"
    con.execute(f"DELETE FROM media WHERE id IN ({gone})", (old,))
    con.execute("UPDATE accounts SET name=NULL WHERE platform='youtube' AND updated_at<?", (old,))


def backup(con, dest=None):
    dest = dest or private_dir() / f"accounts_backup_{utcnow()[:10]}.db"
    os.close(os.open(dest, os.O_CREAT | os.O_WRONLY, 0o600))
    out = sqlite3.connect(dest)
    con.backup(out)
    purge_youtube(out, 0)       # YouTube's numbers can be read again, and a backup must not keep them past 30 days
    out.commit()
    out.close()
    return dest


def delete_data(platform):
    """Delete everything stored about one of your own accounts on this computer."""
    con = connect()
    ids = "(SELECT id FROM accounts WHERE platform=?)"
    with con:
        for t in ("media_snapshots", "comments"):
            con.execute(f"DELETE FROM {t} WHERE media_id IN (SELECT id FROM media WHERE account_id IN {ids})", (platform,))
        for t in ("media", "account_snapshots", "account_days"):
            con.execute(f"DELETE FROM {t} WHERE account_id IN {ids}", (platform,))
        for t in ("accounts", "runs", "notes"):
            con.execute(f"DELETE FROM {t} WHERE platform=?", (platform,))
    con.execute("VACUUM")
    con.close()


# --- writing ----------------------------------------------------------------
def save_account(con, platform, ext, username=None, name=None, account_type=None, url=None):
    t = utcnow()
    con.execute("INSERT INTO accounts(platform,external_id,username,name,account_type,url,first_seen,updated_at) VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(platform,external_id) DO UPDATE SET "
                "username=IFNULL(excluded.username,username),name=IFNULL(excluded.name,name),account_type=IFNULL(excluded.account_type,account_type),url=IFNULL(excluded.url,url),updated_at=excluded.updated_at",
                (platform, str(ext), username, name, account_type, url, t, t))
    return con.execute("SELECT id FROM accounts WHERE platform=? AND external_id=?", (platform, str(ext))).fetchone()[0]


def _numbers(metrics):
    return {k: v for k, v in metrics.items() if isinstance(v, (int, float)) and not isinstance(v, bool)}


def save_account_metrics(con, aid, metrics, source):
    t = utcnow()
    con.executemany("INSERT OR REPLACE INTO account_snapshots VALUES(?,?,?,?,?)", [(aid, t, k, v, source) for k, v in _numbers(metrics).items()])


def save_media(con, aid, ext, kind, url=None, title=None, published=None, duration=None):
    t = utcnow()
    con.execute("INSERT INTO media(account_id,external_id,url,title,kind,published_at,duration_s,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(account_id,external_id) DO UPDATE SET "
                "url=IFNULL(excluded.url,url),title=IFNULL(excluded.title,title),kind=excluded.kind,published_at=IFNULL(excluded.published_at,published_at),duration_s=IFNULL(excluded.duration_s,duration_s),last_seen=excluded.last_seen",
                (aid, str(ext), url, title, kind, iso(parse(published)), duration, t, t))
    return con.execute("SELECT id FROM media WHERE account_id=? AND external_id=?", (aid, str(ext))).fetchone()[0]


def save_media_metrics(con, mid, metrics, source):
    t = utcnow()
    con.executemany("INSERT OR REPLACE INTO media_snapshots VALUES(?,?,?,?,?)", [(mid, t, k, v, source) for k, v in _numbers(metrics).items()])
    con.execute("UPDATE media SET metrics_at=? WHERE id=?", (t, mid))


def note(con, platform, item, status, message=None):
    con.execute("INSERT OR REPLACE INTO notes VALUES(?,?,?,?,?)", (platform, item, status, safety.scrub(message)[:300] if message else None, utcnow()))


class OwnRun:
    """Records one collection of your own account. The status is 'ok' only if data really came back."""

    def __init__(self, con, platform):
        self.con, self.platform, self.detail, self.problems, self.status = con, platform, Counter(), [], None

    def __enter__(self):
        self.id = self.con.execute("INSERT INTO runs(platform,started_at) VALUES(?,?)", (self.platform, utcnow())).lastrowid
        self.con.commit()
        return self

    def problem(self, msg):
        m = safety.scrub(msg)
        if m not in self.problems:
            self.problems.append(m)
            log.warning("own %s | %s", self.platform, m)

    def __exit__(self, et, ev, tb):
        if et:
            self.con.rollback()
            if not issubclass(et, Exception):
                self.problem("stopped before it finished")
            else:
                self.problem(ev if issubclass(et, SourceError) else f"{et.__name__}: {ev}")
        self.status = "failed" if et or not sum(self.detail.values()) else "partial" if self.problems else "ok"
        text = ", ".join(f"{v} {k}" for k, v in self.detail.items() if v)
        self.con.execute("UPDATE runs SET finished_at=?,status=?,detail=?,error=? WHERE id=?", (utcnow(), self.status, text, "; ".join(self.problems[:4]) or None, self.id))
        self.con.commit()
        log.info("own %s: %s | %s", self.platform, self.status, text or "nothing stored")
        return bool(et) and issubclass(et, SourceError)


# --- own YouTube channel (public statistics only, no OAuth) ------------------
def own_youtube_id():
    """Channel id of your own channel, or None. Never creates the private database."""
    ref = os.environ.get("YOUTUBE_CHANNEL", "")
    m = re.search(r"UC[\w-]{22}", ref)
    if m:
        return m.group(0)
    if not ref or not db_path().exists():
        return None
    con = connect()
    r = con.execute("SELECT external_id FROM accounts WHERE platform='youtube' ORDER BY updated_at DESC LIMIT 1").fetchone()
    con.close()
    return r[0] if r else None


def collect_youtube():
    from .collectors import youtube, youtube_api
    ref = os.environ.get("YOUTUBE_CHANNEL")
    if not ref:
        return "not set up"
    con = connect()
    b = youtube_api.backend() if youtube_api.active() else youtube.KeylessBackend(config.settings()["region"])
    with OwnRun(con, "youtube") as run:
        ext, title = b.find_channel(ref)
        info, vids = b.channel(ext, 200)
        aid = save_account(con, "youtube", ext, ref if ref.startswith("@") else None, info.get("title") or title, None, f"https://www.youtube.com/channel/{ext}")
        save_account_metrics(con, aid, {"followers": info.get("subscribers"), "views_total": info.get("views"), "media_count": info.get("videos")}, b.name)
        for v in vids:
            mid = save_media(con, aid, v["id"], "short" if v.get("duration") and v["duration"] <= 180 else "video", f"https://www.youtube.com/watch?v={v['id']}", v.get("title"),
                             v.get("published") if v.get("precision") != "approximate" else None, v.get("duration"))
            save_media_metrics(con, mid, {k: v.get(k) for k in ("views", "likes", "comments")}, b.name)
            run.detail["videos"] += 1
        run.detail["channel"] += 1
    con.close()
    return run.status


def daily():
    """Own accounts that are set up. Failures never stop the research run."""
    from . import instagram
    out = {}
    for name, fn in (("my youtube", collect_youtube), ("my instagram", instagram.collect)):
        try:
            out[name] = fn()
        except Exception as e:  # noqa: BLE001
            log.error("%s: %s", name, safety.scrub(f"{type(e).__name__}: {e}"))
            out[name] = "failed"
    return out


# --- reading ----------------------------------------------------------------
def account(con, platform):
    return con.execute("SELECT * FROM accounts WHERE platform=? ORDER BY updated_at DESC LIMIT 1", (platform,)).fetchone()


def posts(con, platform):
    """Every post with its latest metrics, compared with your own posts of the same format and similar age."""
    a = account(con, platform)
    if not a:
        return []
    cfg = config.settings()["performance"]
    vals = defaultdict(dict)
    for r in con.execute("SELECT l.* FROM media_latest l JOIN media m ON m.id=l.media_id WHERE m.account_id=?", (a["id"],)):
        vals[r["media_id"]][r["metric"]] = r["value"]
    out = []
    for m in con.execute("SELECT * FROM media WHERE account_id=? ORDER BY published_at DESC", (a["id"],)):
        v = vals[m["id"]]
        reach = v.get("reach")
        rate = lambda k: v[k] / reach if reach and v.get(k) is not None else None  # noqa: E731,B023
        out.append({**dict(m), "metrics": v, "age": age_days(m["published_at"]), "save_rate": rate("saved"), "share_rate": rate("shares"), "comment_rate": rate("comments")})
    from .collectors import youtube_api
    api = platform == "youtube" and (youtube_api.active() or con.execute("SELECT 1 FROM media_snapshots WHERE source='youtube_api' LIMIT 1").fetchone())
    for p in out:
        views, age = p["metrics"].get("views"), p["age"]
        p.update(ratio=None, baseline=None, baseline_n=0, verdict=None, why=[])
        if api:
            p["verdict"] = "not calculated (YouTube's API rules)"
        elif views is None:
            p["verdict"] = "no view count returned"
        elif age is None:
            p["verdict"] = "publication date unknown"
        elif age < cfg["mature_days"]:
            p["verdict"] = "too new to judge"
        else:
            peers = [q for q in out if q["id"] != p["id"] and q["kind"] == p["kind"] and q["metrics"].get("views") is not None and q["age"] is not None and q["age"] >= cfg["mature_days"]
                     and (abs(q["age"] - age) <= 120 or 0.4 <= (q["age"] + 1) / (age + 1) <= 2.5)]
            p["baseline_n"] = len(peers)
            if len(peers) < cfg["min_baseline"]:
                p["verdict"] = "not enough comparable posts"
                continue
            p["baseline"] = median(q["metrics"]["views"] for q in peers)
            p["ratio"] = round(views / max(p["baseline"], 1), 2)
            p["verdict"] = "unusually strong" if p["ratio"] >= cfg["strong_ratio"] else "weak" if p["ratio"] <= cfg["weak_ratio"] else "normal"
            for k, label in (("save_rate", "saves per reach"), ("share_rate", "shares per reach"), ("comment_rate", "comments per reach")):
                base = [q[k] for q in peers if q[k] is not None]
                if p[k] is not None and len(base) >= cfg["min_baseline"] and median(base) > 0 and p[k] / median(base) >= 1.5:
                    p["why"].append(f"{label} {p[k] / median(base):.1f}x your median")
            for k, label, better in (("ig_reels_avg_watch_time", "average watch time", 1), ("reels_skip_rate", "skip rate", -1)):
                base = [q["metrics"][k] for q in peers if q["metrics"].get(k) is not None]
                if p["metrics"].get(k) is not None and len(base) >= cfg["min_baseline"] and median(base) > 0:
                    x = p["metrics"][k] / median(base)
                    if (x >= 1.25 and better > 0) or (x <= 0.8 and better < 0):
                        p["why"].append(f"{label} {x:.2f}x your median")
    return out


def questions(con, platform="instagram", examples=3):
    """Questions that recur in comments on your own posts, grouped by what they ask about."""
    a = account(con, platform)
    rows = con.execute("SELECT c.*, m.url, m.title FROM comments c JOIN media m ON m.id=c.media_id WHERE m.account_id=? AND c.is_question=1 ORDER BY c.published_at DESC", (a["id"],)).fetchall() if a else []
    asp = config._yaml("aspects.yaml")
    groups = defaultdict(list)
    for r in rows:
        n = normalize(r["text"])
        for k in [k for k, x in asp.items() if re.search(x["rx"], n)] or ["other"]:
            groups[k].append(r)
    out = [{"aspect": asp[k]["label"] if k in asp else "Other questions", "questions": len(g), "posts": len({r["media_id"] for r in g}),
            "examples": [{"text": r["text"], "post": r["url"], "date": r["published_at"]} for r in g[:examples]]} for k, g in groups.items()]
    out.sort(key=lambda x: (x["aspect"] == "Other questions", -x["posts"], -x["questions"]))
    return {"total": len(rows), "groups": out}


def freshness(con, platform):
    """Last attempt, last success and whether the stored data is current."""
    last = con.execute("SELECT * FROM runs WHERE platform=? ORDER BY id DESC LIMIT 1", (platform,)).fetchone()
    good = con.execute("SELECT MAX(finished_at) FROM runs WHERE platform=? AND status IN ('ok','partial')", (platform,)).fetchone()[0]
    age = None if not good else age_days(good) * 24
    return {"last": dict(last) if last else None, "last_success": good, "hours": age,
            "state": "never collected" if not good else "fresh" if age <= config.settings()["performance"]["stale_hours"] else "stale"}
