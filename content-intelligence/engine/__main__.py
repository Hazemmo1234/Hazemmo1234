"""Command line. Run ./ci --help"""
import argparse
import json
import logging
import re
import sys

import yaml

from . import config, db, pipeline, report, scoring, signals
from .text import detect_language, normalize
from .timeutil import cairo_date, now


def _json(rows, keys, limit):
    print(json.dumps([{k: r.get(k) for k in keys} for r in rows[:limit]], ensure_ascii=False, indent=1, default=str))


def show(con, a):
    what, n = a.what, a.limit
    run = scoring.latest_run(con)
    if what in ("opportunities", "trends", "opportunity") and not run and not a.id:
        raise SystemExit("Nothing analysed yet. Run: ./ci daily")
    if what == "opportunities":
        rows = report.ranked(con, run, kind=a.kind)
        if a.category:
            cats = {r[0] for r in con.execute("SELECT id FROM topics WHERE category IN (%s)" % ",".join("?" * len(a.category.split(","))), a.category.split(","))}
            rows = [r for r in rows if r["topic_id"] in cats]
        _json(rows, ["id", "kind", "title", "name_ar", "topic_id", "total", "available_max", "confidence", "trend_class", "flags"], n)
    elif what == "opportunity":
        print(report.dossier(con, a.id))
    elif what == "trends":
        out = []
        for r in con.execute("SELECT id, topic_id, title, trend_class, signals_json FROM opportunities WHERE run_id=? AND kind='topic'", (run,)):
            s = json.loads(r["signals_json"])["search"]
            b = s["best"]
            out.append({"id": r["id"], "topic": r["title"], "class": r["trend_class"], "keyword": b["keyword"] if b else None, "proxy": b["proxy"] if b else None, "numbers": b["trend"] if b else None, "url": b["url"] if b else None,
                        "relative_demand": s["relative_demand"], "rising_searches": [f"{q['query']} ({q['formatted']})" for q in s["rising"][:6]]})
        order = signals._rank
        out.sort(key=lambda x: (order.index(x["class"]), -((x["relative_demand"] or {}).get("ratio") or 0)))
        _json(out, list(out[0]) if out else [], n)
    elif what == "questions":
        rows = [dict(r) for r in con.execute(
            "SELECT DISTINCT d.id, d.platform, d.url, IFNULL(d.title,d.excerpt) text, d.language, d.intent, d.published_at, d.score, (SELECT GROUP_CONCAT(topic_id) FROM item_topics WHERE item_type='discussion' AND item_id=d.id) topics "
            "FROM v_discussion_latest d JOIN item_topics it ON it.item_type='discussion' AND it.item_id=d.id WHERE d.is_question=1 AND (? IS NULL OR it.topic_id=?) AND (? IS NULL OR d.intent=?) AND (?=0 OR d.egypt_signal=1) "
            "ORDER BY d.published_at DESC", (a.topic, a.topic, a.intent, a.intent, int(a.egypt)))]
        _json(rows, ["text", "topics", "intent", "language", "published_at", "score", "url"], n)
    elif what == "outliers":
        rows = signals.outliers(con, a.topic) if a.topic else report.fresh_outliers(con)
        _json([r for r in rows if r["outlier"]], ["title", "channel", "url", "views", "ratio", "baseline_median", "baseline_n", "views_per_day", "engagement_rate", "language", "published_at", "published_precision", "duration_s"], n)
    elif what == "channels":
        rows = sorted(signals.channel_table(con), key=lambda c: (-c["is_competitor"], -(c["median_views_long"] or 0)))
        _json(rows, ["title", "url", "is_competitor", "subscribers", "videos", "median_views_long"], n)
    elif what == "news":
        rows = signals.injury_stories(con, min_outlets=2)
        for r in rows:
            r["links"] = [{"title": i["title"], "outlet": i["outlet"], "published": cairo_date(i["published_at"]), "url": i["url"]} for i in r["items"][:6]]
        _json(rows, ["title", "outlets", "articles", "topic_id", "body_parts", "diagnosis_clear", "recurrence_mentions", "first", "last", "links"], n)
    elif what == "trending":
        _json(signals.trending_now(con, db.matcher()), ["query", "volume_text", "started_at", "topics", "news_title", "news_url"], n)
    elif what == "controversies":
        rows = [dict(r) for r in con.execute(
            "SELECT IFNULL(d.title,d.excerpt) text, d.url, d.platform, d.published_at, d.score, d.language, (SELECT GROUP_CONCAT(topic_id) FROM item_topics WHERE item_type='discussion' AND item_id=d.id) topics FROM v_discussion_latest d "
            "WHERE d.intent='myth' ORDER BY d.language IN ('arz','ar') DESC, IFNULL(d.score,0) DESC, d.published_at DESC")]
        sug = [dict(r) for r in con.execute("SELECT s.text, k.topic_id topics, s.property platform, MAX(s.last_seen) published_at FROM suggestions s JOIN keywords k ON k.id=s.keyword_id WHERE s.intent='myth' GROUP BY s.norm")]
        print("DISCUSSIONS"); _json(rows, ["text", "topics", "url", "published_at", "score"], n)
        print("SEARCH PHRASES (autocomplete, not volume)"); _json(sug, ["text", "topics", "platform"], n)
    elif what == "papers":
        if not a.topic:
            raise SystemExit("Add --topic <topic id>")
        rows = signals.science_signals(con, a.topic)["items"]
        _json(rows, ["title", "study_type", "evidence_level", "journal", "year", "citations", "url", "abstract"], n)
    elif what == "transcripts":
        rows = [dict(r) for r in con.execute("SELECT v.title, v.url, v.language, tr.is_generated, tr.text FROM transcripts tr JOIN videos v ON v.id=tr.video_id JOIN item_topics it ON it.item_type='video' AND it.item_id=v.id WHERE it.topic_id=? AND tr.text IS NOT NULL", (a.topic,))]
        for r in rows:
            r["opening"], r["length"] = r["text"][:900], len(r.pop("text"))
        _json(rows, ["title", "url", "language", "is_generated", "opening", "length"], n)
    elif what == "topics":
        _json([dict(r) for r in con.execute("SELECT t.id, t.name, t.name_ar, t.category, t.fit, COUNT(k.id) keywords FROM topics t LEFT JOIN keywords k ON k.topic_id=t.id WHERE t.active=1 GROUP BY t.id")], ["id", "name", "name_ar", "category", "fit", "keywords"], 200)


