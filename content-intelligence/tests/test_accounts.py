"""Official YouTube and Instagram integrations, offline. Every answer here is synthetic and shaped like the official docs."""
import json
import logging
import os
import sqlite3
import stat
import subprocess
from datetime import timedelta

import pytest

from engine import accounts, config, db, http, instagram, report, safety, signals, timeutil, usage
from engine.collectors import youtube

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
    for k in ("INSTAGRAM_ACCESS_TOKEN", "INSTAGRAM_USERNAME", "INSTAGRAM_REDIRECT_URI", "YOUTUBE_CHANNEL", "YOUTUBE_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(youtube, "_bad_key", False)


def ago(d):
    return timeutil.iso(timeutil.now() - timedelta(days=d))


def yt_error(reason, status=403, message=""):
    return R({"error": {"code": status, "message": message, "errors": [{"reason": reason}]}}, status)


# --- YouTube API ------------------------------------------------------------
@pytest.mark.parametrize("answer,kind", [
    (yt_error("quotaExceeded"), youtube.QuotaReached), (yt_error("accessNotConfigured"), youtube.KeyProblem), (yt_error("rateLimitExceeded"), http.RateLimited),
    (yt_error("badRequest", 400, "API key not valid. Please pass a valid API key."), youtube.KeyProblem), (yt_error("commentsDisabled"), http.SourceError), (R("<html>", 502), http.SourceError),
    (R({"error": {"message": "x", "details": [{"reason": "API_KEY_SERVICE_BLOCKED"}]}}, 403), youtube.KeyProblem)])
def test_youtube_errors_are_told_apart(answer, kind):
    assert type(youtube.api_error(answer, "general")) is kind


def test_quota_buckets_and_own_limit(monkeypatch):
    calls = []
    monkeypatch.setattr(http, "get", lambda url, params=None, **k: calls.append((url, params, k["headers"])) or R({"items": []}))
    b = youtube.ApiBackend(KEY, "EG")
    b.search("x", 5, "ar")
    b.details(["a" * 11] * 120)
    assert usage.used("youtube", "search") == 1 and usage.used("youtube", "general") == 3      # 120 ids = 3 batches
    assert all(KEY not in u + json.dumps(p) for u, p, _ in calls) and calls[0][2]["X-Goog-Api-Key"] == KEY
    monkeypatch.setattr(usage, "caps", lambda: {"search": 1, "general": 3})
    for fn in (lambda: b.search("x", 5, "ar"), lambda: b.details(["a" * 11])):
        with pytest.raises(youtube.QuotaReached):
            fn()
    assert len(calls) == 4 and "Searches: 1 used" in usage.youtube_report()


def test_hidden_counts_stay_missing(monkeypatch):
    item = {"id": "a" * 11, "snippet": {"title": "t", "channelId": "UC" + "a" * 22, "channelTitle": "c", "publishedAt": ago(3)}, "statistics": {"viewCount": "7"}, "contentDetails": {"duration": "PT1M5S"}}
    monkeypatch.setattr(http, "get", lambda *a, **k: R({"items": [item]}))
    v = youtube.ApiBackend(KEY, "EG").details(["a" * 11])[0]
    assert (v["views"], v["likes"], v["comments"], v["duration"]) == (7, None, None, 65)


def test_bad_key_switches_to_labelled_fallback(monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", KEY)
    monkeypatch.setattr(http, "get", lambda *a, **k: yt_error("keyInvalid", 400))
    assert isinstance(youtube.backend(), youtube.ApiBackend)
    assert youtube.key_works() is False and youtube.backend().name == "youtube_keyless"


def test_used_up_quota_never_switches_route(monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", KEY)
    monkeypatch.setattr(http, "get", lambda *a, **k: yt_error("quotaExceeded"))
    assert youtube.key_works() and youtube.backend().name == "youtube_api"


def test_search_quota_end_still_refreshes_videos(tmp_path, monkeypatch):
    monkeypatch.setenv("YOUTUBE_API_KEY", KEY)
    con = db.connect(tmp_path / "r.db")
    db.sync_topics(con)
    v = {"id": "b" * 11, "title": "وجع الركبة", "channel_id": "UC" + "b" * 22, "channel": "c", "views": 10, "published": ago(9), "precision": "exact", "duration": 90}
    youtube.store_video(con, v, "youtube_keyless", db.matcher())
    con.commit()
    item = {"id": v["id"], "snippet": {"title": v["title"], "channelId": v["channel_id"], "channelTitle": "c", "publishedAt": ago(9)}, "statistics": {"viewCount": "99"}, "contentDetails": {"duration": "PT1M30S"}}

    def get(url, params=None, **k):
        path = url.rsplit("/", 1)[1]
        return yt_error("quotaExceeded") if path == "search" else R({"items": [item] if path == "videos" else []})
    monkeypatch.setattr(http, "get", get)
    run = youtube.collect(con)
    assert usage.used("youtube", "search") == 1 and run.status == "partial"
    assert [tuple(r) for r in con.execute("SELECT views, metrics_source FROM v_video_latest")] == [(99, "youtube_api")]


def test_api_data_is_not_kept_past_30_days(tmp_path):
    con = db.connect(tmp_path / "r.db")
    db.sync_topics(con)
    m = db.matcher()
    for i, src in enumerate(("youtube_api", "youtube_keyless")):
        youtube.store_video(con, {"id": f"v{i:010d}", "title": "وجع الركبة", "channel_id": "UC" + "c" * 22, "views": 5}, src, m)
    con.execute("UPDATE videos SET collected_at=?", (ago(31),))
    con.execute("UPDATE video_metrics SET collected_at=?", (ago(31),))
    youtube.purge_api_data(con)
    assert [r[0] for r in con.execute("SELECT source_id FROM videos")] == ["youtube_keyless"] == [r[0] for r in con.execute("SELECT source_id FROM video_metrics")]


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
            youtube.store_video(con, {"id": f"{ch}{i:010d}", "title": "وجع الركبة", "channel_id": "UC" + ch * 22, "views": v, "published": ago(40 + i), "precision": "exact", "duration": 300}, "youtube_api", m)
    o = {v["external_id"]: v for v in signals.outliers(con, "knee_pain")}
    assert o["e0000000006"]["outlier"] and o["e0000000006"]["strength"] == "weak baseline"
    assert o["f0000000006"]["ratio"] >= 3 and not o["f0000000006"]["outlier"]


def test_own_channel_is_not_a_competitor(tmp_path, monkeypatch):
    con = db.connect(tmp_path / "r.db")
    db.sync_topics(con)
    youtube.store_video(con, {"id": "g" * 11, "title": "وجع الركبة", "channel_id": "UC" + "g" * 22, "views": 5}, "youtube_api", db.matcher())
    assert len(signals.outliers(con)) == 1 == len(signals.channel_table(con))
    monkeypatch.setenv("YOUTUBE_CHANNEL", "https://www.youtube.com/channel/UC" + "g" * 22)
    assert signals.outliers(con) == [] == signals.channel_table(con)


def test_own_youtube_collection(monkeypatch):
    monkeypatch.setenv("YOUTUBE_CHANNEL", "@me")
    vids = [{"id": f"m{i:010d}", "title": "t", "views": 10 + i, "likes": None, "comments": 1, "published": ago(10 + i), "precision": "exact", "duration": 50} for i in range(3)]
    fake = type("B", (), {"name": "youtube_api", "find_channel": lambda s, r: ("UC" + "h" * 22, "Me"), "channel": lambda s, e, n: ({"title": "Me", "subscribers": None, "views": 5, "videos": 3}, vids)})()
    monkeypatch.setattr(youtube, "backend", lambda: fake)
    monkeypatch.setattr(youtube, "key_works", lambda: True)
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
    instagram.save_token({"access_token": TOKEN, "obtained_at": timeutil.utcnow(), "expires_at": ago(-59), "username": "hazemmohamed.rehab"})


def test_token_file_is_private_and_ignored_by_git(token):
    assert stat.S_IMODE(os.stat(instagram.token_file()).st_mode) == 0o600 and stat.S_IMODE(os.stat(config.PRIVATE).st_mode) == 0o700
    for f in ("data/private/instagram_token.json", "data/private/accounts.db", ".env", "data/research.db", "data/api_usage.db", "logs/x.log", "reports/x.md"):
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
    assert notes[instagram.INSIGHTS] == notes[instagram.COMMENTS] == "not granted" and notes[instagram.BASIC] == "working"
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
    u = instagram.authorize_url("st")
    assert "instagram_business_basic%2Cinstagram_business_manage_insights&" in u and "s3cr3t" not in u
    assert not any(w in instagram.authorize_url("st", True) for w in ("messages", "publish"))
    back = "https://localhost:8765/callback?code=abc&state="
    assert instagram.read_callback(back + "st#_", "st") == "abc"
    for bad in (back + "other", "https://evil.example/callback?code=abc&state=st", "https://localhost:8765/callback?error=access_denied&state=st"):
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
    t = instagram.exchange("code123456")
    assert t["scopes"] == [instagram.BASIC, instagram.INSIGHTS] and "s3cr3t" not in seen[0][0]
    monkeypatch.setenv("INSTAGRAM_USERNAME", "@someone.else")
    monkeypatch.setattr(http, "get", Meta())
    with pytest.raises(SystemExit):
        instagram._finish(t)
    assert not instagram.token_file().exists()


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
