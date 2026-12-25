"""YouTube: search, channel baselines, comments, captions.

Backend A: official YouTube Data API v3 (free key in .env, 10,000 units a day). Preferred.
Backend B: public pages through yt-dlp, metadata only, used when there is no key.
"""
import os
import re

from .. import config, http
from ..db import link, matcher
from ..http import Blocked, SourceError
from ..text import classify_intent, detect_language, egypt_signal, excerpt, is_question, is_spam, normalize, redact
from ..timeutil import iso, parse, utcnow
from .base import Run, Skip, log


def duration_seconds(s):
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", s or "")
    if not m:
        return None
    d, h, mi, se = (int(x or 0) for x in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + se


def _int(x):
    try:
        return int(x)
    except (TypeError, ValueError):
        return None


class ApiBackend:
    name = "youtube_api"

    def __init__(self, key, region):
        self.key, self.region, self.units = key, region, 0

    def _get(self, path, cost=1, **params):
        self.units += cost
        try:
            r = http.get(f"https://www.googleapis.com/youtube/v3/{path}", {k: v for k, v in params.items() if v is not None},
                         pause=0.15, headers={"X-Goog-Api-Key": self.key})
        except Blocked as e:
            if path == "commentThreads":     # comments disabled on one video, not a block
                raise SourceError("comments are disabled or restricted on this video") from e
            raise Blocked("YouTube API answered 401/403: the key is invalid, restricted, or today's free quota is used up") from e
        return r.json()

    def _videos(self, ids):
        out = []
        for i in range(0, len(ids), 50):
            for v in self._get("videos", part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50])).get("items", []):
                sn, st = v["snippet"], v.get("statistics", {})
                out.append({"id": v["id"], "title": sn["title"], "description": sn.get("description"), "channel_id": sn["channelId"], "channel": sn["channelTitle"],
                            "published": sn["publishedAt"], "precision": "exact", "duration": duration_seconds(v.get("contentDetails", {}).get("duration")),
                            "views": _int(st.get("viewCount")), "likes": _int(st.get("likeCount")), "comments": _int(st.get("commentCount"))})
        return out

    def search(self, q, n, lang):
        d = self._get("search", 100, part="id", q=q, type="video", maxResults=min(n, 50), regionCode=self.region, relevanceLanguage="en" if lang == "en" else "ar")
        return self._videos([i["id"]["videoId"] for i in d.get("items", []) if i["id"].get("videoId")])

    def details(self, ids):
        return self._videos(ids)

    def channel(self, ext, n, arabic=False):
        d = self._get("channels", part="snippet,statistics,contentDetails", id=ext)
        if not d.get("items"):
            raise SourceError("channel not found")
        c = d["items"][0]
        pl = self._get("playlistItems", part="contentDetails", playlistId=c["contentDetails"]["relatedPlaylists"]["uploads"], maxResults=min(n, 50))
        info = {"country": c["snippet"].get("country"), "subscribers": _int(c["statistics"].get("subscriberCount")), "title": c["snippet"]["title"]}
        return info, self._videos([i["contentDetails"]["videoId"] for i in pl.get("items", [])])

    def comments(self, vid, n):
        d = self._get("commentThreads", part="snippet", videoId=vid, maxResults=min(n, 100), order="relevance", textFormat="plainText")
        return [{"id": i["id"], "text": i["snippet"]["topLevelComment"]["snippet"]["textDisplay"], "likes": i["snippet"]["topLevelComment"]["snippet"].get("likeCount"),
                 "replies": i["snippet"].get("totalReplyCount"), "published": i["snippet"]["topLevelComment"]["snippet"]["publishedAt"], "precision": "exact"} for i in d.get("items", [])]


