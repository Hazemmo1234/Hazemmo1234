"""YouTube through the official Data API v3 only (free key, public data, no Google login).

What this module may do is limited by YouTube's Developer Policies (updated 6 Nov 2026), section III.E.4:
- Data read with a key alone is deleted or refreshed within 30 days.
- API data may not be used to create new metrics or scores without YouTube's approval. So this data has its own file,
  data/youtube_api.db, which the scoring never reads. It is shown exactly as YouTube returned it, with its date.
Topics here mean "the search phrase that found this video". Nothing is inferred about a video or a commenter.
"""
import os
import re
import sqlite3

from .. import config, http, usage
from ..http import Blocked, SourceError
from ..text import detect_language, excerpt, is_spam, redact
from ..timeutil import days_ago, iso, parse, utcnow
from .base import Run, log

SOURCE = "Source: YouTube (YouTube Data API)"
RETENTION_DAYS = 30
WHY_NOT = ("Not calculated. YouTube's rules do not allow new metrics from its API data (outlier ratios, views per day, engagement rates, scores) "
           "without its approval. You see YouTube's own numbers instead.")
SCHEMA = """
CREATE TABLE IF NOT EXISTS channels(id TEXT PRIMARY KEY, title TEXT, country TEXT, subscribers INTEGER, views INTEGER, videos INTEGER, fetched_at TEXT);
CREATE TABLE IF NOT EXISTS followed(channel_id TEXT PRIMARY KEY, added_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS videos(id TEXT PRIMARY KEY, channel_id TEXT, channel TEXT, title TEXT, language TEXT, published_at TEXT, duration_s INTEGER, views INTEGER, likes INTEGER, comments INTEGER, fetched_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS found(topic_id TEXT NOT NULL, query TEXT NOT NULL, video_id TEXT NOT NULL, position INTEGER NOT NULL, fetched_at TEXT NOT NULL, PRIMARY KEY(topic_id, query, video_id));
CREATE TABLE IF NOT EXISTS comments(id TEXT PRIMARY KEY, video_id TEXT NOT NULL, text TEXT NOT NULL, likes INTEGER, published_at TEXT, fetched_at TEXT NOT NULL);
"""


def active():
    """With a key, the official API is the only YouTube route this tool uses."""
    return bool(os.environ.get("YOUTUBE_API_KEY"))


def backend():
    return ApiBackend(os.environ["YOUTUBE_API_KEY"], config.settings()["region"])


# --- storage ----------------------------------------------------------------
def db_path():
    return config.DATA / "youtube_api.db"


def connect():
    """Opening the file also deletes what is too old, so nothing outlives the limit just because no update ran."""
    config.DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db_path(), timeout=30)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    purge(con)
    return con


def purge(con):
    old = days_ago(RETENTION_DAYS)
    n = sum(con.execute(f"DELETE FROM {t} WHERE fetched_at<?", (old,)).rowcount for t in ("channels", "videos", "found", "comments"))
    n += con.execute("DELETE FROM comments WHERE video_id NOT IN (SELECT id FROM videos)").rowcount
    con.commit()
    if n:
        log.info("youtube_api: removed %d records older than %d days, as YouTube's policy requires", n, RETENTION_DAYS)
    return n


def drop_videos(con, ids):
    for i in ids:
        for t, k in (("videos", "id"), ("found", "video_id"), ("comments", "video_id")):
            con.execute(f"DELETE FROM {t} WHERE {k}=?", (i,))


def delete_data():
    """Everything read through the API. The channels you follow are your own list, but they go too."""
    had = db_path().exists()
    for s in ("", "-wal", "-shm", "-journal"):
        db_path().with_name(db_path().name + s).unlink(missing_ok=True)
    return had


