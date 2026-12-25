"""SQLite access. Updates never delete history: metrics and observations are append-only."""
import gzip
import shutil
import sqlite3
import sys
from pathlib import Path

from . import config
from .text import TopicMatcher, classify_intent, detect_language, egypt_signal, is_question, is_spam, normalize
from .timeutil import utcnow

SOURCES = [
    # id, name, family, homepage, needs_key, note
    ("google_trends", "Google Trends (via trendspyg)", "search", "https://trends.google.com", 0, "Unofficial access. Relative index 0-100, not search volume."),
    ("google_trending_now", "Google Trending Now, Egypt", "search", "https://trends.google.com/trending?geo=EG", 0, "Google's own rounded minimum volumes."),
    ("google_suggest", "Google autocomplete", "suggest", "https://www.google.com", 0, "Suggestions, not measured demand."),
    ("youtube_suggest", "YouTube autocomplete", "suggest", "https://www.youtube.com", 0, "Suggestions, not measured demand."),
    ("youtube_api", "YouTube Data API v3", "youtube", "https://developers.google.com/youtube/v3", 1, "Free key: 100 searches and 10,000 other units a day."),
    ("youtube_keyless", "YouTube public pages (via yt-dlp)", "youtube", "https://www.youtube.com", 0, "Used only while no API key is set. Metadata only, never media."),
    ("youtube_transcripts", "YouTube public captions", "youtube", "https://www.youtube.com", 0, "Stored locally for analysis only."),
    ("youtube_comments", "YouTube comments", "discussion", "https://www.youtube.com", 0, "Authors are not stored."),
    ("reddit", "Reddit public feeds", "discussion", "https://www.reddit.com", 0, "RSS has no vote or reply counts; they stay empty."),
    ("gdelt", "GDELT DOC 2.0", "news", "https://www.gdeltproject.org", 0, "Free, last three months."),
    ("google_news", "Google News RSS, Egypt", "news", "https://news.google.com", 0, "Headlines and links only."),
    ("publisher_rss", "Publisher RSS feeds", "news", None, 0, "Feeds listed in settings.yaml."),
    ("pubmed", "PubMed E-utilities", "science", "https://pubmed.ncbi.nlm.nih.gov", 0, "Free, 3 requests a second."),
    ("europepmc", "Europe PMC", "science", "https://europepmc.org", 0, "Free. Used for citation counts and as the PubMed fallback."),
]


VERSION = 2


def _migrate(con, path):
    """Version 2 labels every YouTube record with the collector that produced it. A full copy is saved first."""
    dest = path.parent / "backups" / f"{path.stem}_before_v{VERSION}_{utcnow().replace(':', '')}.db"
    dest.parent.mkdir(parents=True, exist_ok=True)
    out = sqlite3.connect(dest)
    con.backup(out)
    ok = out.execute("PRAGMA integrity_check").fetchone()[0]
    out.close()
    if ok != "ok":
        raise SystemExit(f"The safety copy {dest} is damaged. Nothing was changed.")
    with con:
        con.execute("BEGIN IMMEDIATE")
        for table, col in (("video_metrics", "source_id"), ("videos", "last_source_id"), ("videos", "api_checked_at"), ("channels", "source_id"), ("discussions", "via")):
            if col not in {r[1] for r in con.execute(f"PRAGMA table_info({table})")}:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
        # Safe to label the past only if one collector ever produced YouTube data. Otherwise the label stays empty.
        used = [r[0] for r in con.execute("SELECT DISTINCT source_id FROM videos")]
        if len(used) == 1:
            con.execute("UPDATE video_metrics SET source_id=?", used)
            con.execute("UPDATE videos SET last_source_id=?", used)
            con.execute("UPDATE channels SET source_id=?", used)
            con.execute("UPDATE discussions SET via=? WHERE source_id='youtube_comments'", used)
        for v in ("v_video_latest", "v_discussion_latest"):     # recreated by schema.sql with the new columns
            con.execute(f"DROP VIEW IF EXISTS {v}")
    print(f"Database upgraded to version {VERSION}. Copy of the old one: {dest}", file=sys.stderr)