class KeylessBackend:
    name = "youtube_keyless"

    def __init__(self, region):
        self.region = region

    @staticmethod
    def _lang(arabic):
        """YouTube shows machine-translated English titles by default. The Arabic page has the real title of Arabic videos."""
        return {"lang": ["ar"]} if arabic else {}

    def _extract(self, url, **opts):
        import yt_dlp
        base = {"quiet": True, "no_warnings": True, "skip_download": True, "ignore_no_formats_error": True, "socket_timeout": 30, "geo_bypass": False,
                "sleep_interval_requests": config.settings()["youtube"]["pause_seconds"], "logger": _Quiet()}
        try:
            with yt_dlp.YoutubeDL({**base, **opts}) as y:
                return y.extract_info(url, download=False)
        except yt_dlp.utils.DownloadError as e:
            msg = re.sub(r"\x1b\[[0-9;]*m", "", str(e))[:180]
            if re.search(r"not a bot|HTTP Error 429|Tunnel connection failed|403", msg):
                raise Blocked(f"YouTube refused keyless access: {msg}") from e
            raise SourceError(msg) from e

    @staticmethod
    def _row(e, ch_id=None, ch=None):
        ts = e.get("timestamp") or e.get("release_timestamp")
        pub, prec = (ts, "approximate") if ts else (e.get("upload_date"), "day") if e.get("upload_date") else (None, "unknown")
        return {"id": e["id"], "title": e.get("title"), "description": e.get("description"), "channel_id": e.get("channel_id") or ch_id, "channel": e.get("channel") or e.get("uploader") or ch,
                "published": pub, "precision": prec, "duration": _int(e.get("duration")), "views": _int(e.get("view_count")), "likes": _int(e.get("like_count")), "comments": _int(e.get("comment_count"))}

    def search(self, q, n, lang):
        d = self._extract(f"ytsearch{n}:{q}", extract_flat=True)
        return [self._row(e) for e in d.get("entries", []) if e and len(e.get("id", "")) == 11]

    def details(self, ids):
        out = []
        for v in ids:
            r = self._row(self._extract(f"https://www.youtube.com/watch?v={v}", extractor_args={"youtube": {"skip": ["hls", "dash", "translated_subs"]}}))
            if r["published"]:
                r["precision"] = "exact" if r["precision"] == "approximate" else r["precision"]
            out.append(r)
        return out

    def channel(self, ext, n, arabic=False):
        rows, info = [], {"country": None, "subscribers": None, "title": None}
        errs = []
        for tab in ("videos", "shorts"):
            try:
                d = self._extract(f"https://www.youtube.com/channel/{ext}/{tab}", extract_flat=True, playlistend=n, extractor_args={"youtubetab": {"approximate_date": [""]}})
            except Blocked:
                raise
            except SourceError as e:       # many channels have only one of the two tabs
                errs.append(e)
                continue
            info.update(subscribers=_int(d.get("channel_follower_count")) or info["subscribers"], title=d.get("channel") or info["title"])
            titles = {}
            if arabic:      # titles only: view counts on the Arabic page read "203 ألف" and are parsed as 203
                t = self._extract(f"https://www.youtube.com/channel/{ext}/{tab}", extract_flat=True, playlistend=n, extractor_args={"youtube": self._lang(True)})
                titles = {e["id"]: e.get("title") for e in t.get("entries") or [] if e and e.get("id")}
            for e in d.get("entries") or []:
                if e and e.get("id"):
                    r = self._row(e, ext, d.get("channel"))
                    r["title"] = titles.get(e["id"]) or r["title"]
                    r["duration"] = r["duration"] or (60 if tab == "shorts" else None)
                    r["short"] = tab == "shorts"
                    rows.append(r)
        if not rows and errs:
            raise errs[0]
        return info, rows

    def comments(self, vid, n):
        d = self._extract(f"https://www.youtube.com/watch?v={vid}", getcomments=True, extractor_args={"youtube": {"skip": ["hls", "dash", "translated_subs"], "max_comments": [str(n), str(n), "0", "0"], "comment_sort": ["top"]}})
        return [{"id": c["id"], "text": c.get("text"), "likes": c.get("like_count"), "replies": None, "published": c.get("timestamp"), "precision": "approximate"}
                for c in d.get("comments") or [] if c.get("parent") in (None, "root")]


class _Quiet:
    def debug(self, m): pass
    def info(self, m): pass
    def warning(self, m): pass
    def error(self, m): pass


def backend():
    region = config.settings()["region"]
    key = os.environ.get("YOUTUBE_API_KEY")
    return ApiBackend(key, region) if key else KeylessBackend(region)


def is_arabic_channel(con, ext):
    """Arabic letters in the channel name, or at least 30% Arabic titles among its stored videos."""
    r = con.execute("SELECT c.title, AVG(v.language IN ('ar','arz')) s, COUNT(v.id) n FROM channels c LEFT JOIN videos v ON v.channel_id=c.id WHERE c.external_id=?", (ext,)).fetchone()
    return bool(re.search(r"[\u0600-\u06FF]", r["title"] or "") or ((r["s"] or 0) >= 0.3 and r["n"] >= 3))