def save_video(con, v):
    new = not con.execute("SELECT 1 FROM videos WHERE id=?", (v["id"],)).fetchone()
    con.execute("INSERT OR REPLACE INTO videos VALUES(?,?,?,?,?,?,?,?,?,?,?)", (v["id"], v["channel_id"], v["channel"], v["title"], detect_language(v["title"]), iso(parse(v["published"])),
                                                                          v["duration"], v["views"], v["likes"], v["comments"], utcnow()))
    return new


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


# --- the API ------------------------------------------------------------------
class KeyProblem(Blocked):
    """The API key itself does not work. The run stops: with a key set, public pages are never read instead."""


class QuotaReached(Blocked):
    """Today's free allowance is used. Wait for tomorrow; never switch to another route to get around it."""


def api_error(r, bucket):
    """Turn Google's error answer into one clear exception. Google's own text is not repeated: it can contain project details."""
    try:
        e = r.json().get("error", {})
    except (ValueError, AttributeError):
        e = {}
    if not isinstance(e, dict):
        e = {}
    reasons = {str(x.get("reason")) for x in (e.get("errors") or []) + (e.get("details") or []) if isinstance(x, dict) and x.get("reason")}
    msg = str(e.get("message", "")).lower()
    if (reasons & {"rateLimitExceeded", "userRateLimitExceeded", "RATE_LIMIT_EXCEEDED"} or r.status_code == 429) and "per day" not in msg and "quotaExceeded" not in reasons:
        return http.RateLimited("YouTube API asks to slow down")
    if reasons & {"quotaExceeded", "dailyLimitExceeded", "RATE_LIMIT_EXCEEDED", "rateLimitExceeded"}:
        return QuotaReached(f"YouTube API: today's free {'search ' if bucket == 'search' else ''}quota is used up. It resets at midnight Pacific time")
    if "commentsDisabled" in reasons:
        return SourceError("comments are disabled on this video")
    if reasons & {"accessNotConfigured", "SERVICE_DISABLED"}:
        return KeyProblem("the key works, but YouTube Data API v3 is not enabled in its Google Cloud project")
    if reasons & {"API_KEY_INVALID", "keyInvalid"} or "api key not valid" in msg:
        return KeyProblem("Google says this API key is not valid. Check YOUTUBE_API_KEY in .env")
    if any("BLOCKED" in x or x == "ipRefererBlocked" for x in reasons):
        return KeyProblem("the key's restrictions refuse this use. Restrict it to YouTube Data API v3, with no website or IP restriction that excludes this computer")
    if r.status_code in (401, 403) and bucket != "comments":
        return KeyProblem(f"YouTube API refused the key ({r.status_code} {', '.join(sorted(reasons)) or 'no reason given'})")
    return SourceError(f"YouTube API answered {r.status_code} ({', '.join(sorted(reasons)) or 'no reason given'})")


