"""Search demand: Google Trends (Egypt), Trending Now (Egypt), Google and YouTube autocomplete."""
import json
import time
from urllib.parse import quote

from .. import config, http
from ..db import add_keyword, matcher
from ..http import Blocked, RateLimited, SourceError
from ..text import classify_intent, detect_language, normalize
from ..timeutil import iso, parse, utcnow
from . import youtube_api
from .base import Run, Skip


def _translate(e):
    """Map trendspyg errors to ours, keeping its wording."""
    name, msg = type(e).__name__, str(e).split("\n")[0][:200]
    if "RateLimit" in name:
        return RateLimited(f"Google Trends rate limit: {msg}")
    if "Proxy" in msg or "403" in msg:
        return Blocked(f"Google Trends refused: {msg}")
    return SourceError(f"{name}: {msg}")


def _url(kw, geo, timeframe, prop):
    return f"https://trends.google.com/trends/explore?date={quote(timeframe)}&geo={geo}&q={quote(kw)}" + (f"&gprop={prop}" if prop else "")


def tracked(con, topic=None):
    """Head terms followed in Google Trends, exact terms before broader proxies."""
    return con.execute(
        "SELECT k.*, t.fit FROM keywords k JOIN topics t ON t.id=k.topic_id WHERE k.tracked=1 AND t.active=1 AND (? IS NULL OR t.id=?) "
        "ORDER BY k.proxy, t.fit DESC, k.id", (topic, topic)).fetchall()


def store_explore(con, kw_id, env, prop, url):
    pts = env["interest_over_time"]
    full = [p["value"] for p in pts if not p["is_partial"]]
    empty = bool(env.get("is_empty")) or not any(full)
    oid = con.execute(
        "INSERT INTO search_observations(keyword_id,source_id,region,property,timeframe,date_start,date_end,mean_index,nonzero_share,is_empty,url,collected_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (kw_id, "google_trends", env["geo"], prop or "web", env["timeframe"], pts[0]["date"][:10] if pts else None, pts[-1]["date"][:10] if pts else None,
         sum(full) / len(full) if full else None, sum(v > 0 for v in full) / len(full) if full else None, int(empty), url, utcnow())).lastrowid
    con.executemany("INSERT OR REPLACE INTO search_points VALUES(?,?,?,?)", [(oid, p["date"], p["value"], int(p["is_partial"])) for p in pts])
    rq = env.get("related_queries") or {}
    for kind in ("top", "rising"):
        con.executemany("INSERT OR IGNORE INTO related_queries VALUES(?,?,?,?,?)",
                        [(oid, kind, q["query"], q["value"], q["formatted_value"]) for q in rq.get(kind, [])])
    return oid, len(pts)


def collect_trends(con, force=False, topic=None):
    import trendspyg
    s = config.settings()
    cfg, geo = s["google_trends"], s["region"]
    m = matcher()
    kws = tracked(con, topic)
    jobs = [(k, "", "today 5-y") for k in kws][:cfg["max_keywords_web"]]
    jobs += [(k, "youtube", "today 12-m") for k in kws][:cfg["max_keywords_youtube"]]
    with Run(con, "google_trends", force) as run:
        def one(k, prop, tf):
            try:
                env = trendspyg.download_google_trends_explore(k["text"], geo=geo, timeframe=tf, gprop=prop, include_geo=False, engine="http")
            except trendspyg.TrendspygException as e:
                raise _translate(e) from e
            oid, _ = store_explore(con, k["id"], env, prop, _url(k["text"], geo, tf, prop))
            run.count(True)
            # Rising and top queries expand the keyword library
            for q in (env.get("related_queries") or {}).get("rising", []) + (env.get("related_queries") or {}).get("top", []):
                for tid in m.match(q["query"]):
                    add_keyword(con, q["query"], tid, origin="related_query", parent_id=k["id"])

        key = lambda j: f"{geo}|{j[1] or 'web'}|{j[2]}|{j[0]['norm']}"  # noqa: E731
        for j in run.units(jobs, cfg["refresh_hours"], key):
            run.attempt(key(j), lambda: one(*j))
            time.sleep(cfg["pause_seconds"])

        # Put topics on one shared scale: up to 4 terms plus the anchor per request
        anchor = cfg["anchor"]
        an = normalize(anchor)
        pool = [k for k in {k["norm"]: k for k in kws}.values() if k["norm"] != an]
        groups = [pool[i:i + 4] for i in range(0, len(pool), 4)]

        def compare(grp):
            words = [anchor] + [k["text"] for k in grp]
            try:
                env = trendspyg.download_google_trends_comparison(words, geo=geo, timeframe="today 12-m", include_geo=False, engine="http")
            except trendspyg.TrendspygException as e:
                raise _translate(e) from e
            pts = [p["values"] for p in env["interest_over_time"] if not p["is_partial"]]
            if not pts:
                raise SourceError("comparison returned no data")
            mean = {w: sum(p.get(w, 0) for p in pts) / len(pts) for w in words}
            url = f"https://trends.google.com/trends/explore?date={quote('today 12-m')}&geo={geo}&q=" + ",".join(quote(w) for w in words)
            for k in grp:
                ratio = mean[k["text"]] / mean[anchor] if mean[anchor] > 0 else None
                con.execute("INSERT INTO search_comparisons(keyword_id,source_id,anchor,region,property,timeframe,keyword_mean,anchor_mean,ratio,url,collected_at) "
                            "VALUES(?,?,?,?,?,?,?,?,?,?,?)", (k["id"], "google_trends", anchor, geo, "web", "today 12-m", mean[k["text"]], mean[anchor], ratio, url, utcnow()))
                run.count(True)

        gkey = lambda g: "compare|" + "|".join(k["norm"] for k in g)  # noqa: E731
        for g in run.units(groups, cfg["refresh_hours"], gkey):
            run.attempt(gkey(g), lambda: compare(g))
            time.sleep(cfg["pause_seconds"])
    return run