def store_video(con, v, source, m, forced=()):
    t = utcnow()
    cid = None
    if v.get("channel_id"):
        con.execute("INSERT INTO channels(external_id,title,url,first_seen,collected_at) VALUES(?,?,?,?,?) ON CONFLICT(external_id) DO UPDATE SET title=IFNULL(excluded.title,title)",
                    (v["channel_id"], v.get("channel"), f"https://www.youtube.com/channel/{v['channel_id']}", t, t))
        cid = con.execute("SELECT id FROM channels WHERE external_id=?", (v["channel_id"],)).fetchone()[0]
    is_new = not con.execute("SELECT 1 FROM videos WHERE external_id=?", (v["id"],)).fetchone()
    rank = "CASE {} WHEN 'exact' THEN 3 WHEN 'day' THEN 2 WHEN 'approximate' THEN 1 ELSE 0 END"
    con.execute(
        "INSERT INTO videos(external_id,channel_id,source_id,url,title,description,language,published_at,published_precision,duration_s,first_seen,collected_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(external_id) DO UPDATE SET channel_id=IFNULL(channel_id,excluded.channel_id),description=IFNULL(excluded.description,description),"
        # A stored Arabic title is the original. Never replace it with YouTube's translated one.
        "title=CASE WHEN excluded.title IS NULL OR (language IN ('ar','arz') AND excluded.language NOT IN ('ar','arz')) THEN title ELSE excluded.title END,"
        "language=CASE WHEN excluded.title IS NULL OR (language IN ('ar','arz') AND excluded.language NOT IN ('ar','arz')) THEN language ELSE excluded.language END,"
        f"published_at=CASE WHEN {rank.format('excluded.published_precision')}>{rank.format('published_precision')} THEN excluded.published_at ELSE published_at END,"
        f"published_precision=CASE WHEN {rank.format('excluded.published_precision')}>{rank.format('published_precision')} THEN excluded.published_precision ELSE published_precision END,"
        "duration_s=IFNULL(excluded.duration_s,duration_s),collected_at=excluded.collected_at",
        (v["id"], cid, source, f"https://www.youtube.com/watch?v={v['id']}", v.get("title"), v.get("description"), detect_language(v.get("title")),
         iso(parse(v.get("published"))), v.get("precision") or "unknown", v.get("duration"), t, t))
    vid = con.execute("SELECT id FROM videos WHERE external_id=?", (v["id"],)).fetchone()[0]
    before = con.execute("SELECT MAX(views) FROM video_metrics WHERE video_id=?", (vid,)).fetchone()[0]
    if v.get("views") is not None and before and v["views"] < before * 0.5:
        # View counts do not halve. This is a parsing error, so keep the old value and say so.
        log.warning("youtube | %s: ignored an implausible view count (%s after %s)", v["id"], v["views"], before)
    elif any(v.get(k) is not None for k in ("views", "likes", "comments")):
        con.execute("INSERT OR REPLACE INTO video_metrics VALUES(?,?,?,?,?)", (vid, t, v.get("views"), v.get("likes"), v.get("comments")))
    link(con, "video", vid, set(m.match(v.get("title") or "")) | set(forced))
    return is_new, vid


