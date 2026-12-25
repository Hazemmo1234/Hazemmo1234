"""Explainable opportunity score, 100 points.

Rules: missing data earns nothing and is reported as missing, proxies count half, event news is never
scored as a trend, and every component carries its explanation.
"""
import json
from math import log1p, log2, log10

from . import config, db
from .collectors import youtube_api
from .signals import injury_stories, topic_signals
from .timeutil import age_days, utcnow
from .trends import LABELS, explain

MAX = {"search_demand": 20, "trend_momentum": 20, "engagement": 20, "content_gap": 15, "audience_relevance": 15, "science_story": 10}
NAMES = {"search_demand": "Search demand", "trend_momentum": "Trend momentum", "engagement": "Engagement evidence", "content_gap": "Content gap",
         "audience_relevance": "Audience relevance", "science_story": "Scientific / story potential"}


class Part:
    """Collects sub-scores. points=None marks a sub-score that could not be measured."""

    def __init__(self, name):
        self.name, self.pts, self.avail, self.notes = name, 0.0, 0.0, []

    def add(self, points, maximum, note):
        if points is None:
            self.notes.append(f"MISSING ({maximum} pts not available): {note}")
        else:
            p = max(0.0, min(float(maximum), points))
            self.pts += p
            self.avail += maximum
            self.notes.append(f"{p:.1f}/{maximum}: {note}")

    def result(self):
        return {"component": self.name, "points": round(self.pts, 1) if self.avail else None, "available": self.avail, "max": MAX[self.name], "explanation": " | ".join(self.notes)}