class ApiBackend:
    name = "youtube_api"

    def __init__(self, key, region):
        self.key, self.region = key, region

    def _get(self, path, **params):
        bucket = "search" if path == "search" else "general"
        if usage.used("youtube", bucket) >= usage.caps()[bucket]:
            raise QuotaReached(f"this tool's own daily limit for {'searches' if bucket == 'search' else 'units'} is reached ({usage.caps()[bucket]:,}). It continues tomorrow")
        usage.add("youtube", bucket, path)       # counted first: Google charges failed requests too
        # The key travels in a header, so it never appears in an address or a log.
        r = http.get(f"https://www.googleapis.com/youtube/v3/{path}", {k: v for k, v in params.items() if v is not None}, pause=0.15, headers={"X-Goog-Api-Key": self.key}, raw=True)
        if r.status_code != 200:
            raise api_error(r, "comments" if path == "commentThreads" else bucket)
        return r.json()

    def _videos(self, ids):
        out = []
        for i in range(0, len(ids), 50):
            for v in self._get("videos", part="snippet,statistics,contentDetails", id=",".join(ids[i:i + 50]), maxResults=50).get("items", []):
                sn, st = v["snippet"], v.get("statistics", {})
                # A count the owner hides is absent from the answer. It stays None, never 0.
                out.append({"id": v["id"], "title": sn["title"], "description": sn.get("description"), "channel_id": sn["channelId"], "channel": sn["channelTitle"],
                            "published": sn["publishedAt"], "precision": "exact", "duration": duration_seconds(v.get("contentDetails", {}).get("duration")),
                            "views": _int(st.get("viewCount")), "likes": _int(st.get("likeCount")), "comments": _int(st.get("commentCount"))})
        return out

    def search(self, q, n, lang):
        d = self._get("search", part="id", q=q, type="video", maxResults=min(n, 50), regionCode=self.region, relevanceLanguage="en" if lang == "en" else "ar")
        return self._videos([i["id"]["videoId"] for i in d.get("items", []) if i["id"].get("videoId")])

    def details(self, ids):
        return self._videos(ids)

    def find_channel(self, ref):
        """Channel id and title from a UC id, a link or a @handle."""
        m, h = re.search(r"UC[\w-]{22}", ref), re.search(r"@([^/?\s]+)", ref)
        d = self._get("channels", part="snippet", **({"id": m.group(0)} if m else {"forHandle": h.group(1) if h else ref.strip()}))
        if not d.get("items"):
            raise SourceError("channel not found")
        return d["items"][0]["id"], d["items"][0]["snippet"]["title"]

    @staticmethod
    def _channel(c):
        st = c.get("statistics", {})
        return {"country": c["snippet"].get("country"), "title": c["snippet"]["title"], "subscribers": None if st.get("hiddenSubscriberCount") else _int(st.get("subscriberCount")),
                "views": _int(st.get("viewCount")), "videos": _int(st.get("videoCount"))}

    def channels(self, ids):
        return {c["id"]: self._channel(c) for c in self._get("channels", part="snippet,statistics", id=",".join(ids), maxResults=50).get("items", [])}

    def channel(self, ext, n):
        d = self._get("channels", part="snippet,statistics,contentDetails", id=ext)
        if not d.get("items"):
            raise SourceError("channel not found")
        c = d["items"][0]
        info = self._channel(c)
        ids, token = [], None
        while len(ids) < n:
            pl = self._get("playlistItems", part="contentDetails", playlistId=c["contentDetails"]["relatedPlaylists"]["uploads"], maxResults=min(n - len(ids), 50), pageToken=token)
            ids += [i["contentDetails"]["videoId"] for i in pl.get("items", [])]
            token = pl.get("nextPageToken")
            if not token:
                break
        return info, self._videos(ids)

    def comments(self, vid, n):
        d = self._get("commentThreads", part="snippet", videoId=vid, maxResults=min(n, 100), order="relevance", textFormat="plainText")
        return [{"id": i["id"], "text": i["snippet"]["topLevelComment"]["snippet"]["textDisplay"], "likes": i["snippet"]["topLevelComment"]["snippet"].get("likeCount"),
                 "replies": i["snippet"].get("totalReplyCount"), "published": i["snippet"]["topLevelComment"]["snippet"]["publishedAt"], "precision": "exact"} for i in d.get("items", [])]


