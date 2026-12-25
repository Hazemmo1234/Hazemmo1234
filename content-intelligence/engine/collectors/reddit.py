"""Reddit through its public Atom feeds.

Feeds carry no scores or reply counts, so engagement stays empty for Reddit.
"""
import re

import feedparser

from .. import config, http
from ..db import link, matcher
from ..text import classify_intent, detect_language, egypt_signal, excerpt, is_question, redact
from ..timeutil import iso, parse, utcnow
from .base import Run


def parse_feed(body):
    out = []
    for e in feedparser.parse(body).entries:
        html = e.get("summary", "") or (e.get("content") or [{}])[0].get("value", "")
        text = re.sub(r"submitted by.*$", "", re.sub(r"<[^>]+>", " ", html), flags=re.S)
        sub = re.search(r"/r/([^/]+)/", e.get("link", ""))
        pid = re.search(r"/comments/(\w+)", e.get("link", ""))
        if not pid:
            continue
        out.append({"id": pid.group(1), "url": e["link"], "title": e.get("title", ""), "text": text,
                    "sub": sub.group(1) if sub else None, "published": e.get("published") or e.get("updated")})
    return out


def store(con, p, m, source="reddit", platform="reddit", egypt_subs=()):
    """Keep a post only if it belongs to one of our topics."""
    full = f"{p['title']} {p['text']}"
    ids = m.match(full)
    if not ids:
        return None
    lang = detect_language(full)
    t = utcnow()
    eg = int(egypt_signal(full) or (p.get("sub") or "").lower() in {s.lower() for s in egypt_subs})
    cur = con.execute(
        "INSERT INTO discussions(source_id,platform,external_id,url,community,title,excerpt,language,intent,is_question,egypt_signal,published_at,collected_at,last_seen) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(platform,external_id) DO NOTHING",
        (source, platform, p["id"], p["url"], p.get("sub"), redact(p["title"]), redact(excerpt(p["text"])), lang, classify_intent(p["title"]),
         int(is_question(p["title"])), eg, iso(parse(p["published"])), t, t))
    did = con.execute("SELECT id FROM discussions WHERE platform=? AND external_id=?", (platform, p["id"])).fetchone()[0]
    con.execute("UPDATE discussions SET last_seen=? WHERE id=?", (t, did))
    link(con, "discussion", did, ids)
    return bool(cur.rowcount)


def collect(con, force=False, topic=None):
    cfg = config.settings()["reddit"]
    m = matcher()
    eg = cfg["subreddits_egypt"]
    jobs = []
    if not topic:
        jobs += [("listing", s, None) for s in cfg["subreddits_rehab"] + cfg["subreddits_training"]]
        jobs += [("search", s, q) for s in eg for q in ("injury OR physiotherapy OR gym OR pain", "جيم OR اصابة OR ركبة OR ضهر")]
    kws = con.execute("SELECT text FROM keywords k JOIN topics t ON t.id=k.topic_id WHERE k.probe=1 AND k.language='en' AND t.active=1 AND (? IS NULL OR t.id=?) "
                      "ORDER BY t.fit DESC, k.id", (topic, topic)).fetchall()
    jobs += [("search", None, k[0]) for k in kws]
    with Run(con, "reddit", force, max_failures=5) as run:
        def one(kind, sub, q):
            base = f"https://www.reddit.com/r/{sub}" if sub else "https://www.reddit.com"
            if kind == "listing":
                r = http.get(f"{base}/top/.rss", {"t": "month", "limit": 100}, pause=cfg["pause_seconds"])
            else:
                r = http.get(f"{base}/search.rss", {"q": q, "sort": "relevance", "t": "month", "limit": 50, **({"restrict_sr": "on"} if sub else {})}, pause=cfg["pause_seconds"])
            for p in parse_feed(r.content):
                res = store(con, p, m, egypt_subs=eg)
                if res is not None:
                    run.count(res)
        key = lambda j: "|".join(str(x) for x in j)  # noqa: E731
        for i, j in enumerate(run.units(jobs, cfg["refresh_hours"], key)):
            if i >= cfg["max_requests"]:
                break
            run.attempt(key(j), lambda: one(*j))
    return run