def score_topic(s, fit, event=None):
    """Pure function: signals in, components out."""
    w, out = s["worked"], []

    p = Part("search_demand")
    rd = s["search"]["relative_demand"]
    if rd is None:
        p.add(None, 14, "no Google Trends comparison for this topic")
    elif rd["ratio"] < 0.003:
        p.add(0, 14, f"'{rd['keyword']}' is below Google's measurable level in Egypt")
    else:
        pts = 14 * (log10(rd["ratio"]) + 2.5) / 2.7
        p.add(pts * (0.5 if rd["proxy"] else 1), 14, f"'{rd['keyword']}' is searched {rd['ratio']:.2f}x as much as '{rd['anchor']}' in Egypt over 12 months (relative, not a volume)"
              + ("; broader proxy term, counted at half" if rd["proxy"] else ""))
    n = len(s["search"]["suggestions"])
    p.add(6 * min(1, n / 40) if w["suggest"] else None, 6, f"{n} distinct autocomplete phrases (they show phrasing, not volume)" if w["suggest"] else "autocomplete not collected")
    out.append(p.result())

    p = Part("trend_momentum")
    b = s["search"]["best"]
    table = {"emerging": lambda g: 7 + 5 * min(1, g), "rising": lambda g: 5 + 3 * min(1, g), "growing": lambda g: 5, "seasonal": lambda g: 5, "evergreen": lambda g: 2, "stable": lambda g: 2, "spike": lambda g: 3, "declining": lambda g: 0}
    if event:           # capped at 8 of 12: news attention is not a sustained trend
        p.add(8 * min(1, log1p(event["outlets"]) / log1p(40)), 12, f"covered by {event['outlets']} outlets in {event['articles']} headlines. This is news attention, not a search trend, so it is capped at 8")
    elif b:
        t = b["trend"]
        p.add(table[t["class"]](max(t.get("growth") or 0, 0)) * (0.5 if b["proxy"] else 1), 12, f"Google web search, '{b['keyword']}': {explain(t)}" + ("; broader proxy term, counted at half" if b["proxy"] else ""))
    else:
        p.add(None, 12, "Google web search in Egypt has too little data to judge a trend")
    y = s["search"]["youtube"]
    if y:
        t = y["trend"]
        p.add(table[t["class"]](max(t.get("growth") or 0, 0)) / 3 * (0.5 if y["proxy"] else 1), 4, f"YouTube search, '{y['keyword']}': {explain(t)}")
    else:
        p.add(None, 4, "YouTube search in Egypt has too little data to judge a trend")
    nw = s["news"]
    if w["news"]:
        if event:
            nw = {**nw, "last_7d": sum((age_days(i["published_at"]) or 0) <= 7 for i in event["items"]), "prior_7d": sum((age_days(i["published_at"]) or 0) > 7 for i in event["items"])}
        p.add(4 * min(1, log1p(nw["last_7d"]) / log1p(15)), 4, f"{nw['last_7d']} injury headlines in the last 7 days, {nw['prior_7d']} in the 7 before (event-driven attention, not a trend)")
    else:
        p.add(None, 4, "no news source collected")
    out.append(p.result())

    p = Part("engagement")
    v = s["video"]
    if v["with_baseline"] >= 3:
        best = v["outliers"][0] if v["outliers"] else None
        p.add(10 * min(1, log2(best["ratio"]) / 4) if best else 0, 10,
              f"best outlier has {best['ratio']:.1f}x its channel's median ({best['views']:,} views, baseline {best['baseline_n']} videos); {len(v['outliers'])} outliers among {v['with_baseline']} comparable videos" if best
              else f"no outlier among {v['with_baseline']} videos with a fair channel baseline")
    else:
        p.add(None, 10, youtube_api.WHY_NOT if v.get("official") else f"only {v['with_baseline']} videos have a fair channel baseline")
    d = s["discussion"]
    if w["discussion"]:
        p.add(10 * min(1, log1p(d["weight"]) / log1p(80)), 10, f"{d['total']} discussions, {d['questions']} questions, {d['recent_30d']} from the last 30 days (older ones count less)")
    else:
        p.add(None, 10, "no discussion source collected")
    out.append(p.result())

    p = Part("content_gap")
    g, need = s["gap"], config.settings()["scoring"]["min_gap_sample"]
    if g["gap"] is None or g["sample"] < need or g["asks"] < 10:
        p.add(None, 15, youtube_api.WHY_NOT if v.get("official") else f"sample too small: {g['sample']} Arabic videos (need {need}), {g['asks']} audience questions and phrases (need 10)")
    else:
        depth = 1 if g["transcripts"] >= 5 else 0.7
        top = [a for a in g["aspects"] if a["asked"] >= 3 and a["covered_share"] < 0.35][:3]
        p.add(15 * g["gap"] * min(1, g["sample"] / 30) * depth, 15,
              ("asked about but rarely covered: " + ", ".join(f"{a['label']} (asked {a['asked']}x, in {a['covered_share']:.0%} of videos)" for a in top) if top else "no clear gap: videos already cover what people ask")
              + f". Sample: {g['sample']} Arabic videos, {g['transcripts']} with captions read" + ("" if depth == 1 else "; mostly titles and descriptions, so reduced by 30%"))
    out.append(p.result())

    p = Part("audience_relevance")
    p.add(6 * fit / 5, 6, f"fit with Hazem's expertise set to {fit}/5 in topics.yaml (editorial setting, not data)")
    if event:
        ar = sum(i["language"] == "ar" for i in event["items"])
        p.add(3 * min(1, ar / 15), 3, f"{ar} Arabic headlines about this story")
    else:
        p.add((3 if rd and rd["ratio"] >= 0.003 and not rd["proxy"] else 1 if rd and rd["ratio"] >= 0.003 else 0) if w["search"] else None, 3, "measurable Google searches in Egypt" if rd and rd["ratio"] >= 0.003 else "no measurable Google searches in Egypt")
    p.add(3 * min(1, d["egyptian"] / 15) if w["discussion"] else None, 3, f"{d['egyptian']} discussions with Egyptian signals (dialect or Egyptian community)")
    eg = sum(x["language"] in ("arz", "ar") for x in s["search"]["suggestions"])
    p.add(3 * min(1, eg / 20) if w["suggest"] else None, 3, f"{eg} Arabic autocomplete phrases for Egypt")
    out.append(p.result())

    p = Part("science_story")
    lv = s["science"]["levels"]
    p.add(6 * min(1, lv.get("strong", 0) / 6) if w["science"] else None, 6, f"{lv.get('strong', 0)} guidelines, meta-analyses or systematic reviews, {lv.get('moderate', 0)} randomised trials (by design, quality not appraised)" if w["science"] else "no research source collected")
    if w["news"]:
        k = event["outlets"] if event else 0
        p.add(4 * min(1, k / 8) if event else 2 * min(1, nw["injury_30d"] / 10), 4, f"a current story covered by {k} outlets" if event else f"{nw['injury_30d']} related injury headlines in 30 days")
    else:
        p.add(None, 4, "no news source collected")
    out.append(p.result())
    return out