def collect_trending_now(con, force=False, topic=None):
    """What is trending in Egypt right now, all subjects. Topic matching happens at read time."""
    import trendspyg
    geo = config.settings()["region"]
    with Run(con, "google_trending_now", force) as run:
        def go(kind):
            try:
                env = (trendspyg.download_google_trends_csv(geo=geo, hours=168, normalize=True, engine="http") if kind == "week"
                       else trendspyg.download_google_trends_rss(geo=geo, normalize=True, cache=False))
            except trendspyg.TrendspygException as e:
                raise _translate(e) from e
            t = utcnow()
            for x in env["trends"]:
                news = (x.get("news") or [{}])[0]
                started = iso(parse(x["started_at"])) or t[:10]
                cur = con.execute(
                    "INSERT INTO trending_now(source_id,region,query,volume_text,volume_min,started_at,collected_at,first_seen,news_url,news_title) VALUES(?,?,?,?,?,?,?,?,?,?) "
                    "ON CONFLICT(region,query,started_at) DO NOTHING",
                    ("google_trending_now", geo, x["keyword"], x["volume_text"], x["volume_min"] or None, started, t, t, news.get("url"), news.get("headline")))
                if not cur.rowcount:
                    con.execute("UPDATE trending_now SET collected_at=?,volume_text=?,volume_min=?,news_url=IFNULL(news_url,?),news_title=IFNULL(news_title,?) "
                                "WHERE region=? AND query=? AND started_at=?",
                                (t, x["volume_text"], x["volume_min"] or None, news.get("url"), news.get("headline"), geo, x["keyword"], started))
                run.count(cur.rowcount)
        for kind in run.units(["week", "rss"], 6):
            run.attempt(kind, lambda: go(kind))
    return run


def parse_suggestions(body):
    data = json.loads(body)
    return [s if isinstance(s, str) else s[0] for s in data[1]]


def collect_suggest(con, force=False, topic=None):
    s = config.settings()
    cfg, geo, hl = s["google_suggest"], s["region"], s["interface_language"]
    m = matcher()
    kws = con.execute(
        "SELECT k.* FROM keywords k JOIN topics t ON t.id=k.topic_id WHERE t.active=1 AND (k.origin='seed' OR k.origin='investigate') AND (? IS NULL OR t.id=?) "
        "ORDER BY k.tracked DESC, k.probe DESC, CASE k.language WHEN 'arz' THEN 0 WHEN 'ar' THEN 1 WHEN 'en' THEN 2 ELSE 3 END, t.fit DESC, k.id LIMIT ?",
        (topic, topic, cfg["max_keywords"])).fetchall()
    runs = []
    for source, prop in (("google_suggest", "web"), ("youtube_suggest", "youtube")):
        with Run(con, source, force) as run:
            if prop == "youtube" and youtube_api.active():
                raise Skip("off while a YouTube API key is set: YouTube's rules do not allow undocumented services next to the API")

            def one(k):
                params = {"client": "firefox", "hl": "en" if k["language"] == "en" else hl, "gl": geo.lower(), "q": k["text"], "ie": "utf-8", "oe": "utf-8"}
                if prop == "youtube":
                    params["ds"] = "yt"
                r = http.get("https://suggestqueries.google.com/complete/search", params, pause=cfg["pause_seconds"])
                try:
                    items = parse_suggestions(r.content.decode("utf-8", "replace"))
                except (ValueError, IndexError) as e:
                    raise SourceError("autocomplete answered in an unknown format") from e
                t = utcnow()
                for i, text in enumerate(items, 1):
                    norm = normalize(text)
                    if not norm or norm == k["norm"]:
                        continue
                    is_new = not con.execute("SELECT 1 FROM suggestions WHERE keyword_id=? AND property=? AND norm=?", (k["id"], prop, norm)).fetchone()
                    con.execute("INSERT INTO suggestions(keyword_id,source_id,property,region,text,norm,language,intent,rank,first_seen,last_seen) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
                                "ON CONFLICT(keyword_id,property,norm) DO UPDATE SET rank=excluded.rank,last_seen=excluded.last_seen,times_seen=times_seen+1",
                                (k["id"], source, prop, geo, text, norm, detect_language(text), classify_intent(text), i, t, t))
                    run.count(is_new)
                    for tid in m.match(text):
                        add_keyword(con, text, tid, origin="autocomplete", parent_id=k["id"])
            for k in run.units(kws, cfg["refresh_hours"], lambda k: k["norm"]):
                run.attempt(k["norm"], lambda: one(k))
        runs.append(run)
    return runs
