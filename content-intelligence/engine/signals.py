"""Read the database and compute, per topic, only what was really observed. None means 'not measured'."""
import re
from collections import Counter, defaultdict
from functools import lru_cache
from math import log1p
from statistics import median

from . import config
from .collectors import youtube_api
from .text import normalize, title_tokens
from .timeutil import age_days, days_ago, now
from .trends import classify

_rank = ["emerging", "rising", "growing", "seasonal", "evergreen", "stable", "spike", "declining", "insufficient", "unknown"]


@lru_cache(maxsize=1)
def _matcher():
    from .db import matcher
    return matcher()


def aspects():
    return {k: {**v, "re": re.compile(v["rx"])} for k, v in config._yaml("aspects.yaml").items()}


def source_worked(con, *ids):
    """True if any of these sources ever returned a successful unit."""
    q = ",".join("?" * len(ids))
    return bool(con.execute(f"SELECT 1 FROM collector_runs WHERE source_id IN ({q}) AND units_ok>0 LIMIT 1", ids).fetchone())


def series(con, norm, prop):
    o = con.execute("SELECT o.*, k.text FROM search_observations o JOIN keywords k ON k.id=o.keyword_id WHERE k.norm=? AND o.property=? ORDER BY o.collected_at DESC, o.id DESC LIMIT 1", (norm, prop)).fetchone()
    if not o:
        return None, []
    return o, con.execute("SELECT date, value, partial FROM search_points WHERE observation_id=? ORDER BY date", (o["id"],)).fetchall()


def search_signals(con, tid):
    prov = config.settings()["google_trends"]["provisional_points"]
    out = {"terms": [], "best": None, "youtube": None, "relative_demand": None}
    kws = con.execute("SELECT * FROM keywords WHERE topic_id=? AND tracked=1 ORDER BY proxy, id", (tid,)).fetchall()
    for k in kws:
        for prop in ("web", "youtube"):
            o, pts = series(con, k["norm"], prop)
            if not o:
                continue
            t = classify([p["value"] for p in pts if not p["partial"]], prov) if not o["is_empty"] else {"class": "insufficient", "weeks": 0}
            out["terms"].append({"keyword": k["text"], "proxy": bool(k["proxy"]), "property": prop, "trend": t, "url": o["url"], "collected_at": o["collected_at"],
                                 "observation_id": o["id"], "date_start": o["date_start"], "date_end": o["date_end"]})
        c = con.execute("SELECT s.* FROM search_comparisons s JOIN keywords k ON k.id=s.keyword_id WHERE k.norm=? ORDER BY s.collected_at DESC, s.id DESC LIMIT 1", (k["norm"],)).fetchone()
        anchor = config.settings()["google_trends"]["anchor"]
        ratio, meta = (c["ratio"], c) if c else (1.0, None) if k["norm"] == normalize(anchor) and con.execute("SELECT 1 FROM search_comparisons LIMIT 1").fetchone() else (None, None)
        if ratio is not None:
            cand = {"keyword": k["text"], "ratio": round(ratio, 4), "proxy": bool(k["proxy"]), "anchor": anchor, "url": meta["url"] if meta else None, "collected_at": meta["collected_at"] if meta else None}
            cur = out["relative_demand"]
            # an exact term always beats a proxy unless the exact term has no volume at all
            if cur is None or (cand["proxy"] == cur["proxy"] and ratio > cur["ratio"]) or (cand["proxy"] and not cur["proxy"] and cur["ratio"] < 0.003 <= ratio):
                out["relative_demand"] = cand
    for prop, key in (("web", "best"), ("youtube", "youtube")):
        # The best-measured exact term speaks for the topic. Picking the best-LOOKING trend would be cherry-picking.
        c = [t for t in out["terms"] if t["property"] == prop and t["trend"]["class"] not in ("insufficient", "unknown")]
        c.sort(key=lambda t: (t["proxy"], -t["trend"].get("nonzero_26w", 0), -t["trend"].get("recent", 0)))
        out[key] = c[0] if c else None
    out["measured"] = bool(out["terms"])
    sg = con.execute("SELECT s.text, s.norm, s.intent, s.language, MIN(s.rank) rank, GROUP_CONCAT(DISTINCT s.property) props, MAX(s.last_seen) seen, MAX(k.proxy=0) exact FROM suggestions s "
                     "JOIN keywords k ON k.id=s.keyword_id WHERE k.topic_id=? AND (s.property!='youtube' OR ?) GROUP BY s.norm ORDER BY rank", (tid, not youtube_api.active())).fetchall()
    # Phrases found through a broader proxy term ("بادل" -> "حجز بادل") count only if they match the topic itself
    fits = lambda t, exact: exact or tid in _matcher().match(t)  # noqa: E731
    out["suggestions"] = [dict(r) for r in sg if fits(r["text"], r["exact"])]
    out["rising"] = [dict(r) for r in con.execute(
        "SELECT q.query, q.formatted, q.value, o.property, k.text AS keyword, k.proxy=0 AS exact, o.url, o.collected_at FROM related_queries q JOIN search_observations o ON o.id=q.observation_id JOIN keywords k ON k.id=o.keyword_id "
        "WHERE q.kind='rising' AND k.topic_id=? AND o.id IN (SELECT MAX(id) FROM search_observations GROUP BY keyword_id, property) ORDER BY q.value DESC", (tid,)) if fits(r["query"], r["exact"])]
    return out


