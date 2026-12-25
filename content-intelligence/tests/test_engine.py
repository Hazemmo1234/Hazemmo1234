"""Offline tests. All inputs here are synthetic and live only in temporary databases."""
import json
from datetime import timedelta

import pytest

from engine import config, db, http, report, scoring, signals, text, timeutil, trends
from engine.collectors import base, news, reddit, science, search, youtube, youtube_api


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.db")
    db.sync_topics(c)
    return c


@pytest.fixture(scope="module")
def m():
    return db.matcher()


# --- Arabic -----------------------------------------------------------------
def test_spelling_variants_are_one_keyword():
    assert text.normalize("ألمُ الرُّكبة") == text.normalize("الم الركبه")
    assert text.normalize("ركبتييييي") == "ركبتي"
    assert text.normalize("بعد ٣ شهور") == "بعد 3 شهور"


@pytest.mark.parametrize("s,topic", [
    ("ركبتي بتوجعني لما بنزل السلم", "knee_pain"), ("وبالركبة ألم شديد", "knee_pain"), ("عملت عملية الرباط الصليبي من شهرين", "acl"),
    ("للكتف المتجمد تمارين", "frozen_shoulder"), ("My ACL graft feels loose", "acl"), ("إصابة الونش في العضلة الضامة", "groin_adductor"),
    ("وجع كعب رجلي الصبح", "plantar_fasciitis"), ("عندي فلات فوت", "flat_feet")])
def test_topic_match(m, s, topic):
    assert topic in m.match(s)


@pytest.mark.parametrize("s", ["ظهرت نتيجة الثانوية العامة", "He came back to school", "الحملات الصليبية في التاريخ", "سعر الذهب اليوم", "running back signs new contract", ""])
def test_unrelated_text_is_not_matched(m, s):
    assert m.match(s) == []


@pytest.mark.parametrize("s,lang", [("ركبتي بتوجعني اعمل ايه", "arz"), ("مش عارف ارجع الجيم", "arz"), ("علاج التهاب وتر الرضفة", "ar"), ("knee pain during squats", "en"),
                                    ("rokbty btwga3ny", "arabizi"), ("123", "und"), ("dolor de rodilla que hacer", "other")])
def test_language(s, lang):
    assert text.detect_language(s) == lang


@pytest.mark.parametrize("s,ok", [("انا عندي تمزق ومش عارف اعمل ايه", True), ("ركبتي توجعني تحية لحضرتك من العراق", False), ("عندي ديسك واحرص على هذا التمرين يعطيك العافية", False),
                                  ("انا من مصر وعندي خشونة", True), ("شو احسن تمرين للركبة مش عارف", False), ("knee pain", False), ("rokbty btwga3ny", True)])
def test_egyptian_signal_is_strict(s, ok):
    assert text.egypt_signal(s) is ok


@pytest.mark.parametrize("s,intent", [("هل ابدأ تمارين الغضروف ولا الظهر", "exercise"), ("السكوات بيبوظ الركبة", "myth"), ("الرجوع للملاعب بعد الصليبي", "return"), ("تمارين خشونة الركبة", "exercise"), ("علاج عرق النسا", "treatment"),
                                      ("وجع الكتف", "problem"), ("knee anatomy", "informational")])
def test_intent(s, intent):
    assert text.classify_intent(s) == intent


def test_every_seed_keyword_is_loaded_with_its_topic(con):
    ts, _ = config.topics()
    for t in ts:
        have = {r[0] for r in con.execute("SELECT norm FROM keywords WHERE topic_id=?", (t["id"],))}
        assert {text.normalize(w) for ws in t["keywords"].values() for w in ws} <= have
        assert 0 <= t["fit"] <= 5 and t["match"]


def test_personal_details_are_redacted():
    r = text.redact("كلمني 01012345678 او me@mail.com @ahmed_x")
    assert "0101234" not in r and "mail.com" not in r and "ahmed_x" not in r