def connect(path=None):
    path = Path(path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    old = con.execute("PRAGMA user_version").fetchone()[0]
    if old < VERSION and con.execute("SELECT 1 FROM sqlite_master WHERE name='videos'").fetchone():
        _migrate(con, path)
    con.executescript((Path(__file__).parent / "schema.sql").read_text(encoding="utf-8"))
    if old < VERSION:
        con.execute(f"PRAGMA user_version={VERSION}")
    have = {r[1] for r in con.execute("PRAGMA table_info(keywords)")}
    for col in ("probe", "proxy"):          # databases created before these columns existed
        if col not in have:
            con.execute(f"ALTER TABLE keywords ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
    con.executemany(
        "INSERT INTO sources(id,name,family,homepage,needs_key,note) VALUES(?,?,?,?,?,?) "
        "ON CONFLICT(id) DO UPDATE SET name=excluded.name,family=excluded.family,homepage=excluded.homepage,needs_key=excluded.needs_key,note=excluded.note",
        SOURCES)
    con.commit()
    from .collectors import youtube_api
    if youtube_api.active():
        # YouTube's rules (III.E.6) do not let an API user work with data read from its pages. The stored rows stay in the file, but this
        # connection reads around them: these temporary views hide the real ones. Remove the key and they are visible again.
        con.execute("CREATE TEMP VIEW v_video_latest AS SELECT * FROM main.v_video_latest WHERE 0")
        con.execute("CREATE TEMP VIEW v_discussion_latest AS SELECT * FROM main.v_discussion_latest WHERE platform!='youtube'")
    return con


def add_keyword(con, text, topic_id, language=None, origin="seed", tracked=0, parent_id=None, probe=0, proxy=0):
    norm = normalize(text)
    if not norm:
        return None
    con.execute(
        "INSERT INTO keywords(text,norm,language,topic_id,intent,origin,parent_id,tracked,probe,proxy,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(norm,topic_id) DO UPDATE SET tracked=MAX(tracked,excluded.tracked),probe=MAX(probe,excluded.probe),proxy=MAX(proxy,excluded.proxy), "
        "origin=CASE WHEN excluded.origin='seed' THEN 'seed' ELSE origin END",
        (text, norm, language or detect_language(text), topic_id, classify_intent(text), origin, parent_id, tracked, probe, proxy, utcnow()))
    return con.execute("SELECT id FROM keywords WHERE norm=? AND topic_id=?", (norm, topic_id)).fetchone()[0]


def sync_topics(con):
    """Load the YAML library. Topics removed from the file are deactivated, never deleted."""
    topics, _ = config.topics()
    con.execute("UPDATE topics SET active=0")
    con.execute("UPDATE keywords SET tracked=0,probe=0,proxy=0")
    n = 0
    for t in topics:
        con.execute(
            "INSERT INTO topics(id,name,name_ar,category,fit,science_query,active) VALUES(?,?,?,?,?,?,1) ON CONFLICT(id) DO UPDATE SET "
            "name=excluded.name,name_ar=excluded.name_ar,category=excluded.category,fit=excluded.fit,science_query=excluded.science_query,active=1",
            (t["id"], t["name"], t.get("name_ar"), t.get("category"), int(t.get("fit", 0)), t.get("science")))
        for lang, words in (t.get("keywords") or {}).items():
            for i, w in enumerate(words):
                add_keyword(con, w, t["id"], lang, "seed", probe=int(i == 0 and lang in ("arz", "ar", "en")))
                n += 1
        for field, proxy in (("trend", 0), ("trend_proxy", 1)):
            for w in t.get(field) or []:
                add_keyword(con, w, t["id"], None, "seed", tracked=1, proxy=proxy)
    con.commit()
    return len(topics), n


def matcher():
    return TopicMatcher(*config.topics())


def link(con, item_type, item_id, topic_ids):
    con.executemany("INSERT OR IGNORE INTO item_topics VALUES(?,?,?)", [(item_type, item_id, t) for t in topic_ids])


def retag(con):
    """Re-apply topic rules to everything stored. Run after editing topics.yaml."""
    m, n = matcher(), 0
    subs = {s.lower() for s in config.settings()["reddit"]["subreddits_egypt"]}
    for r in con.execute("SELECT id, community, title, excerpt FROM discussions").fetchall():
        full, head = f"{r['title'] or ''} {r['excerpt'] or ''}", r["title"] or r["excerpt"]
        con.execute("UPDATE discussions SET language=?, intent=?, is_question=?, egypt_signal=? WHERE id=?",
                    (detect_language(full), classify_intent(head), int(is_question(head)), int(egypt_signal(full) or (r["community"] or "").lower() in subs), r["id"]))
    for t in ("keywords", "suggestions"):
        for r in con.execute(f"SELECT id, text FROM {t}").fetchall():
            con.execute(f"UPDATE {t} SET intent=? WHERE id=?", (classify_intent(r["text"]), r["id"]))
    con.execute("DELETE FROM item_topics WHERE item_type IN ('discussion','video','news')")
    for typ, sql in (("video", "SELECT id, IFNULL(title,'') FROM videos"), ("discussion", "SELECT id, IFNULL(title,'')||' '||IFNULL(excerpt,'') FROM discussions"),
                     ("news", "SELECT id, title FROM news_articles")):
        for i, txt in con.execute(sql).fetchall():
            if typ == "discussion" and is_spam(txt):
                continue
            ids = m.match(txt)
            if not ids and typ == "discussion":     # a question under a video belongs to the video's topic
                ids = [r[0] for r in con.execute("SELECT it.topic_id FROM discussions d JOIN videos v ON v.url=d.context_url JOIN item_topics it ON it.item_type='video' "
                                                 "AND it.item_id=v.id WHERE d.id=? AND d.is_question=1", (i,))]
            link(con, typ, i, ids)
            n += len(ids)
    con.commit()
    return n


def backup(con, dest):
    """Compressed copy without transcripts (third-party text stays on this machine)."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    out = sqlite3.connect(tmp)
    con.commit()
    con.backup(out)
    out.execute("PRAGMA journal_mode=DELETE")
    out.execute("DELETE FROM transcripts")
    out.commit()
    out.execute("VACUUM")
    out.close()
    with open(tmp, "rb") as a, gzip.open(dest, "wb", 9) as b:
        shutil.copyfileobj(a, b)
    tmp.unlink()
    return dest


def restore(src, dest=None):
    dest = Path(dest or config.DB_PATH)
    if dest.exists():
        raise SystemExit(f"{dest} already exists. Move it away first; restore never overwrites research history.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(src, "rb") as a, open(dest, "wb") as b:
        shutil.copyfileobj(a, b)
    return dest