def is_short(d):
    return d is not None and d <= 75


def outliers(con, tid=None):
    """Views against the same channel's own videos of the same format and similar age."""
    cfg = config.settings()["scoring"]
    vids = con.execute("SELECT DISTINCT v.* FROM v_video_latest v JOIN item_topics it ON it.item_type='video' AND it.item_id=v.id WHERE (? IS NULL OR it.topic_id=?) AND v.views IS NOT NULL", (tid, tid)).fetchall()
    chan = defaultdict(list)
    for r in con.execute("SELECT id, channel_id, views, duration_s, published_at FROM v_video_latest WHERE views IS NOT NULL AND channel_id IS NOT NULL"):
        chan[r["channel_id"]].append((r["id"], r["views"], is_short(r["duration_s"]), age_days(r["published_at"])))
    from .accounts import own_youtube_id
    mine = own_youtube_id()       # your own channel is first-party data and never appears among competitors
    out = []
    for v in vids:
        if mine and (v["channel_url"] or "").endswith(mine):
            continue
        d = {k: v[k] for k in ("id", "external_id", "url", "title", "channel", "channel_url", "views", "likes", "comments", "language", "published_at", "published_precision", "duration_s", "is_competitor", "metrics_at", "metrics_source")}
        age = age_days(v["published_at"])
        d["age_days"] = None if age is None else round(age)
        d["views_per_day"] = round(v["views"] / max(age, 1), 1) if age is not None else None
        d["engagement_rate"] = round((v["likes"] + (v["comments"] or 0)) / v["views"], 4) if v["likes"] is not None and v["views"] else None
        d["ratio"] = d["baseline_median"] = d["spread"] = d["strength"] = None
        d["baseline_n"] = 0
        if age is None:
            d["baseline_note"] = "publication date unknown, so no fair comparison"
        else:
            peers = [x[1] for x in chan[v["channel_id"]] if x[0] != v["id"] and x[2] == is_short(v["duration_s"]) and x[3] is not None
                     and (abs(x[3] - age) <= 120 or 0.4 <= (x[3] + 1) / (age + 1) <= 2.5)]
            d["baseline_n"] = len(peers)
            if len(peers) >= cfg["min_baseline_videos"]:
                d["baseline_median"] = median(peers)
                d["ratio"] = round(v["views"] / max(d["baseline_median"], 1), 2)
                # How unusual is this for a channel whose videos already vary a lot? Robust z-score on log views.
                logs = [log1p(p) for p in peers]
                mid = median(logs)
                mad = 1.4826 * median(abs(x - mid) for x in logs)
                d["spread"] = round((log1p(v["views"]) - mid) / max(mad, 0.35), 1)
            else:
                d["baseline_note"] = f"only {len(peers)} of the channel's videos have a similar age and format"
        d["outlier"] = bool(d["ratio"] and d["ratio"] >= cfg["outlier_ratio"] and d["spread"] >= cfg["outlier_z"] and v["views"] >= cfg["outlier_min_views"])
        if d["outlier"]:
            d["strength"] = "strong baseline" if d["baseline_n"] >= cfg["strong_baseline_videos"] and d["baseline_median"] >= cfg["strong_baseline_views"] else "weak baseline"
        out.append(d)
    out.sort(key=lambda x: (-(x["ratio"] or 0), -x["views"]))
    return out