# --- collection -------------------------------------------------------------
def collect(con, force=False, topic=None):
    """con is the research database: only the keyword list and the run log are used from it."""
    cfg, b, y = config.settings()["youtube"], backend(), connect()
    from ..accounts import own_youtube_id
    mine = own_youtube_id()
    with Run(con, "youtube_api", force) as run:
        qs = con.execute("SELECT k.* FROM keywords k JOIN topics t ON t.id=k.topic_id WHERE k.probe=1 AND t.active=1 AND (? IS NULL OR t.id=?) "
                         "ORDER BY CASE k.language WHEN 'arz' THEN 0 WHEN 'en' THEN 1 ELSE 2 END, t.fit DESC, k.id", (topic, topic)).fetchall()
        used_up = []

        def search(k):
            try:
                got = b.search(k["text"], cfg["results_per_query"], k["language"])
            except QuotaReached:
                used_up.append(1)
                raise
            with y:
                y.execute("DELETE FROM found WHERE topic_id=? AND query=?", (k["topic_id"], k["text"]))
                for i, v in enumerate(got):
                    run.count(save_video(y, v))
                    y.execute("INSERT OR REPLACE INTO found VALUES(?,?,?,?,?)", (k["topic_id"], k["text"], v["id"], i + 1, utcnow()))
        room = min(cfg["max_queries"], usage.caps()["search"] - usage.used("youtube", "search"))
        for i, k in enumerate(run.units(qs, cfg["refresh_hours"], lambda k: "search|" + k["topic_id"] + "|" + k["norm"])):
            if i >= room:
                break
            run.attempt("search|" + k["topic_id"] + "|" + k["norm"], lambda: search(k))
            if used_up:         # channels and videos have their own allowance, so they still run
                run.stop = False
                break

        def channel(ext):
            info, vids = b.channel(ext, cfg["baseline_videos"])
            with y:
                y.execute("INSERT OR REPLACE INTO channels VALUES(?,?,?,?,?,?,?)", (ext, info["title"], info["country"], info["subscribers"], info["views"], info["videos"], utcnow()))
                for v in vids:
                    run.count(save_video(y, v))
        for ext in run.units([c for c in followed(con, y) if c != mine], cfg["channel_refresh_hours"], lambda c: "channel|" + c):
            run.attempt("channel|" + ext, lambda: channel(ext))

        # Current numbers for everything stored: 50 videos or channels for 1 unit
        old = days_ago(cfg["stats_refresh_hours"] / 24)
        due = [r[0] for r in y.execute("SELECT id FROM videos WHERE fetched_at<? ORDER BY fetched_at", (old,))]

        def refresh(ids):
            got = b.details(ids)
            with y:
                for v in got:
                    run.count(save_video(y, v))
                drop_videos(y, set(ids) - {v["id"] for v in got})      # deleted or private on YouTube, so deleted here
        for i in range(0, len(due), 50):
            if not run.stop:
                run.attempt(f"refresh|{i // 50}", lambda: refresh(due[i:i + 50]))
        chans = [r[0] for r in y.execute("SELECT DISTINCT channel_id FROM videos WHERE channel_id NOT IN (SELECT id FROM channels WHERE fetched_at>=?)", (old,))]

        def names(ids):
            with y:
                for i, c in b.channels(ids).items():
                    y.execute("INSERT OR REPLACE INTO channels VALUES(?,?,?,?,?,?,?)", (i, c["title"], c["country"], c["subscribers"], c["views"], c["videos"], utcnow()))
        for i in range(0, len(chans), 50):
            if not run.stop:
                run.attempt(f"channels|{i // 50}", lambda: names(chans[i:i + 50]))
    purge(y)
    y.close()
    return run


def collect_comments(con, force=False, topic=None):
    """Top comments under the first results of each search. Authors are never stored."""
    cfg, b, y = config.settings()["youtube"], backend(), connect()
    with Run(con, "youtube_comments", force, max_failures=6) as run:
        vids = [r[0] for r in y.execute("SELECT f.video_id FROM found f JOIN videos v ON v.id=f.video_id WHERE (? IS NULL OR f.topic_id=?) AND IFNULL(v.comments,0)>0 "
                                        "GROUP BY f.video_id ORDER BY MIN(f.position), MAX(v.language IN ('ar','arz')) DESC", (topic, topic))]

        def one(vid):
            got = b.comments(vid, cfg["comments_per_video"])
            with y:
                y.execute("DELETE FROM comments WHERE video_id=?", (vid,))       # comments deleted on YouTube are deleted here
                for c in got:
                    if (c["text"] or "").strip() and not is_spam(c["text"]):
                        y.execute("INSERT OR REPLACE INTO comments VALUES(?,?,?,?,?,?)", (c["id"], vid, redact(excerpt(c["text"])), c["likes"], iso(parse(c["published"])), utcnow()))
                        run.count(True)
        for i, vid in enumerate(run.units(vids, cfg["refresh_hours"] * 2, str)):
            if i >= cfg["max_comment_videos"]:
                break
            run.attempt(vid, lambda: one(vid))
    y.close()
    return run