def confidence(s, comps):
    avail = sum(c["available"] for c in comps)
    rd = s["search"]["relative_demand"]
    fam = {
        "Google searches in Egypt": bool(rd and rd["ratio"] >= 0.003 and not rd["proxy"]),
        "YouTube videos with baselines": s["video"]["with_baseline"] >= 5,
        "audience discussions": s["discussion"]["total"] >= 15,
        "recent discussions": s["discussion"]["recent_30d"] >= 5,
        "Arabic video sample": s["gap"]["sample"] >= 20,
        "peer-reviewed research": s["science"]["levels"].get("strong", 0) >= 3,
    }
    ok = [k for k, v in fam.items() if v]
    no = [k for k, v in fam.items() if not v]
    lvl = "HIGH" if not no and avail >= 85 else "MEDIUM" if len(ok) >= 3 and avail >= 60 else "LOW"
    return lvl, f"{len(ok)} of {len(fam)} evidence checks pass ({', '.join(ok) or 'none'}). " + (f"Weak or missing: {', '.join(no)}. " if no else "") + f"{avail:.0f} of 100 points could be measured."


def evidence(s, event=None):
    ev = []
    rd = s["search"]["relative_demand"]
    if rd and rd["url"]:
        ev.append(("search", "comparison", None, rd["url"], f"Google Trends Egypt: '{rd['keyword']}' vs '{rd['anchor']}'", f"ratio {rd['ratio']}", None, rd["collected_at"]))
    for t in (s["search"]["best"], s["search"]["youtube"]):
        if t:
            ev.append(("trend", "observation", t["observation_id"], t["url"], f"Google Trends Egypt ({t['property']}): '{t['keyword']}'", explain(t["trend"]), t["date_end"], t["collected_at"]))
    for v in (s["video"]["outliers"][:4] or []) + [x for x in s["video"]["top"] if x["language"] in ("ar", "arz") and not x["outlier"]][:3]:
        det = f"{v['views']:,} views" + (f", {v['ratio']}x channel median ({v['baseline_n']} videos)" if v["ratio"] else f", {v.get('baseline_note', 'no baseline')}")
        ev.append(("video", "video", v["id"], v["url"], f"{v['title']} — {v['channel']}", det, v["published_at"], v["metrics_at"]))
    for d in s["discussion"]["items"][:8]:
        ev.append(("discussion", "discussion", d["id"], d["url"], d["title"] or d["excerpt"], f"{d['platform']}" + (f", {d['score']} likes" if d["score"] is not None else ""), d["published_at"], d["collected_at"]))
    for n in (event["items"] if event else s["news"]["items"])[:6]:
        ev.append(("news", "news", n["id"], n["url"], f"{n['title']} — {n['outlet']}", None, n["published_at"], n["collected_at"]))
    for x in ([x for x in s["science"]["items"] if x["on_topic"]] or s["science"]["items"])[:6]:
        ev.append(("science", "paper", x["id"], x["url"], x["title"], f"{x['study_type']}, {x['journal']}, {x['year']}", x["published_at"], x["collected_at"]))
    return ev


def slim(s):
    """Signals kept with the opportunity (counts and short lists; full rows stay in their tables)."""
    keep = json.loads(json.dumps(s, default=str))
    keep["video"].pop("items")
    keep["video"]["outliers"] = keep["video"]["outliers"][:8]
    keep["discussion"]["items"] = keep["discussion"]["items"][:15]
    keep["news"]["items"] = keep["news"]["items"][:10]
    for x in keep["science"]["items"]:
        x.pop("abstract", None)
    keep["science"]["items"] = keep["science"]["items"][:10]
    keep["search"]["suggestions"] = keep["search"]["suggestions"][:40]
    return keep