def discussion_signals(con, tid):
    rows = [dict(r) for r in con.execute("SELECT d.* FROM v_discussion_latest d JOIN item_topics it ON it.item_type='discussion' AND it.item_id=d.id WHERE it.topic_id=?", (tid,))]
    weight, recent = 0.0, 0
    for r in rows:
        a = age_days(r["published_at"])
        r["age_days"] = None if a is None else round(a)
        w = 0.1 if a is None or a > 365 else 0.25 if a > 90 else 0.5 if a > 30 else 1.0
        recent += a is not None and a <= 30
        weight += w * (1.5 if r["is_question"] else 1)
    rows.sort(key=lambda r: (-r["is_question"], -r["egypt_signal"], r["age_days"] if r["age_days"] is not None else 99999, -(r["score"] or 0)))
    return {"total": len(rows), "recent_30d": recent, "questions": sum(r["is_question"] for r in rows), "egyptian": sum(r["egypt_signal"] for r in rows),
            "weight": round(weight, 1), "platforms": dict(Counter(r["platform"] for r in rows)), "items": rows}


def gap_signals(con, tid, disc, search):
    """What people ask versus what Arabic videos cover."""
    asp = aspects()
    vids = con.execute("SELECT v.id, v.title, v.description, tr.text tr FROM v_video_latest v JOIN item_topics it ON it.item_type='video' AND it.item_id=v.id LEFT JOIN transcripts tr ON tr.video_id=v.id "
                       "WHERE it.topic_id=? AND v.language IN ('ar','arz')", (tid,)).fetchall()
    texts = [normalize(" ".join(filter(None, (v["title"], v["description"], v["tr"])))) for v in vids]
    asks = [normalize(d["excerpt"] or d["title"] or "") for d in disc["items"] if d["is_question"]] + [s["norm"] for s in search["suggestions"] if s["language"] != "en"]
    rows = []
    for k, a in asp.items():
        cov, ask = sum(bool(a["re"].search(t)) for t in texts), sum(bool(a["re"].search(t)) for t in asks)
        rows.append({"aspect": k, "label": a["label"], "label_ar": a["ar"], "asked": ask, "covered": cov,
                     "asked_share": round(ask / len(asks), 3) if asks else None, "covered_share": round(cov / len(texts), 3) if texts else None})
    n_ask = sum(r["asked"] for r in rows)
    gap = sum(r["asked"] * (1 - (r["covered_share"] or 0)) for r in rows) / n_ask if n_ask and texts else None
    rows.sort(key=lambda r: -(r["asked"] * (1 - (r["covered_share"] or 0))))
    return {"sample": len(texts), "transcripts": sum(bool(v["tr"]) for v in vids), "asks": len(asks), "gap": None if gap is None else round(gap, 3), "aspects": rows}


def news_signals(con, tid):
    rows = [dict(r) for r in con.execute("SELECT n.* FROM news_articles n JOIN item_topics it ON it.item_type='news' AND it.item_id=n.id WHERE it.topic_id=? AND n.published_at>=? ORDER BY n.published_at DESC", (tid, days_ago(30)))]
    inj = [r for r in rows if r["is_injury"]]
    wk, prev = days_ago(7), days_ago(14)
    return {"articles_30d": len(rows), "injury_30d": len(inj), "last_7d": sum(r["published_at"] >= wk for r in inj), "prior_7d": sum(prev <= r["published_at"] < wk for r in inj), "items": inj + [r for r in rows if not r["is_injury"]]}