def collect(con, force=False, topic=None):
    s = config.settings()
    cfg = s["youtube"]
    b = backend()
    m = matcher()
    with Run(con, b.name, force) as run:
        qs = con.execute("SELECT k.* FROM keywords k JOIN topics t ON t.id=k.topic_id WHERE k.probe=1 AND t.active=1 AND (? IS NULL OR t.id=?) "
                         "ORDER BY CASE k.language WHEN 'arz' THEN 0 WHEN 'en' THEN 1 ELSE 2 END, t.fit DESC, k.id", (topic, topic)).fetchall()

        def search(k):
            for v in b.search(k["text"], cfg["results_per_query"], k["language"]):
                run.count(store_video(con, v, b.name, m)[0])
        for i, k in enumerate(run.units(qs, cfg["refresh_hours"], lambda k: "search|" + k["norm"])):
            if i >= cfg["max_queries"]:
                break
            run.attempt("search|" + k["norm"], lambda: search(k))

        # Baselines: channels with topic-relevant videos, competitors and Arabic channels first
        chans = con.execute(
            "SELECT c.external_id e, c.id FROM channels c JOIN videos v ON v.channel_id=c.id JOIN item_topics it ON it.item_type='video' AND it.item_id=v.id "
            "WHERE (? IS NULL OR it.topic_id=?) GROUP BY c.id ORDER BY c.is_competitor DESC, SUM(v.language IN ('arz','ar')) DESC, COUNT(*) DESC", (topic, topic)).fetchall()
        chans += con.execute("SELECT external_id e, id FROM channels WHERE is_competitor=1 AND id NOT IN (SELECT channel_id FROM videos WHERE channel_id IS NOT NULL)").fetchall()

        def baseline(c):
            info, vids = b.channel(c["e"], cfg["baseline_videos"], is_arabic_channel(con, c["e"]))
            con.execute("UPDATE channels SET country=IFNULL(?,country),subscribers=IFNULL(?,subscribers),title=IFNULL(?,title),collected_at=? WHERE id=?",
                        (info["country"], info["subscribers"], info["title"], utcnow(), c["id"]))
            for v in vids:
                run.count(store_video(con, {**v, "channel_id": c["e"]}, b.name, m)[0])
        for i, c in enumerate(run.units(chans, cfg["channel_refresh_hours"], lambda c: "channel|" + c["e"])):
            if i >= cfg["max_channels"]:
                break
            run.attempt("channel|" + c["e"], lambda: baseline(c))

        # Exact dates for the strongest videos that still lack one
        need = con.execute(
            "SELECT DISTINCT v.external_id e FROM v_video_latest v JOIN item_topics it ON it.item_type='video' AND it.item_id=v.id WHERE v.published_at IS NULL "
            "AND (? IS NULL OR it.topic_id=?) ORDER BY v.language IN ('arz','ar') DESC, v.views DESC LIMIT ?", (topic, topic, cfg["max_details"])).fetchall()
        for r in run.units(need, 24 * 365, lambda r: "detail|" + r["e"]):
            run.attempt("detail|" + r["e"], lambda: [store_video(con, v, b.name, m) for v in b.details([r["e"]])])
    return run


def pick_videos(con, topic, limit, per_topic):
    """Most viewed topic videos, Arabic first, spread across topics."""
    return con.execute(
        "SELECT id, external_id, url FROM (SELECT v.id, v.external_id, v.url, v.views, v.language, ROW_NUMBER() OVER (PARTITION BY it.topic_id ORDER BY v.language IN ('arz','ar') DESC, v.views DESC) rn "
        "FROM v_video_latest v JOIN item_topics it ON it.item_type='video' AND it.item_id=v.id JOIN topics t ON t.id=it.topic_id WHERE t.active=1 AND (? IS NULL OR it.topic_id=?)) "
        "WHERE rn<=? GROUP BY id ORDER BY MIN(rn), language IN ('arz','ar') DESC, views DESC LIMIT ?", (topic, topic, per_topic, limit)).fetchall()


def store_comment(con, c, video_row, m):
    text = c.get("text") or ""
    if len(normalize(text)) < 12 or is_spam(text):
        return None
    ids = m.match(text)
    q = is_question(text)
    if not ids and q:       # "how long until I can play?" belongs to the topic of its video
        ids = [r[0] for r in con.execute("SELECT topic_id FROM item_topics WHERE item_type='video' AND item_id=?", (video_row["id"],))]
    if not ids:
        return None
    t, lang = utcnow(), detect_language(text)
    cur = con.execute(
        "INSERT INTO discussions(source_id,platform,external_id,url,context_url,title,excerpt,language,intent,is_question,egypt_signal,published_at,published_precision,collected_at,last_seen) "
        "VALUES('youtube_comments','youtube',?,?,?,NULL,?,?,?,?,?,?,?,?,?) ON CONFLICT(platform,external_id) DO UPDATE SET last_seen=excluded.last_seen",
        (c["id"], f"{video_row['url']}&lc={c['id']}", video_row["url"], redact(excerpt(text)), lang, classify_intent(text), int(q), int(egypt_signal(text)),
         iso(parse(c.get("published"))), c.get("precision", "exact"), t, t))
    did, first = con.execute("SELECT id, collected_at=? FROM discussions WHERE platform='youtube' AND external_id=?", (t, c["id"])).fetchone()
    con.execute("INSERT OR REPLACE INTO discussion_metrics VALUES(?,?,?,?)", (did, t, _int(c.get("likes")), _int(c.get("replies"))))
    link(con, "discussion", did, ids)
    return bool(cur.rowcount and first)