def _save(con, run_id, key, tid, kind, title, s, comps, flags, event=None):
    total, avail = round(sum(c["points"] or 0 for c in comps), 1), sum(c["available"] for c in comps)
    conf, why = confidence(s, comps)
    cls = "event" if event else s["search"]["best"]["trend"]["class"] if s["search"]["best"] else "insufficient" if s["search"]["measured"] else "unknown"
    if total >= 55 and conf == "LOW":
        flags.append("HIGH SCORE, WEAK EVIDENCE")
    if s["search"]["best"] and s["search"]["best"]["proxy"]:
        flags.append("Trend is measured on a broader term than the topic")
    keep = slim(s)
    if event:
        keep["event"] = {k: event[k] for k in ("title", "articles", "outlets", "first", "last", "egypt", "topic_votes", "names", "body_parts", "recurrence_mentions", "diagnosis_clear")}
    oid = con.execute("INSERT INTO opportunities(run_id,key,topic_id,kind,title,trend_class,total,available_max,confidence,confidence_reason,flags,signals_json,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                      (run_id, key, tid, kind, title, cls, total, avail, conf, why, "\n".join(flags) or None, json.dumps(keep, ensure_ascii=False), utcnow())).lastrowid
    con.executemany("INSERT INTO scores VALUES(?,?,?,?,?)", [(oid, c["component"], c["points"], c["max"], c["explanation"]) for c in comps])
    con.executemany("INSERT OR IGNORE INTO evidence_references VALUES(?,?,?,?,?,?,?,?,?)", [(oid, *e) for e in evidence(s, event)])
    return oid


def analyze(con, note=None, only=None):
    """Score every topic and current injury story. Each run is kept, so runs can be compared."""
    run_id = con.execute("INSERT INTO analysis_runs(created_at,window_days,note) VALUES(?,?,?)", (utcnow(), config.settings()["scoring"]["window_days"], note)).lastrowid
    cache = {}
    for t in con.execute("SELECT * FROM topics WHERE active=1").fetchall():
        s = cache[t["id"]] = topic_signals(con, t["id"])
        if only and t["id"] != only:
            continue
        comps = score_topic(s, t["fit"])
        flags = []
        myth = sum(x["intent"] == "myth" for x in s["search"]["suggestions"]) + sum(x["intent"] == "myth" for x in s["discussion"]["items"])
        if t["category"] == "controversy" or myth >= 12:
            flags.append(f"Debated topic ({myth} myth or 'is it bad' signals): check both sides of the evidence")
        _save(con, run_id, f"topic:{t['id']}", t["id"], "topic", t["name"], s, comps, flags)
        b = s["search"]["best"]
        m = {"relative_demand": (s["search"]["relative_demand"] or {}).get("ratio"), "recent_index": b["trend"].get("recent") if b else None, "growth": b["trend"].get("growth") if b else None,
             "discussions": s["discussion"]["total"], "discussions_30d": s["discussion"]["recent_30d"], "questions": s["discussion"]["questions"], "egyptian_discussions": s["discussion"]["egyptian"],
             "videos": s["video"]["total"], "outliers": len(s["video"]["outliers"]), "injury_news_7d": s["news"]["last_7d"], "suggestions": len(s["search"]["suggestions"]), "score": round(sum(c["points"] or 0 for c in comps), 1)}
        con.executemany("INSERT INTO historical_snapshots VALUES(?,?,?,?)", [(run_id, t["id"], k, v) for k, v in m.items() if v is not None])
    if not only:
        names = {t["id"]: t for t in con.execute("SELECT * FROM topics")}
        for i, e in enumerate(x for x in injury_stories(con) if x["topic_id"]):
            if i >= 8:
                break
            t = names[e["topic_id"]]
            fl = ["News story: interest fades within days", "Use only what the linked reports say about the injury; no assumed diagnosis"]
            if not e["diagnosis_clear"]:
                fl.append("Headlines do not agree on the injury" + (f" (body parts named: {', '.join(f'{k} x{v}' for k, v in e['body_parts'].items())})" if e["body_parts"] else " (no body part named)") + "; scored as a general return-to-sport story")
            comps = score_topic(cache.get(t["id"]) or topic_signals(con, t["id"]), t["fit"], e)
            _save(con, run_id, f"event:{e['items'][-1]['id']}", t["id"], "event", f"{e['title']} → {t['name']}", cache[t["id"]], comps, fl, e)
    con.commit()
    return run_id


def compare_runs(con, run_id, min_days=5):
    """Change per metric against the newest run at least `min_days` older. None if there is no history yet."""
    cur = con.execute("SELECT * FROM analysis_runs WHERE id=?", (run_id,)).fetchone()
    prev = next((r for r in con.execute("SELECT * FROM analysis_runs WHERE id<? AND (note IS NULL OR note NOT LIKE 'investigate%') ORDER BY id DESC", (run_id,))
                 if age_days(r["created_at"]) - age_days(cur["created_at"]) >= min_days), None)
    if not prev:
        return None
    rows = con.execute("SELECT a.topic_id, a.metric, b.value AS before, a.value AS now FROM historical_snapshots a JOIN historical_snapshots b ON b.run_id=? AND b.topic_id=a.topic_id AND b.metric=a.metric WHERE a.run_id=?",
                       (prev["id"], run_id)).fetchall()
    return {"previous": prev["created_at"], "rows": [dict(r) for r in rows]}


def latest_run(con):
    r = con.execute("SELECT MAX(id) FROM analysis_runs WHERE note IS NULL OR note NOT LIKE 'investigate%'").fetchone()[0]
    return r


__all__ = ["analyze", "score_topic", "confidence", "compare_runs", "latest_run", "MAX", "NAMES", "LABELS", "db"]