# --- time -------------------------------------------------------------------
@pytest.mark.parametrize("s,want", [("20261225T110105Z", "2026-12-25T11:01:05Z"), ("Fri, 25 Dec 2026 13:00:00 +0200", "2026-12-25T11:00:00Z"), ("2026-12-25T11:00:00+02:00", "2026-12-25T09:00:00Z"),
                                    (1766660465, "2025-12-25T11:01:05Z"), ("20261225", "2026-12-25T00:00:00Z")])
def test_timestamps_become_utc(s, want):
    assert timeutil.iso(timeutil.parse(s)) == want


def test_cairo_display_follows_daylight_saving():
    assert timeutil.cairo("2026-01-15T22:30:00Z") == "16 Jan 2026, 00:30"   # UTC+2
    assert timeutil.cairo("2026-07-15T22:30:00Z") == "16 Jul 2026, 01:30"   # UTC+3
    assert timeutil.cairo(None) == "unknown date" and timeutil.parse("garbage") is None


# --- trends -----------------------------------------------------------------
def wave(base_v, n=260, amp=3):
    return [base_v + (i * 7 % (2 * amp + 1)) - amp for i in range(n)]


def test_trend_classes():
    flat = wave(50)
    assert trends.classify(flat)["class"] == "evergreen"
    assert trends.classify(flat[:-8] + [80] * 8)["class"] == "emerging"
    assert trends.classify(flat[:-8] + [20] * 8)["class"] == "declining"
    assert trends.classify(wave(40)[:-5] + [100, 41, 39, 40, 40])["class"] == "spike"
    assert trends.classify([1, 2])["class"] == "unknown"
    s = wave(40)
    for y in range(5):
        for i in range(8):
            s[259 - 52 * y - i] = 75
    assert trends.classify(s)["class"] == "seasonal"


def test_google_end_of_series_artifact_is_not_a_trend():
    """Seen live on 25 Dec 2026: sparse terms end in 0,0,0,8,26 or 0,0,0,0,100."""
    assert trends.classify(([0, 0, 40, 0, 0] * 52)[:256] + [0, 0, 8, 26])["class"] == "insufficient"
    assert trends.classify(wave(30) + [60, 100])["class"] == "evergreen"
    assert trends.classify([0] * 260)["class"] == "insufficient"


# --- parsers ----------------------------------------------------------------
def test_autocomplete_parser():
    assert search.parse_suggestions(json.dumps(["q", ["وجع الركبة", "وجع الظهر"]])) == ["وجع الركبة", "وجع الظهر"]
    with pytest.raises(ValueError):
        search.parse_suggestions("<html>")