def followed(con, y):
    """Channels you chose, with a key or before you had one. Only their ids are shared."""
    return list(dict.fromkeys([r[0] for r in y.execute("SELECT channel_id FROM followed ORDER BY added_at")] + [r[0] for r in con.execute("SELECT external_id FROM channels WHERE is_competitor=1")]))


def follow(ref):
    from ..accounts import own_youtube_id
    try:
        ext, title = backend().find_channel(ref)
    except SourceError as e:
        raise SystemExit(f"Channel not found or not readable: {e}")
    if ext == own_youtube_id():
        raise SystemExit("That is your own channel. It has its own section and is never listed as a competitor.")
    y = connect()
    with y:
        y.execute("INSERT OR IGNORE INTO followed VALUES(?,?)", (ext, utcnow()))
    y.close()
    return ext, title


# --- reading: values as YouTube returned them -------------------------------
def videos(topic=None):
    y = connect()
    rows = [dict(r) for r in y.execute(
        "SELECT v.*, c.subscribers, c.id IN (SELECT channel_id FROM followed) followed, (SELECT GROUP_CONCAT(DISTINCT query) FROM found WHERE video_id=v.id) found_by, (SELECT GROUP_CONCAT(DISTINCT topic_id) FROM found WHERE video_id=v.id) topics "
        "FROM videos v LEFT JOIN channels c ON c.id=v.channel_id WHERE (? IS NULL OR v.id IN (SELECT video_id FROM found WHERE topic_id=?)) ORDER BY v.views DESC", (topic, topic))]
    y.close()
    for r in rows:
        r["url"], r["channel_url"] = f"https://www.youtube.com/watch?v={r['id']}", f"https://www.youtube.com/channel/{r['channel_id']}"
    return rows


def channels():
    y = connect()
    rows = [{**dict(r), "url": f"https://www.youtube.com/channel/{r['id']}"} for r in y.execute("SELECT c.*, c.id IN (SELECT channel_id FROM followed) followed FROM channels c ORDER BY followed DESC, title")]
    y.close()
    return rows


def comments(topic=None):
    y = connect()
    rows = [{**dict(r), "url": f"https://www.youtube.com/watch?v={r['video_id']}&lc={r['id']}"} for r in y.execute(
        "SELECT c.*, v.title video FROM comments c JOIN videos v ON v.id=c.video_id WHERE (? IS NULL OR c.video_id IN (SELECT video_id FROM found WHERE topic_id=?)) ORDER BY c.published_at DESC", (topic, topic))]
    y.close()
    return rows


def test_connection():
    """Live check of the key: 1 search and 3 units. Prints no key."""
    if not active():
        raise SystemExit("No key yet. Save it with: ./ci youtube key")
    b = backend()
    out, vids = [], []

    def step(name, fn):
        try:
            out.append((name, True, fn()))
        except SourceError as e:
            out.append((name, False, str(e)))
        return out[-1][1]

    def search():
        vids.extend(b.search("تمارين خشونة الركبة", 5, "ar"))
        full = sum(v["views"] is not None and v["duration"] is not None and bool(v["published"]) for v in vids)
        if not vids:
            raise SourceError("the search returned nothing")
        return f"{len(vids)} videos, {full} with date, duration and views"
    if step("Key accepted", lambda: f"{len(b._get('videos', part='id', id='jNQXAC9IVRw')['items'])} test video read") and step("Arabic search", search):
        step("Channel", lambda: f"\"{b._get('channels', part='snippet,statistics', id=vids[0]['channel_id'])['items'][0]['snippet']['title']}\" read")
        step("Comments", lambda: f"{len(b.comments(max(vids, key=lambda v: v['comments'] or 0)['id'], 5))} comments read")
    return out