def science_signals(con, tid):
    rows = [dict(r) for r in con.execute(
        "SELECT p.* FROM papers p JOIN item_topics it ON it.item_type='paper' AND it.item_id=p.id WHERE it.topic_id=? AND p.evidence_level!='none' "
        "ORDER BY CASE p.study_type WHEN 'Guideline / consensus' THEN 0 WHEN 'Cochrane review' THEN 1 WHEN 'Meta-analysis' THEN 2 WHEN 'Systematic review' THEN 3 WHEN 'Randomised trial' THEN 4 ELSE 5 END, "
        "p.year DESC, IFNULL(p.citations,0) DESC", (tid,))]
    # The search engines return loosely related papers too. Only a paper whose title is about the topic counts as evidence.
    for r in rows:
        r["on_topic"] = tid in _matcher().match(r["title"])
    rows.sort(key=lambda r: not r["on_topic"])
    return {"total": len(rows), "on_topic": sum(r["on_topic"] for r in rows), "levels": dict(Counter(r["evidence_level"] for r in rows if r["on_topic"])), "items": rows}


def trending_now(con, matcher, days=8):
    """Egypt-wide trending searches that touch our topics."""
    out = []
    for r in con.execute("SELECT * FROM trending_now WHERE collected_at>=? ORDER BY volume_min DESC", (days_ago(days),)):
        ids = matcher.match(f"{r['query']} {r['news_title'] or ''}")
        if ids:
            out.append({**dict(r), "topics": ids})
    return out


def topic_signals(con, tid):
    s = {"search": search_signals(con, tid), "discussion": discussion_signals(con, tid), "news": news_signals(con, tid), "science": science_signals(con, tid)}
    v = outliers(con, tid)
    ar = [x for x in v if x["language"] in ("ar", "arz")]
    s["video"] = {"total": len(v), "arabic": len(ar), "with_baseline": sum(x["ratio"] is not None for x in v), "outliers": [x for x in v if x["outlier"]], "top": sorted(v, key=lambda x: -x["views"])[:8], "items": v, "official": youtube_api.active()}
    s["gap"] = gap_signals(con, tid, s["discussion"], s["search"])
    s["worked"] = {"search": s["search"]["measured"], "suggest": source_worked(con, "google_suggest", "youtube_suggest"), "discussion": source_worked(con, *(() if youtube_api.active() else ("youtube_comments",)), "reddit"),
                   "news": source_worked(con, "gdelt", "google_news", "publisher_rss"), "science": source_worked(con, "pubmed", "europepmc")}
    return s


_COMMON = title_tokens("إصابة إصابات يصاب مصاب لاعب لاعبي نجم مباراة فريق منتخب الدوري كأس تشخيص الركبة الكاحل العضلة الخلفية الضامة الصليبي الرباط قطع تمزق جراحة عملية يعلن رسميا موقف "
                       "الأهلي الزمالك مصر المنتخب تفاصيل مدة غياب يغيب تأهيل كرة القدم أمم أفريقيا injury injured player team football hamstring acl knee ankle return out "
                       "season weeks surgery update news star league cup after set miss nfl nba new year first back game week coach his world tennis open "
                       "أمام مواجهة بيراميدز ضد يقترب ضربة يكشف حقيقة مدرب نادي بسبب عودة withdraws withdraw withdrawal australian 2026 2027 over concerns report")

BODY = {"thigh": "الفخذ|فخذ|thigh", "hamstring": "العضله الخلفيه|الخلفيه|hamstring", "groin": "الضامه|ضامه|groin|adductor", "knee": "الركبه|ركبت|knee", "ACL": "صليبي|\\bacl\\b|cruciate",
        "ankle": "الكاحل|كاحل|ankle", "calf": "السمانه|سمانه|calf", "shoulder": "الكتف|كتف|shoulder", "back": "الظهر|\\bback injury", "elbow": "الكوع|المرفق|elbow", "foot": "القدم المصابه|مشط القدم|foot injury",
        "achilles": "اكيل|اخيل|achilles", "muscle": "عضلي|عضليه|muscle"}


