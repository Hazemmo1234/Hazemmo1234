"""Official YouTube and Instagram integrations, offline. Every answer here is synthetic and shaped like the official docs."""
import json
import logging
import os
import sqlite3
import stat
import subprocess
import sys
from datetime import timedelta

import pytest

from engine import accounts, config, db, http, instagram, report, safety, signals, timeutil, usage
from engine.collectors import youtube, youtube_api

TOKEN = "IGAA" + "x9Q" * 30
KEY = "AIza" + "S" * 35


class R:
    def __init__(self, body, status=200, headers=None):
        self.body, self.status_code, self.headers = body, status, headers or {}

    def json(self):
        return self.body


@pytest.fixture(autouse=True)
def private(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA", tmp_path)
    monkeypatch.setattr(config, "PRIVATE", tmp_path / "private")
    for k in ("INSTAGRAM_ACCOUNT_ID", "INSTAGRAM_USERNAME", "INSTAGRAM_REDIRECT_URI", "YOUTUBE_CHANNEL", "YOUTUBE_API_KEY"):
        monkeypatch.delenv(k, raising=False)


def ago(d):
    return timeutil.iso(timeutil.now() - timedelta(days=d))


def yt_error(reason, status=403, message=""):
    return R({"error": {"code": status, "message": message, "errors": [{"reason": reason}]}}, status)


# --- YouTube API ------------------------------------------------------------
@pytest.mark.parametrize("answer,kind", [
    (yt_error("quotaExceeded"), youtube_api.QuotaReached), (yt_error("accessNotConfigured"), youtube_api.KeyProblem), (yt_error("rateLimitExceeded"), http.RateLimited),
    (yt_error("badRequest", 400, "API key not valid. Please pass a valid API key."), youtube_api.KeyProblem), (yt_error("commentsDisabled"), http.SourceError), (R("<html>", 502), http.SourceError),
    (R({"error": {"message": "x", "details": [{"reason": "API_KEY_SERVICE_BLOCKED"}]}}, 403), youtube_api.KeyProblem)])
def test_youtube_errors_are_told_apart(answer, kind):
    assert type(youtube_api.api_error(answer, "general")) is kind


def test_quota_buckets_and_own_limit(monkeypatch):
    calls = []
    monkeypatch.setattr(http, "get", lambda url, params=None, **k: calls.append((url, params, k["headers"])) or R({"items": []}))
    b = youtube_api.ApiBackend(KEY, "EG")
    b.search("x", 5, "ar")
    b.details(["a" * 11] * 120)
    assert usage.used("youtube", "search") == 1 and usage.used("youtube", "general") == 3      # 120 ids = 3 batches
    assert all(KEY not in u + json.dumps(p) for u, p, _ in calls) and calls[0][2]["X-Goog-Api-Key"] == KEY
    monkeypatch.setattr(usage, "caps", lambda: {"search": 1, "general": 3})
    for fn in (lambda: b.search("x", 5, "ar"), lambda: b.details(["a" * 11])):
        with pytest.raises(youtube_api.QuotaReached):
            fn()
    assert len(calls) == 4 and "Searches: 1 used" in usage.youtube_report()


def test_hidden_counts_stay_missing(monkeypatch):
    item = {"id": "a" * 11, "snippet": {"title": "t", "channelId": "UC" + "a" * 22, "channelTitle": "c", "publishedAt": ago(3)}, "statistics": {"viewCount": "7"}, "contentDetails": {"duration": "PT1M5S"}}
    monkeypatch.setattr(http, "get", lambda *a, **k: R({"items": [item]}))
    v = youtube_api.ApiBackend(KEY, "EG").details(["a" * 11])[0]
    assert (v["views"], v["likes"], v["comments"], v["duration"]) == (7, None, None, 65)


@pytest.fixture
def research(tmp_path, monkeypatch):
    """A research database with old keyless rows, opened with an API key set."""
    p = tmp_path / "research.db"
    con = db.connect(p)
    db.sync_topics(con)
    m = db.matcher()
    for i, v in enumerate([1000] * 7 + [90_000]):
        youtube.store_video(con, {"id": f"k{i:010d}", "title": "وجع الركبة", "channel_id": "UC" + "k" * 22, "channel": "OldKeyless", "views": v, "published": ago(40 + i), "precision": "exact", "duration": 300}, "youtube_keyless", m)
    con.commit()
    con.close()
    monkeypatch.setattr(config, "DB_PATH", p)
    monkeypatch.setenv("YOUTUBE_API_KEY", KEY)
    return db.connect(p)


def item(i, views=99, ch="b"):
    return {"id": i, "snippet": {"title": "وجع الركبة الرسمي", "channelId": "UC" + ch * 22, "channelTitle": "c", "publishedAt": ago(9)}, "statistics": {"viewCount": str(views), "commentCount": "3"}, "contentDetails": {"duration": "PT1M30S"}}


class YT:
    """Answers like youtube.googleapis.com. `gone` videos no longer exist."""

    def __init__(self, fail=None):
        self.fail, self.gone, self.calls = fail or {}, set(), []

    def __call__(self, url, params=None, **k):
        path = url.rsplit("/", 1)[1]
        self.calls.append(path)
        if path in self.fail:
            return self.fail[path]
        if path == "search":
            return R({"items": [{"id": {"videoId": "b" * 11}}, {"id": {"videoId": "d" * 11}}]})
        if path == "videos":
            return R({"items": [item(i) for i in params["id"].split(",") if i not in self.gone]})
        if path == "channels":
            return R({"items": [{"id": i, "snippet": {"title": "قناة"}, "statistics": {"subscriberCount": "500", "viewCount": "9", "videoCount": "2"}, "contentDetails": {"relatedPlaylists": {"uploads": "UU"}}} for i in params.get("id", "UC" + "b" * 22).split(",")]})
        if path == "commentThreads":
            return R({"items": [{"id": "c1" + params["videoId"], "snippet": {"topLevelComment": {"snippet": {"textDisplay": "امتى ارجع العب؟ 01012345678", "likeCount": 2, "publishedAt": ago(2), "authorDisplayName": "Private Person"}}}}]})
        return R({"items": [{"contentDetails": {"videoId": "m" * 11}}]})


def test_api_data_never_reaches_scores_reports_or_backups(research, tmp_path, monkeypatch):
    from engine import scoring
    con, yt = research, YT()
    monkeypatch.setattr(http, "get", yt)
    before = con.execute("SELECT COUNT(*) FROM videos").fetchone()[0]
    assert youtube.collect(con, topic="knee_pain").status == "ok" and youtube.collect_comments(con, topic="knee_pain").status == "ok"
    v = youtube_api.videos("knee_pain")
    assert [x["views"] for x in v] == [99, 99] and v[0]["found_by"] and not {"ratio", "views_per_day", "engagement_rate", "outlier"} & set(v[0])
    assert youtube_api.comments("knee_pain")[0]["text"].endswith("[number]") and youtube_api.channels()[0]["subscribers"] == 500
    assert "Private Person" not in "\n".join(youtube_api.connect().iterdump())
    assert con.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == before == 8        # the research file got nothing and lost nothing
    scoring.analyze(con)
    text = report.weekly(con) + "\n".join(r[0] for r in con.execute("SELECT signals_json FROM opportunities"))
    assert "الرسمي" not in text and "OldKeyless" not in text and "k0000000007" not in text
    parts = {r["component"]: r for r in con.execute("SELECT s.* FROM scores s JOIN opportunities o ON o.id=s.opportunity_id WHERE o.key='topic:knee_pain'")}
    assert parts["content_gap"]["points"] is None and "YouTube's rules" in parts["content_gap"]["explanation"] and "YouTube's rules" in parts["engagement"]["explanation"]
    import gzip
    assert "الرسمي".encode() not in gzip.open(db.backup(con, tmp_path / "b.db.gz")).read()
    monkeypatch.delenv("YOUTUBE_API_KEY")                                                  # old rows were only hidden
    assert any(x["outlier"] for x in signals.outliers(db.connect()))


@pytest.mark.parametrize("answer,status", [(yt_error("keyInvalid", 400), "failed"), (yt_error("quotaExceeded"), "failed")])
def test_no_other_route_is_used_when_the_api_refuses(research, monkeypatch, answer, status):
    monkeypatch.setattr(youtube.KeylessBackend, "_extract", lambda *a, **k: pytest.fail("public pages were read"))
    monkeypatch.setattr(http, "get", lambda *a, **k: answer)
    assert youtube.collect(research, topic="knee_pain").status == status
    with pytest.raises(SystemExit):
        youtube.add_competitor(research, "@someone")
    monkeypatch.setenv("YOUTUBE_CHANNEL", "@me")
    assert accounts.collect_youtube() == "failed"


def test_undocumented_routes_are_off_with_a_key(research, monkeypatch):
    from engine.collectors import search
    asked = []
    monkeypatch.setattr(http, "get", lambda url, params=None, **k: asked.append(params) or type("X", (), {"content": b'["x",["knee pain exercise"]]'})())
    runs = search.collect_suggest(research, topic="knee_pain")
    assert asked and not any("ds" in p for p in asked) and runs[1].status == "skipped"
    assert youtube.collect_transcripts(research).status == "skipped"


def test_videos_are_refreshed_and_removed_ones_deleted(research, monkeypatch):
    yt = YT()
    monkeypatch.setattr(http, "get", yt)
    youtube.collect(research, topic="knee_pain")
    y = youtube_api.connect()
    y.execute("UPDATE videos SET fetched_at=?", (ago(10),))
    y.commit()
    yt.fail, yt.gone = {"search": yt_error("quotaExceeded")}, {"d" * 11}
    run = youtube.collect(research, force=True, topic="knee_pain")        # searches are used up, the refresh still runs
    assert run.status == "partial" and [(v["id"], v["fetched_at"] > ago(1)) for v in youtube_api.videos()] == [("b" * 11, True)]


def test_api_data_is_deleted_after_30_days(research, monkeypatch):
    monkeypatch.setattr(http, "get", YT())
    youtube.collect(research, topic="knee_pain")
    youtube.collect_comments(research, topic="knee_pain")
    monkeypatch.setenv("YOUTUBE_CHANNEL", "@me")
    accounts.collect_youtube()
    y = youtube_api.connect()
    for t in ("videos", "channels", "found", "comments"):
        y.execute(f"UPDATE {t} SET fetched_at=?", (ago(31),))
    y.commit()
    a = accounts.connect()
    a.execute("UPDATE account_snapshots SET taken_at=?", (ago(31),))
    a.commit()
    y, a = youtube_api.connect(), accounts.connect()                       # opening is enough, no update has to run
    assert all(y.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0 for t in ("videos", "channels", "found", "comments"))
    assert a.execute("SELECT COUNT(*) FROM account_snapshots").fetchone()[0] == 0
    assert youtube_api.delete_data() and not youtube_api.db_path().exists()


def test_own_videos_are_not_rated_with_api_data(monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", KEY)
    monkeypatch.setenv("YOUTUBE_CHANNEL", "@me")
    vids = [{"id": f"m{i:010d}", "title": "t", "views": 9000 if i == 3 else 10, "likes": None, "comments": 1, "published": ago(10 + i), "precision": "exact", "duration": 50} for i in range(9)]
    monkeypatch.setattr(youtube_api.ApiBackend, "find_channel", lambda s, r: ("UC" + "h" * 22, "Me"))
    monkeypatch.setattr(youtube_api.ApiBackend, "channel", lambda s, e, n: ({"title": "Me", "subscribers": None, "views": 5, "videos": 9}, vids))
    assert accounts.collect_youtube() == "ok"
    con = accounts.connect()
    p = accounts.posts(con, "youtube")
    assert len(p) == 9 and all(x["ratio"] is None and "not calculated" in x["verdict"] for x in p)
    copy = sqlite3.connect(accounts.backup(con))
    assert copy.execute("SELECT COUNT(*) FROM media_snapshots").fetchone()[0] == copy.execute("SELECT COUNT(*) FROM media").fetchone()[0] == 0


def test_key_is_saved_privately_and_keeps_other_lines(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / ".env").write_text("# note\nYOUTUBE_API_KEY=\nOTHER=1\n")
    monkeypatch.setenv("YOUTUBE_API_KEY", "")
    config.save_env("YOUTUBE_API_KEY", "zz-new-secret-value")
    assert (tmp_path / ".env").read_text() == "# note\nYOUTUBE_API_KEY=zz-new-secret-value\nOTHER=1\n"
    assert stat.S_IMODE((tmp_path / ".env").stat().st_mode) == 0o600 and safety.scrub("x zz-new-secret-value") == "x [hidden]"


@pytest.mark.parametrize("section", ["Competitor Intelligence", "Rehabilitation questions", "My YouTube Performance"])
def test_dashboard_with_api_key(research, monkeypatch, section):
    from streamlit.testing.v1 import AppTest
    from engine import scoring
    monkeypatch.setattr(http, "get", YT())
    monkeypatch.setenv("YOUTUBE_CHANNEL", "@me")
    youtube.collect(research, topic="knee_pain")
    youtube.collect_comments(research, topic="knee_pain")
    accounts.collect_youtube()
    monkeypatch.setenv("YOUTUBE_CHANNEL", "UC" + "z" * 22) if section != "My YouTube Performance" else None
    scoring.analyze(research)
    at = AppTest.from_file(str(config.ROOT / "dashboard" / "app.py"), default_timeout=120).run()
    at.sidebar.radio[0].set_value(section).run()
    assert not at.exception, at.exception
    text = " ".join(str(e.value) for k in ("markdown", "caption", "info", "metric") for e in getattr(at, k))
    cols = {c for d in at.dataframe for c in d.value.columns}
    assert "YouTube Data API" in text and at.dataframe and KEY not in text and not {"ratio", "strength", "eng", "views_per_day", "verdict"} & cols


def test_migration_backs_up_and_labels(tmp_path):
    p = tmp_path / "old.db"
    con = db.connect(p)
    db.sync_topics(con)
    youtube.store_video(con, {"id": "o" * 11, "title": "وجع الركبة", "channel_id": "UC" + "d" * 22, "views": 5}, "youtube_keyless", db.matcher())
    con.executescript("DROP VIEW v_video_latest; DROP VIEW v_discussion_latest; ALTER TABLE video_metrics DROP COLUMN source_id; ALTER TABLE videos DROP COLUMN last_source_id; "
                      "ALTER TABLE videos DROP COLUMN api_checked_at; ALTER TABLE channels DROP COLUMN source_id; ALTER TABLE discussions DROP COLUMN via; PRAGMA user_version=0;")
    con.close()
    con = db.connect(p)
    assert [tuple(r) for r in con.execute("SELECT views, metrics_source FROM v_video_latest")] == [(5, "youtube_keyless")]
    copy, = (tmp_path / "backups").glob("old_before_v2_*.db")
    assert sqlite3.connect(copy).execute("SELECT views FROM video_metrics").fetchone()[0] == 5
    db.connect(p)
    assert len(list((tmp_path / "backups").glob("*.db"))) == 1       # runs once


def test_noisy_channel_needs_more_than_a_ratio(tmp_path):
    con = db.connect(tmp_path / "r.db")
    db.sync_topics(con)
    m = db.matcher()
    for ch, base in (("e", [1000, 1100, 900, 1050, 950, 1000]), ("f", [20, 60000, 300, 9000, 1000, 1000])):
        for i, v in enumerate([*base, 5000]):
            youtube.store_video(con, {"id": f"{ch}{i:010d}", "title": "وجع الركبة", "channel_id": "UC" + ch * 22, "views": v, "published": ago(40 + i), "precision": "exact", "duration": 300}, "youtube_keyless", m)
    o = {v["external_id"]: v for v in signals.outliers(con, "knee_pain")}
    assert o["e0000000006"]["outlier"] and o["e0000000006"]["strength"] == "weak baseline"
    assert o["f0000000006"]["ratio"] >= 3 and not o["f0000000006"]["outlier"]


def test_own_channel_is_not_a_competitor(tmp_path, monkeypatch):
    con = db.connect(tmp_path / "r.db")
    db.sync_topics(con)
    youtube.store_video(con, {"id": "g" * 11, "title": "وجع الركبة", "channel_id": "UC" + "g" * 22, "views": 5}, "youtube_keyless", db.matcher())
    assert len(signals.outliers(con)) == 1 == len(signals.channel_table(con))
    monkeypatch.setenv("YOUTUBE_CHANNEL", "https://www.youtube.com/channel/UC" + "g" * 22)
    assert signals.outliers(con) == [] == signals.channel_table(con)


def test_own_youtube_collection(monkeypatch):
    monkeypatch.setenv("YOUTUBE_CHANNEL", "@me")
    vids = [{"id": f"m{i:010d}", "title": "t", "views": 10 + i, "likes": None, "comments": 1, "published": ago(10 + i), "precision": "exact", "duration": 50} for i in range(3)]
    fake = type("B", (), {"name": "youtube_keyless", "find_channel": lambda s, r: ("UC" + "h" * 22, "Me"), "channel": lambda s, e, n: ({"title": "Me", "subscribers": None, "views": 5, "videos": 3}, vids)})()
    monkeypatch.setattr(youtube, "KeylessBackend", lambda region: fake)
    assert accounts.collect_youtube() == "ok" and accounts.own_youtube_id() == "UC" + "h" * 22
    con = accounts.connect()
    assert {r[0] for r in con.execute("SELECT DISTINCT metric FROM media_snapshots")} == {"views", "comments"}      # likes were not returned
    assert not con.execute("SELECT 1 FROM account_snapshots WHERE metric='followers'").fetchone()


# --- Instagram --------------------------------------------------------------
class Meta:
    """Answers like graph.instagram.com. `deny` lists features without permission."""

    def __init__(self, posts=8, deny=(), unsupported=(), silent=()):
        self.deny, self.unsupported, self.silent, self.calls, self.views = set(deny), set(unsupported), set(silent), [], {}
        self.posts = [{"id": str(100 + i), "caption": "تمرين الركبة", "media_type": "VIDEO", "media_product_type": "REELS", "permalink": f"https://www.instagram.com/reel/{i}/", "timestamp": ago(10 + i), "like_count": 5, "comments_count": 2} for i in range(posts)]

    def err(self, code, msg="no"):
        return R({"error": {"message": msg, "code": code}}, 400)

    def __call__(self, url, params=None, headers=None, data=None, **k):
        p = params or {}
        self.calls.append((url, dict(p), headers))
        path = url.split("/v27.0/")[1]
        if path == "me":
            return R({"data": [{"user_id": "17", "username": "hazemmohamed.rehab", "account_type": "BUSINESS", "followers_count": 900, "media_count": len(self.posts)}]})
        if path == "me/media":
            i = int(p.get("after") or 0)
            page = self.posts[i:i + 5]
            more = i + 5 < len(self.posts)
            return R({"data": page, "paging": {"cursors": {"after": str(i + 5)}, **({"next": "https://graph.instagram.com/next?access_token=" + TOKEN} if more else {})}})
        if path.endswith("/comments"):
            return self.err(10) if "comments" in self.deny else R({"data": [{"id": "c1" + path, "text": "الركبة بتوجعني بعد كام يوم ارجع العب؟ كلمني 01012345678", "timestamp": ago(1), "username": "someone_private"},
                                                                          {"id": "c2" + path, "text": "هل عندك نفس المشكلة؟ ابعت START", "timestamp": ago(1), "username": "hazemmohamed.rehab"}]})
        if "insights" in self.deny:
            return self.err(10)
        ask = p["metric"].split(",")
        if set(ask) & self.unsupported:
            return self.err(100, "metric not supported")
        mid = path.split("/")[0]
        return R({"data": [{"name": m, "values": [{"value": self.views.get(mid, 1000) if m == "views" else 50}]} if mid != "me" else {"name": m, "total_value": {"value": 70}} for m in ask if m not in self.silent]})


@pytest.fixture
def token():
    instagram.save_token({"access_token": TOKEN, "obtained_at": timeutil.utcnow(), "expires_at": ago(-59), "username": "hazemmohamed.rehab", "features": ["insights", "comments"]})


def test_token_file_is_private_and_ignored_by_git(token):
    assert stat.S_IMODE(os.stat(instagram.token_file()).st_mode) == 0o600 and stat.S_IMODE(os.stat(config.PRIVATE).st_mode) == 0o700
    for f in (".env.local", ".env.tmp", ".env.bak", "data/youtube_api.db", "copy.db", "instagram_token.json", ".streamlit/secrets.toml", "data/private/instagram_token.json", "data/private/accounts.db", ".env", "data/research.db", "data/api_usage.db", "logs/x.log", "reports/x.md"):
        assert subprocess.run(["git", "check-ignore", "-q", f], cwd=config.ROOT).returncode == 0, f


def test_collect_and_history(token, monkeypatch):
    m = Meta(silent=["saved"])
    m.views["100"] = 9000
    monkeypatch.setattr(http, "get", m)
    assert instagram.collect() == "ok"
    con = accounts.connect()
    assert con.execute("SELECT COUNT(*) FROM media").fetchone()[0] == 8
    assert not con.execute("SELECT 1 FROM media_snapshots WHERE metric='saved'").fetchone()       # not returned, so no row and no zero
    assert con.execute("SELECT COUNT(DISTINCT day) FROM account_days").fetchone()[0] == 28
    p = {x["external_id"]: x for x in accounts.posts(con, "instagram")}
    assert p["100"]["verdict"] == "unusually strong" and p["100"]["ratio"] == 9 and p["101"]["verdict"] == "normal" and p["100"]["save_rate"] is None
    q = accounts.questions(con)
    texts = " ".join(r[0] for r in con.execute("SELECT text FROM comments"))
    assert q["total"] == 8 and q["groups"][0]["posts"] == 8 and "[number]" in texts and "START" not in texts
    dump = "\n".join(con.iterdump())
    assert "someone_private" not in dump and TOKEN not in dump
    # second visit: nothing is due, then a forced one adds a snapshot instead of replacing
    n = len(m.calls)
    instagram.collect()
    assert not any("/insights" in u and "/me/" not in u for u, _, _ in m.calls[n:])
    con.execute("UPDATE media_snapshots SET taken_at=?", (ago(1),))
    con.commit()
    m.views["100"] = 9500
    instagram.collect(force=True)
    assert [r[0] for r in con.execute("SELECT value FROM media_snapshots s JOIN media m ON m.id=s.media_id WHERE m.external_id='100' AND metric='views' ORDER BY taken_at")] == [9000, 9500]
    assert all(TOKEN not in u + json.dumps(p) and h["Authorization"] == f"Bearer {TOKEN}" for u, p, h in m.calls)
    assert instagram.status()["connected"] and TOKEN not in json.dumps(instagram.status(), default=str)


def test_unsupported_metric_costs_only_itself(token, monkeypatch):
    monkeypatch.setattr(http, "get", Meta(unsupported=["reels_skip_rate"]))
    assert instagram.collect() == "ok"
    con = accounts.connect()
    got = {r[0] for r in con.execute("SELECT DISTINCT metric FROM media_snapshots")}
    assert "views" in got and "reels_skip_rate" not in got
    assert con.execute("SELECT status FROM notes WHERE item='metric reels_skip_rate (reels)'").fetchone()[0] == "unavailable"


def test_missing_permissions_are_reported(token, monkeypatch):
    monkeypatch.setattr(http, "get", Meta(deny=["insights", "comments"]))
    assert instagram.collect() == "partial"
    con = accounts.connect()
    notes = {r["item"]: r["status"] for r in con.execute("SELECT * FROM notes")}
    assert notes["instagram_business_manage_insights"] == notes["instagram_business_manage_comments"] == "not granted" and notes["instagram_business_basic"] == "working"
    p = accounts.posts(con, "instagram")[0]
    assert p["metrics"] == {"likes": 5, "comments": 2} and p["verdict"] == "no view count returned"


def test_revoked_token(token, monkeypatch):
    monkeypatch.setattr(http, "get", lambda *a, **k: R({"error": {"code": 190, "message": f"bad {TOKEN}"}}, 400))
    assert instagram.collect() == "failed"
    s = instagram.status()
    assert not s["connected"] and "revoked" in s["fresh"]["last"]["error"] and TOKEN not in str(s)


@pytest.mark.parametrize("age,left,renew", [(0.5, 59, False), (5, 55, False), (40, 20, True), (3, None, True)])
def test_token_renewal(age, left, renew, monkeypatch):
    calls = []
    monkeypatch.setattr(http, "get", lambda url, params=None, **k: calls.append(url) or R({"access_token": TOKEN + "new", "expires_in": 5184000}))
    t = instagram.refresh({"access_token": TOKEN, "obtained_at": ago(age), "expires_at": None if left is None else ago(-left)})
    assert bool(calls) is renew and t["access_token"].endswith("new") is renew
    if renew:
        assert instagram.load_token()["access_token"].endswith("new")


def test_expired_token_is_not_used():
    with pytest.raises(instagram.TokenProblem):
        instagram.refresh({"access_token": TOKEN, "obtained_at": ago(70), "expires_at": ago(10)})


def test_login_asks_only_for_reading(monkeypatch):
    monkeypatch.setenv("INSTAGRAM_APP_ID", "123")
    monkeypatch.setenv("INSTAGRAM_APP_SECRET", "s3cr3t-value")
    for bad in (None, "http://localhost:8765/callback"):       # no address is assumed to work
        monkeypatch.setenv("INSTAGRAM_REDIRECT_URI", bad) if bad else None
        with pytest.raises(SystemExit):
            instagram.authorize_url("st")
    monkeypatch.setenv("INSTAGRAM_REDIRECT_URI", "https://me.example/callback")
    u = instagram.authorize_url("st")
    assert "scope=instagram_business_basic&" in u and "s3cr3t" not in u
    assert not any(w in instagram.authorize_url("st", ["insights", "comments"]) for w in ("messages", "publish"))
    back = "https://me.example/callback?code=abc&state="
    assert instagram.read_callback(back + "st#_", "st") == "abc"
    for bad in (back + "other", "https://evil.example/callback?code=abc&state=st", "https://me.example/callback?error=access_denied&state=st"):
        with pytest.raises(SystemExit):
            instagram.read_callback(bad, "st")


def test_exchange_and_wrong_account(monkeypatch):
    monkeypatch.setenv("INSTAGRAM_APP_ID", "123")
    monkeypatch.setenv("INSTAGRAM_APP_SECRET", "s3cr3t-value")
    seen = []

    def get(url, params=None, data=None, **k):
        seen.append((url, data))
        return R({"data": [{"access_token": TOKEN, "user_id": 1, "permissions": "instagram_business_basic,instagram_business_manage_insights"}]}) if data else R({"access_token": TOKEN + "L", "expires_in": 5184000})
    monkeypatch.setattr(http, "get", get)
    monkeypatch.setenv("INSTAGRAM_REDIRECT_URI", "https://me.example/callback")
    t = instagram.exchange("code123456")
    assert t["access_token"] == TOKEN + "L" and "s3cr3t" not in seen[0][0]
    monkeypatch.setenv("INSTAGRAM_USERNAME", "@someone.else")
    monkeypatch.setattr(http, "get", Meta())
    with pytest.raises(SystemExit):
        instagram._finish(t)
    assert not instagram.token_file().exists()


def test_basic_only_asks_for_nothing_else(monkeypatch):
    m = Meta(deny=["insights", "comments"])
    monkeypatch.setattr(http, "get", m)
    instagram.save_token({"access_token": TOKEN, "obtained_at": timeutil.utcnow(), "expires_at": None, "features": []})
    assert all(ok for _, ok, _ in instagram.test_connection()) and instagram.collect() == "ok"
    assert not any("insights" in u or "comments" in u.split("?")[0] for u, _, _ in m.calls)
    assert {n["item"]: n["status"] for n in instagram.status()["notes"]} == {"instagram_business_basic": "working", "instagram_business_manage_insights": "not requested", "instagram_business_manage_comments": "not requested"}


@pytest.mark.parametrize("assigned", [True, False])
def test_unified_login_token(monkeypatch, assigned):
    """Apps created since late October 2026: another host, other permission names, and 'me' is not the Instagram account."""
    fb, m, hosts = "EAA" + "Zx9" * 30, Meta(), set()

    def get(url, params=None, **k):
        hosts.add(url.split("/v27.0/")[0])
        path = url.split("/v27.0/")[1]
        if path == "me/assigned_instagram_accounts":
            return R({"data": [{"id": "1784", "username": "hazemmohamed.rehab"}, {"id": "9", "username": "other"}] if assigned else []})
        assert path.split("/")[0] != "me"
        r = m(url.replace("/1784", "/me"), params, **k)
        return R({"id": "1784", "username": "hazemmohamed.rehab", "followers_count": 900}) if path == "1784" else r
    monkeypatch.setattr(http, "get", get)
    monkeypatch.setattr(instagram, "_hidden", lambda p: fb)
    monkeypatch.setenv("INSTAGRAM_USERNAME", "hazemmohamed.rehab")
    if not assigned:
        with pytest.raises(http.SourceError, match="INSTAGRAM_ACCOUNT_ID"):
            instagram.connect_with_token()
        assert not instagram.token_file().exists()
        monkeypatch.setenv("INSTAGRAM_ACCOUNT_ID", "1784")
    instagram.connect_with_token(["insights"])
    assert instagram.refresh(instagram.load_token(), force=True)["access_token"] == fb
    assert instagram.collect() == "ok" and hosts == {"https://graph.facebook.com"}
    s = instagram.status()
    assert s["connected"] and s["unified"] and {n["item"]: n["status"] for n in s["notes"]}["instagram_manage_insights"] == "working" and fb not in str(s)
    assert accounts.posts(accounts.connect(), "instagram")[0]["metrics"]["views"] == 1000


def test_stops_before_metas_limit(monkeypatch):
    monkeypatch.setattr(http, "get", lambda *a, **k: R({"user_id": 1}, headers={"X-App-Usage": '{"call_count": 85}'}))
    c = instagram.Client({"access_token": TOKEN})
    c.me()
    with pytest.raises(http.RateLimited):
        c.me()


def test_only_the_login_code_exchange_can_write():
    src = (config.ROOT / "engine" / "instagram.py").read_text(encoding="utf-8")
    assert src.count("data=") == 1 and "requests." not in src and "messages" not in "".join(instagram.METRICS["REELS"])


# --- separation and secrecy ---------------------------------------------------
def test_secrets_never_reach_logs(token, caplog):
    safety.register("plain-secret-1")
    rec = logging.LogRecord("ci", 40, "", 0, "%s", (f"https://x/?access_token={TOKEN}&a=1 plain-secret-1 key={KEY}",), None)
    line = safety.ScrubFormatter("%(message)s").format(rec)
    assert TOKEN not in line and KEY not in line and "plain-secret-1" not in line and "a=1" in line


def test_crash_output_hides_secrets(tmp_path):
    code = ("import sys\nfrom engine import __main__ as m, db\ndef boom(*a):\n raise RuntimeError('access_token=' + 'IGAA' + 'x' * 50 + ' ' + '" + KEY + "')\ndb.connect = boom\nsys.argv = ['ci', 'health']\nm.main()")
    r = subprocess.run([sys.executable, "-c", code], cwd=config.ROOT, capture_output=True, text=True, env={**os.environ, "CI_DATA_DIR": str(tmp_path)})
    assert "RuntimeError" in r.stderr and "xxxxx" not in r.stderr and KEY not in r.stderr.split("RuntimeError:")[-1]


def test_own_data_stays_out_of_research(token, tmp_path, monkeypatch):
    monkeypatch.setattr(http, "get", Meta())
    instagram.collect()
    con = db.connect(tmp_path / "r.db")
    db.sync_topics(con)
    from engine import scoring
    scoring.analyze(con)
    dump = "\n".join(con.iterdump()) + report.weekly(con)
    assert "hazemmohamed" not in dump and TOKEN not in dump


def test_delete_data(token, monkeypatch):
    monkeypatch.setattr(http, "get", Meta())
    instagram.collect()
    accounts.delete_data("instagram")
    assert instagram.disconnect() and not instagram.disconnect()
    con = accounts.connect()
    assert all(con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] == 0 for t in ("accounts", "media", "media_snapshots", "comments", "account_days", "runs", "notes"))


def test_dashboard_shows_own_data_without_token(token, tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "e.db")
    monkeypatch.setattr(http, "get", Meta())
    instagram.collect()
    at = AppTest.from_file(str(config.ROOT / "dashboard" / "app.py"), default_timeout=120).run()
    at.sidebar.radio[0].set_value("My Instagram Performance").run()
    assert not at.exception, at.exception
    text = " ".join(str(e.value) for k in ("markdown", "success", "caption", "info", "warning", "metric") for e in getattr(at, k))
    assert "Connected" in text and "fresh" in text and TOKEN not in text and "900" in text


def test_pasted_key_is_checked_without_repeating_it():
    from engine.__main__ import key_problem
    from engine.config import once
    assert key_problem(KEY) is None and key_problem("AQ." + "a1_-" * 12) is None
    real = "AIza" + "".join(chr(97 + i % 26) for i in range(35))
    assert once(real) == once(real * 2) == once(real * 3) == real and once("") == ""
    for bad, word in (("", "nothing"), ("./ci youtube key", "command"), (KEY[:12], "12 characters"), (KEY + " x", "characters")):
        assert word in key_problem(bad) and KEY[:12] not in key_problem(bad)


def test_instagram_token_pasted_twice_is_kept_once(monkeypatch):
    t = "EAA" + "".join(chr(97 + i % 26) for i in range(180))
    monkeypatch.setattr("getpass.getpass", lambda prompt: t * 2)
    assert instagram._hidden("x") == t


def test_dashboard_in_codespaces_accepts_only_its_own_address(capsys):
    from engine.__main__ import dashboard_command
    assert "--server.corsAllowedOrigins" not in dashboard_command({})
    cmd = dashboard_command({"CODESPACE_NAME": "x-y", "GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN": "app.github.dev"})
    assert cmd[cmd.index("--server.corsAllowedOrigins") + 1] == "https://x-y-8501.app.github.dev"
    assert cmd[cmd.index("--server.address") + 1] == "127.0.0.1" and "false" not in cmd[cmd.index("--server.port"):]