def investigate(con, a):
    """Research one subject. Known topics are refreshed; new ones are added to config/topics_user.yaml."""
    tid = next((r[0] for r in con.execute("SELECT id FROM topics WHERE active=1 AND (id=? OR lower(name)=lower(?))", (a.topic, a.topic))), None) or next(iter(db.matcher().match(a.topic)), None)
    if not tid:
        words = list(dict.fromkeys([a.topic] + (a.keyword or [])))
        # Papers are matched by title, so the quoted phrases of the PubMed query must be recognised too.
        phrases = re.findall(r'"([^"]+)"', a.science or "")
        slug = re.sub(r"[^a-z0-9]+", "_", (a.id or a.topic).lower()).strip("_")
        if not slug:
            raise SystemExit("This is a new subject. Give it a short English id, for example:\n  ./ci investigate \"عظمة الترقوة\" --id clavicle --keyword \"clavicle fracture\" --science 'clavicle AND rehabilitation'")
        by = {}
        for w in words:
            lang = detect_language(w)
            by.setdefault(lang if lang in ("arz", "ar", "en", "arabizi") else "en", []).append(w)
        t = {"id": slug, "name": a.name or a.topic, "name_ar": next((w for w in words if detect_language(w) in ("arz", "ar")), None), "category": "investigation", "fit": a.fit, "keywords": by,
             "trend": [w for w in words if detect_language(w) in ("arz", "ar")][:2], "match": [list(dict.fromkeys(normalize(w) + "*" for w in words + phrases))], **({"science": a.science} if a.science else {})}
        f = config.CONFIG / "topics_user.yaml"
        cur = (yaml.safe_load(f.read_text(encoding="utf-8")) if f.exists() else None) or {"topics": []}
        cur["topics"].append(t)
        f.write_text("# Topics added by `investigate`. Edit freely.\n" + yaml.safe_dump(cur, allow_unicode=True, sort_keys=False), encoding="utf-8")
        tid = slug
        print(f"New topic '{tid}' saved to config/topics_user.yaml", file=sys.stderr)
    db.sync_topics(con)
    if not a.no_collect:
        pipeline.run(con, None, force=a.force, topic=tid)
    db.retag(con)
    run = scoring.analyze(con, note=f"investigate {tid}", only=tid)
    oid = con.execute("SELECT id FROM opportunities WHERE run_id=?", (run,)).fetchone()[0]
    print(report.dossier(con, oid))