def collect_comments(con, force=False, topic=None):
    cfg = config.settings()["youtube"]
    b, m = backend(), matcher()
    with Run(con, "youtube_comments", force, max_failures=6) as run:
        vids = pick_videos(con, topic, 400, 6 if topic else 4)
        if not vids:
            raise Skip("no videos collected yet")

        def one(v):
            for c in b.comments(v["external_id"], cfg["comments_per_video"]):
                r = store_comment(con, c, v, m)
                if r is not None:
                    run.count(r)
        for i, v in enumerate(run.units(vids, cfg["refresh_hours"] * 2, lambda v: v["external_id"])):
            if i >= cfg["max_comment_videos"]:
                break
            run.attempt(v["external_id"], lambda: one(v))
    return run


def collect_transcripts(con, force=False, topic=None):
    from youtube_transcript_api import YouTubeTranscriptApi
    from youtube_transcript_api import _errors as err
    cfg = config.settings()["youtube"]
    with Run(con, "youtube_transcripts", force) as run:
        vids = [v for v in pick_videos(con, topic, 400, 8 if topic else 4) if not con.execute("SELECT 1 FROM transcripts WHERE video_id=?", (v["id"],)).fetchone()]
        if not vids:
            raise Skip("no new videos to read")
        api = YouTubeTranscriptApi()

        def one(v):
            try:
                tr = api.list(v["external_id"]).find_transcript(["ar", "ar-EG", "en", "en-US", "en-GB"])
                text = " ".join(s.text for s in tr.fetch())
                row = (tr.language_code, int(tr.is_generated), text)
            except (err.TranscriptsDisabled, err.NoTranscriptFound, err.VideoUnavailable):
                row = (None, None, None)      # remembered as "no captions", so it is not asked again
            except err.CouldNotRetrieveTranscript as e:
                raise Blocked(f"YouTube refused captions: {type(e).__name__}") from e
            except Exception as e:
                if "Proxy" in repr(e):
                    raise Blocked("network refused www.youtube.com") from e
                raise
            con.execute("INSERT OR REPLACE INTO transcripts VALUES(?,?,?,?,?)", (v["id"], *row, utcnow()))
            run.count(row[2] is not None)
            import time
            time.sleep(cfg["pause_seconds"])
        for v in vids[:cfg["max_transcripts"]]:
            if run.stop:
                break
            run.attempt(v["external_id"], lambda: one(v))
    return run


def add_competitor(con, ref):
    """Mark a channel as a competitor. Accepts a channel id, URL or @handle."""
    m = re.search(r"(UC[\w-]{22})", ref)
    b = backend()
    if m:
        ext, title = m.group(1), None
    elif isinstance(b, ApiBackend):
        h = re.search(r"@([\w.\-]+)", ref)
        d = b._get("channels", part="id,snippet", forHandle=h.group(1) if h else ref)
        if not d.get("items"):
            raise SystemExit("Channel not found")
        ext, title = d["items"][0]["id"], d["items"][0]["snippet"]["title"]
    else:
        h = re.search(r"@([\w.\-]+)", ref)
        if not h and not re.fullmatch(r"[\w.\-]+", ref):
            raise SystemExit("Give a channel link, an @handle or a channel id (UC...).")
        try:
            d = b._extract(f"https://www.youtube.com/@{h.group(1) if h else ref}/videos", extract_flat=True, playlistend=1)
        except SourceError as e:
            raise SystemExit(f"Channel not found or not readable: {e}")
        ext, title = d["channel_id"], d.get("channel")
    t = utcnow()
    con.execute("INSERT INTO channels(external_id,title,url,is_competitor,first_seen,collected_at) VALUES(?,?,?,1,?,?) ON CONFLICT(external_id) DO UPDATE SET is_competitor=1",
                (ext, title, f"https://www.youtube.com/channel/{ext}", t, t))
    con.commit()
    return ext, title