def injury_stories(con, days=14, min_outlets=3):
    """Group injury headlines into stories. A story needs several independent outlets."""
    rows = [dict(r) for r in con.execute("SELECT * FROM news_articles WHERE is_injury=1 AND published_at>=? ORDER BY published_at DESC", (days_ago(days),))]
    df = Counter(t for r in rows for t in title_tokens(r["title"]))
    clusters = []
    for r in rows:
        tok = {t for t in title_tokens(r["title"]) - _COMMON if df[t] >= 2}
        best = max(clusters, key=lambda c: sum(1 for t in tok if c["tokens"][t] >= max(1, 0.4 * len(c["items"]))), default=None)
        if best and sum(1 for t in tok if best["tokens"][t] >= max(1, 0.4 * len(best["items"]))) >= 2:
            best["items"].append(r)
            best["tokens"].update(tok)
        else:
            clusters.append({"items": [r], "tokens": Counter(tok)})
    merged = {}
    for c in clusters:                      # one player, several sub-stories: join groups led by the same two names
        lead = [t for t, n in c["tokens"].most_common(2) if n >= 0.6 * len(c["items"])]
        k = tuple(sorted(lead)) if len(lead) == 2 and len(c["items"]) > 1 else id(c)
        if k in merged:
            merged[k]["items"] += c["items"]
            merged[k]["tokens"].update(c["tokens"])
        else:
            merged[k] = c
    out = []
    for c in merged.values():
        outlets = {i["outlet"] for i in c["items"] if i["outlet"]}
        if len(outlets) < min_outlets:
            continue
        ids = Counter(x[0] for i in c["items"] for x in con.execute("SELECT topic_id FROM item_topics WHERE item_type='news' AND item_id=?", (i["id"],)))
        ids.pop("return_to_sport", None) if len(ids) > 1 else None
        tid, votes = ids.most_common(1)[0] if ids else (None, 0)
        body = Counter(b for i in c["items"] for b, rx in BODY.items() if re.search(rx, i["title_norm"]))
        recurrence = sum(bool(re.search(r"تجدد|تجددت|تكرار|اصيب مجددا|انتكاس|recurr|re injur|reinjur|setback|again", i["title_norm"])) for i in c["items"])
        clear = votes >= 2 and tid != "return_to_sport"
        # Without a clear body part the story is filed under return to sport. The engine never guesses a diagnosis.
        out.append({"body_parts": dict(body), "recurrence_mentions": recurrence, "diagnosis_clear": clear,
                    # the headline that shares most words with the rest of the story
                    "title": max(c["items"], key=lambda i: sum(c["tokens"][t] for t in title_tokens(i["title"])) / (len(title_tokens(i["title"])) + 3))["title"], "articles": len(c["items"]), "outlets": len(outlets), "topic_id": tid if clear else "return_to_sport", "topic_votes": votes,
                    "first": min(i["published_at"] for i in c["items"]), "last": max(i["published_at"] for i in c["items"]), "egypt": sum(i["country"] in ("EG", "Egypt") for i in c["items"]),
                    "items": c["items"], "names": [t for t, _ in c["tokens"].most_common(4)]})
    out.sort(key=lambda c: (-c["outlets"], c["last"]))
    return out


def channel_table(con):
    from .accounts import own_youtube_id
    rows, mine = [], own_youtube_id()
    if youtube_api.active():
        return rows
    for c in con.execute("SELECT * FROM channels"):
        if c["external_id"] == mine:
            continue
        vs = [r for r in con.execute("SELECT views, duration_s FROM v_video_latest WHERE channel_id=? AND views IS NOT NULL", (c["id"],))]
        lng = [r["views"] for r in vs if not is_short(r["duration_s"])]
        rows.append({**dict(c), "videos": len(vs), "median_views_long": median(lng) if len(lng) >= 5 else None})
    return rows


__all__ = ["topic_signals", "outliers", "injury_stories", "trending_now", "channel_table", "aspects", "now"]