def main():
    p = argparse.ArgumentParser(prog="ci", description="Hazem Content Intelligence Engine")
    p.add_argument("-v", "--verbose", action="store_true")
    sp = p.add_subparsers(dest="cmd", required=True)
    sp.add_parser("init", help="create the database and load the keyword library")
    sp.add_parser("sync", help="reload config/topics.yaml and re-tag stored items")
    c = sp.add_parser("collect", help="run collectors")
    c.add_argument("source", nargs="*", help=f"{', '.join([*pipeline.COLLECTORS, *pipeline.ALIASES])}. Empty means all.")
    c.add_argument("--force", action="store_true", help="ignore freshness and ask again")
    c.add_argument("--topic")
    sp.add_parser("analyze", help="score everything in the database")
    d = sp.add_parser("daily", help="collect what is due, then score")
    d.add_argument("--force", action="store_true")
    w = sp.add_parser("weekly", help="daily run plus the weekly report")
    w.add_argument("--no-collect", action="store_true", help="only write the report from stored data")
    w.add_argument("--top", type=int, default=6)
    r = sp.add_parser("report", help="write the weekly report from the latest analysis")
    r.add_argument("--top", type=int, default=6)
    s = sp.add_parser("show", help="read the database (used by the Claude skill)")
    s.add_argument("what", choices=["opportunities", "opportunity", "trends", "questions", "outliers", "channels", "news", "trending", "controversies", "papers", "transcripts", "topics"])
    s.add_argument("id", nargs="?", type=int)
    s.add_argument("--limit", type=int, default=25)
    for o in ("topic", "intent", "kind", "category"):
        s.add_argument(f"--{o}")
    s.add_argument("--egypt", action="store_true")
    i = sp.add_parser("investigate", help="deep research on one topic")
    i.add_argument("topic")
    i.add_argument("--id")
    i.add_argument("--name")
    i.add_argument("--keyword", action="append")
    i.add_argument("--science", help="PubMed query for a new topic")
    i.add_argument("--fit", type=int, default=3)
    i.add_argument("--force", action="store_true")
    i.add_argument("--no-collect", action="store_true")
    n = sp.add_parser("annotate", help="store angles and hooks written from the evidence")
    n.add_argument("id", type=int)
    n.add_argument("file", help="JSON file: why, science, angles[{title,idea,evidence}], hooks[], optional competitors, gap")
    n.add_argument("--author", default="Claude Code")
    k = sp.add_parser("competitor", help="follow a YouTube channel (URL, @handle or id)")
    k.add_argument("channel")
    sp.add_parser("health", help="source health report")
    b = sp.add_parser("backup", help="compressed copy of the database")
    b.add_argument("dest", nargs="?")
    e = sp.add_parser("restore", help="restore a backup (never overwrites)")
    e.add_argument("src")
    sp.add_parser("dashboard", help="open the local dashboard")
    a = p.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    (config.ROOT / "logs").mkdir(exist_ok=True)
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    lg = logging.getLogger("ci")
    lg.setLevel(logging.DEBUG if a.verbose else logging.INFO)
    fh = logging.FileHandler(config.ROOT / "logs" / f"{now():%Y-%m}.log", encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    lg.addHandler(fh)

    if a.cmd == "restore":
        print("Restored to", db.restore(a.src))
        return
    if a.cmd == "dashboard":
        import subprocess
        sys.exit(subprocess.call([sys.executable, "-m", "streamlit", "run", str(config.ROOT / "dashboard" / "app.py"), "--server.address", "127.0.0.1", "--browser.gatherUsageStats", "false"]))
    con = db.connect()
    if a.cmd in ("init", "sync", "daily", "weekly", "collect"):
        t, kw = db.sync_topics(con)
        if a.cmd in ("init", "sync"):
            print(f"{t} topics and {kw} seed keywords loaded into {config.DB_PATH}")
    if a.cmd == "sync":
        print(f"{db.retag(con)} topic links refreshed")
    elif a.cmd == "collect":
        print(json.dumps(pipeline.run(con, a.source or None, a.force, a.topic), indent=1))
    elif a.cmd == "analyze":
        db.sync_topics(con)
        print("Analysis run", scoring.analyze(con))
    elif a.cmd in ("daily", "weekly", "report"):
        if a.cmd == "daily" or (a.cmd == "weekly" and not a.no_collect):
            print(json.dumps(pipeline.run(con, None, getattr(a, "force", False)), indent=1))
        if a.cmd != "report":
            scoring.analyze(con)
        report.save(report.health(con), "source_health.md")
        if a.cmd != "daily":
            print("Report:", report.save(report.weekly(con, a.top), f"weekly_{now():%Y-%m-%d}.md"))
        else:
            for o in report.ranked(con, scoring.latest_run(con), 8):
                print(f"{o['total']:5.1f}  {o['confidence']:6} {o['trend_class']:12} [{o['id']}] {o['title'][:90]}")
    elif a.cmd == "show":
        show(con, a)
    elif a.cmd == "investigate":
        investigate(con, a)
    elif a.cmd == "annotate":
        report.annotate(con, a.id, json.loads(open(a.file, encoding="utf-8").read()), a.author)
        print("Saved. View it with: ./ci show opportunity", a.id)
    elif a.cmd == "competitor":
        from .collectors.youtube import add_competitor
        print("Following", *add_competitor(con, a.channel))
    elif a.cmd == "health":
        t = report.health(con)
        report.save(t, "source_health.md")
        print(t)
    elif a.cmd == "backup":
        print("Saved", db.backup(con, a.dest or config.DATA / "backups" / f"research_{now():%Y%m%d}.db.gz"))


if __name__ == "__main__":
    main()