ATOM = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>t3_abc</id><title>Knee pain after squats, what should I do?</title><link href="https://www.reddit.com/r/Fitness/comments/abc/x/"/>
<published>2026-12-20T10:00:00+00:00</published><content type="html">&lt;p&gt;It hurts&lt;/p&gt; submitted by /u/someone</content></entry></feed>"""


def test_reddit_dedupes_and_leaves_votes_missing(con, m):
    p = reddit.parse_feed(ATOM)[0]
    assert "someone" not in p["text"] and p["sub"] == "Fitness"
    assert reddit.store(con, p, m) is True and reddit.store(con, p, m) is False
    r = con.execute("SELECT * FROM v_discussion_latest").fetchall()
    assert len(r) == 1 and r[0]["score"] is None and r[0]["is_question"] == 1 and r[0]["published_at"] == "2026-12-20T10:00:00Z"


@pytest.mark.parametrize("s,ok", [("إصابة محمد هاني لاعب الأهلي بتمزق في العضلة الضامة", True), ("Striker ruled out with hamstring injury", True), ("إصابة 5 أشخاص في حادث تصادم بالدائري", False),
                                  ("الأهلي يفوز على الزمالك", False), ("Police: three injured in stadium shooting", False)])
def test_injury_headline_filter(s, ok):
    assert news.is_injury_story(s) is ok


def test_news_dedupe(con, m):
    with base.Run(con, "google_news") as run:
        for u in ("https://a.com/1", "https://a.com/1", "https://a.com/2"):
            news.store(con, run, m, "google_news", u, "إصابة لاعب الزمالك بالرباط الصليبي", "A", "ar", "EG", "20261225T100000Z")
        news.store(con, run, m, "google_news", "javascript:alert(1)", "إصابة لاعب الزمالك بالصليبي", "B", "ar", "EG", None)
    assert con.execute("SELECT COUNT(*) FROM news_articles").fetchone()[0] == 1


@pytest.mark.parametrize("types,title,journal,want", [
    (["Meta-Analysis"], "x", "", "strong"), (["Practice Guideline"], "x", "", "strong"), (["Randomized Controlled Trial"], "x", "", "moderate"), (["Case Reports"], "x", "", "anecdotal"),
    (["Journal Article"], "Protocol for a systematic review", "", "none"), (["Retracted Publication", "Meta-Analysis"], "x", "", "none"), (["Review"], "A narrative review", "", "limited")])
def test_evidence_grading(types, title, journal, want):
    assert science.grade(types, title, journal)[1] == want


def test_duration():
    assert youtube_api.duration_seconds("PT1H2M3S") == 3723 and youtube_api.duration_seconds("PT45S") == 45 and youtube_api.duration_seconds("bad") is None


# --- history, resume, isolation ----------------------------------------------
def vid(i, views, days, ch="UCx", title="تمارين وجع الركبة", dur=300):
    return {"id": f"v{i:010d}", "title": title, "channel_id": ch, "channel": "C", "published": timeutil.days_ago(days), "precision": "exact", "duration": dur, "views": views, "likes": None, "comments": None}


def test_metrics_history_is_kept(con, m, monkeypatch):
    for t, views in (("2026-12-01T00:00:00Z", 100), ("2026-12-08T00:00:00Z", 900)):
        monkeypatch.setattr(youtube, "utcnow", lambda t=t: t)
        youtube.store_video(con, vid(1, views, 30), "youtube_keyless", m)
    assert [r[0] for r in con.execute("SELECT views FROM video_metrics ORDER BY collected_at")] == [100, 900]
    assert con.execute("SELECT COUNT(*) FROM videos").fetchone()[0] == 1
    assert con.execute("SELECT views, first_seen FROM v_video_latest").fetchone()[:] == (900, "2026-12-01T00:00:00Z")


def test_exact_date_is_never_replaced_by_an_estimate(con, m):
    youtube.store_video(con, {**vid(1, 5, 10), "published": "2026-12-01T09:00:00Z"}, "youtube_keyless", m)
    youtube.store_video(con, {**vid(1, 5, 10), "published": "2026-11-20", "precision": "approximate"}, "youtube_keyless", m)
    assert con.execute("SELECT published_at FROM videos").fetchone()[0] == "2026-12-01T09:00:00Z"


def test_collector_resumes_and_failure_is_isolated(con):
    def boom():
        con.execute("INSERT INTO trending_now(source_id,region,query,collected_at,first_seen) VALUES('gdelt','EG','half','x','x')")
        raise http.SourceError("down")
    with base.Run(con, "gdelt") as r1:
        r1.attempt("a", lambda: 1)
        r1.attempt("b", boom)
    assert r1.status == "partial" and con.execute("SELECT COUNT(*) FROM trending_now").fetchone()[0] == 0   # rolled back
    with base.Run(con, "gdelt") as r2:
        assert list(r2.units(["a", "b"], 24)) == ["b"]           # only the failed unit is due
    with base.Run(con, "reddit"):
        raise RuntimeError("bug in a collector")                  # recorded, not raised
    assert con.execute("SELECT status FROM collector_runs WHERE source_id='reddit'").fetchone()[0] == "failed"


def test_blocked_source_stops_early(con):
    n = []

    def refuse():
        n.append(1)
        raise http.Blocked("403")
    with base.Run(con, "reddit") as r:
        for u in r.units(range(50), 1):
            r.attempt(str(u), refuse)
    assert len(n) == 1 and r.status == "failed"


def test_one_crashing_collector_does_not_stop_others(con, monkeypatch):
    from engine import pipeline
    monkeypatch.setattr(pipeline, "COLLECTORS", {"bad": lambda *a, **k: 1 / 0, "good": lambda *a, **k: None})
    out = pipeline.run(con)
    assert out["bad"].startswith("crashed") and out["good"] == "skipped"


def test_backup_and_restore(con, tmp_path):
    f = db.backup(con, tmp_path / "b.db.gz")
    out = db.restore(f, tmp_path / "r.db")
    assert db.connect(out).execute("SELECT COUNT(*) FROM topics").fetchone()[0] > 30
    with pytest.raises(SystemExit):
        db.restore(f, tmp_path / "r.db")


# --- outliers ---------------------------------------------------------------
def test_outlier_uses_channel_baseline_not_raw_views(con, m):
    for i in range(8):
        youtube.store_video(con, vid(i, 1000, 40 + i), "youtube_keyless", m)
        youtube.store_video(con, vid(100 + i, 900_000, 40 + i, "UCbig"), "youtube_keyless", m)
    youtube.store_video(con, vid(50, 12_000, 45), "youtube_keyless", m)              # 12x a small channel
    youtube.store_video(con, vid(150, 1_000_000, 45, "UCbig"), "youtube_keyless", m)  # ordinary for a big one
    o = [v for v in signals.outliers(con, "knee_pain") if v["outlier"]]
    assert [v["external_id"] for v in o] == ["v0000000050"] and o[0]["ratio"] == 12


def test_no_ratio_without_fair_baseline(con, m):
    for i in range(8):
        youtube.store_video(con, vid(i, 1000, 5), "youtube_keyless", m)
    youtube.store_video(con, vid(50, 5_000_000, 2500), "youtube_keyless", m)          # years older than its peers
    youtube.store_video(con, {**vid(51, 5_000_000, 5), "published": None}, "youtube_keyless", m)
    r = {v["external_id"]: v for v in signals.outliers(con, "knee_pain")}
    assert r["v0000000050"]["ratio"] is None and r["v0000000051"]["ratio"] is None and r["v0000000051"]["views_per_day"] is None


# --- scoring ----------------------------------------------------------------
def test_empty_database_scores_only_the_editorial_setting(con):
    run = scoring.analyze(con)
    for o in con.execute("SELECT * FROM opportunities WHERE run_id=?", (run,)).fetchall():
        assert o["confidence"] == "LOW" and o["trend_class"] == "unknown" and o["available_max"] == 6 and o["total"] <= 6
    miss = {r[0] for r in con.execute("SELECT DISTINCT component FROM scores WHERE points IS NULL")}
    assert miss == {"search_demand", "trend_momentum", "engagement", "content_gap", "science_story"}


def test_missing_parts_reduce_available_points():
    p = scoring.Part("search_demand")
    p.add(None, 14, "x")
    p.add(99, 6, "capped")
    r = p.result()
    assert r["points"] == 6 and r["available"] == 6 and "MISSING" in r["explanation"]


def _signals():
    return {"search": {"relative_demand": {"keyword": "k", "ratio": 1.0, "proxy": False, "anchor": "a", "url": None, "collected_at": None}, "suggestions": [], "best": None, "youtube": None, "rising": [], "terms": [], "measured": True},
            "discussion": {"total": 0, "questions": 0, "recent_30d": 0, "weight": 0, "egyptian": 0, "items": [], "platforms": {}}, "news": {"last_7d": 0, "prior_7d": 0, "injury_30d": 0, "items": []},
            "science": {"levels": {}, "items": []}, "video": {"with_baseline": 0, "outliers": [], "top": [], "items": [], "total": 0, "arabic": 0}, "gap": {"gap": None, "sample": 3, "asks": 0, "transcripts": 0, "aspects": []},
            "worked": {k: True for k in ("search", "suggest", "discussion", "news", "science", "video")}}


def test_proxy_term_counts_half_and_small_gap_sample_is_missing():
    s = _signals()
    exact = {c["component"]: c for c in scoring.score_topic(s, 5)}
    s["search"]["relative_demand"]["proxy"] = True
    proxy = {c["component"]: c for c in scoring.score_topic(s, 5)}
    assert proxy["search_demand"]["points"] == pytest.approx(exact["search_demand"]["points"] / 2, abs=0.1)
    assert exact["content_gap"]["points"] is None
    assert sum(scoring.MAX.values()) == 100 and all(c["available"] <= c["max"] for c in exact.values())


def test_history_comparison(con):
    a = scoring.analyze(con)
    assert scoring.compare_runs(con, a) is None
    con.execute("UPDATE analysis_runs SET created_at=? WHERE id=?", (timeutil.iso(timeutil.now() - timedelta(days=7)), a))
    con.execute("UPDATE historical_snapshots SET value=2 WHERE metric='score'")
    c = scoring.compare_runs(con, scoring.analyze(con))
    assert c and any(r["metric"] == "score" and r["before"] == 2 for r in c["rows"])


# --- reports ----------------------------------------------------------------
def test_report_has_all_sections_and_admits_what_is_missing(con):
    run = scoring.analyze(con)
    oid = report.ranked(con, run)[0]["id"]
    t = report.dossier(con, oid)
    for i, h in enumerate(["Why this matters", "Audience evidence", "Trend evidence", "Competitor analysis", "Content gap", "Scientific evidence", "Suggested Reel angles", "Suggested hooks", "Opportunity score", "Confidence", "Original sources"], 1):
        assert f"{i}. {h}" in t
    assert "Not written yet" in t and "**Unknown.**" in t and "Not assessed" in t
    w = report.weekly(con)
    assert "Nothing is being presented as a trend" in w and "week-over-week change is unknown" in w


def test_annotation_cannot_cite_unknown_links(con):
    run = scoring.analyze(con)
    oid = report.ranked(con, run)[0]["id"]
    body = {"why": "x", "science": "see https://pubmed.ncbi.nlm.nih.gov/99999999/", "angles": [{"title": "a", "idea": "b", "evidence": "c"}], "hooks": ["h"]}
    with pytest.raises(SystemExit, match="cannot be cited"):
        report.annotate(con, oid, body, "test")
    report.annotate(con, oid, {**body, "science": "none collected"}, "test")
    assert "1. **a**" in report.dossier(con, oid)


def test_story_without_clear_body_part_is_flagged(con, m):
    with base.Run(con, "google_news") as run:
        for i in range(5):
            news.store(con, run, m, "google_news", f"https://o{i}.com/x", f"طرابزون سبور يعلن إصابة صلاح رقم {i}", f"O{i}", "ar", "EG", timeutil.days_ago(1))
    s = signals.injury_stories(con)
    assert len(s) == 1 and s[0]["outlets"] == 5 and s[0]["diagnosis_clear"] is False and s[0]["topic_id"] == "return_to_sport"


def test_markdown_from_sources_is_neutralised():
    assert report.link("a](http://evil) <script>", "javascript:alert(1)") == "a)(http://evil) ‹script›"


def test_only_papers_about_the_topic_count_as_evidence():
    from engine.signals import _matcher
    m = _matcher()
    assert "low_back_pain" in m.match("Exercise therapy for chronic low back pain.")
    assert "low_back_pain" not in m.match("Management of chronic pain associated with temporomandibular disorders: a clinical practice guideline")
    assert "low_back_pain" not in m.match("Seahawks Running Back Plays Against Eagles Despite Knee Pain")


def test_adverts_and_clinic_location_messages_are_dropped():
    from engine.text import is_spam
    assert is_spam("مكانك فين يادكتور")
    assert is_spam("تخلص من جميع الالام مع كريم بخلاصه سم النحل")
    assert not is_spam("ركبتي بتوجعني لما بطلع السلم اعمل ايه")
    assert not is_spam("الوجع مكانه فين بالظبط لو عندي غضروف")


def test_translated_title_never_replaces_the_arabic_original(tmp_path, monkeypatch):
    from engine import config, db
    from engine.collectors.youtube import is_arabic_channel, store_video
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    con = db.connect()
    db.sync_topics(con)
    m = db.matcher()
    con.execute("INSERT OR IGNORE INTO sources(id,name,family) VALUES('youtube_keyless','x','video')")
    v = {"id": "abcdefghijk", "channel_id": "UC" + "a" * 22, "channel": "Physio Channel", "title": "تمارين لعلاج وجع الضهر", "views": 10}
    store_video(con, v, "youtube_keyless", m)
    store_video(con, {**v, "title": "Exercises to treat back pain"}, "youtube_keyless", m)
    r = con.execute("SELECT title, language FROM videos").fetchone()
    assert r["title"] == v["title"] and r["language"] in ("ar", "arz")
    store_video(con, {**v, "id": "zzzzzzzzzzz", "title": "Translated title", "channel_id": "UC" + "b" * 22}, "youtube_keyless", m)
    store_video(con, {**v, "id": "zzzzzzzzzzz", "title": "عنوان اصلي عن وجع الضهر", "channel_id": "UC" + "b" * 22}, "youtube_keyless", m)
    assert con.execute("SELECT title FROM videos WHERE external_id='zzzzzzzzzzz'").fetchone()[0].startswith("عنوان")
    con.execute("UPDATE channels SET title='دكتور فلان' WHERE external_id=?", ("UC" + "b" * 22,))
    assert is_arabic_channel(con, "UC" + "b" * 22) and not is_arabic_channel(con, "UC" + "c" * 22)


def test_arabic_page_supplies_titles_but_never_view_counts(monkeypatch):
    """Real bug: '203 ألف' on the Arabic page is parsed as 203 views."""
    from engine.collectors.youtube import KeylessBackend
    b = KeylessBackend("EG")

    def fake(url, **o):
        ar = o.get("extractor_args", {}).get("youtube", {}).get("lang") == ["ar"]
        if url.endswith("shorts"):
            return {"channel": "x", "entries": []}
        return {"channel": "x", "entries": [{"id": "a" * 11, "title": "وجع الضهر" if ar else "Back pain", "view_count": 203 if ar else 203000}]}
    monkeypatch.setattr(b, "_extract", fake)
    _, rows = b.channel("UC" + "a" * 22, 5, True)
    assert rows[0]["title"] == "وجع الضهر" and rows[0]["views"] == 203000
    assert b.channel("UC" + "a" * 22, 5)[1][0]["title"] == "Back pain"


def test_view_count_that_collapses_is_ignored(tmp_path, monkeypatch):
    from engine import config, db
    from engine.collectors.youtube import store_video
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    con = db.connect()
    db.sync_topics(con)
    con.execute("INSERT OR IGNORE INTO sources(id,name,family) VALUES('youtube_keyless','x','video')")
    v = {"id": "abcdefghijk", "channel_id": "UC" + "a" * 22, "title": "x", "views": 203000}
    store_video(con, v, "youtube_keyless", db.matcher())
    store_video(con, {**v, "views": 203}, "youtube_keyless", db.matcher())
    assert con.execute("SELECT views FROM v_video_latest").fetchone()[0] == 203000
