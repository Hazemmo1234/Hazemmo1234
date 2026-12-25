"""Markdown reports. Facts come from the database; angles and hooks come from Claude through `annotate`."""
import json
from datetime import timedelta
from urllib.parse import urlparse

from . import config
from .collectors import youtube_api
from .scoring import NAMES, compare_runs, latest_run
from .signals import injury_stories, outliers, trending_now
from .timeutil import CAIRO, cairo, cairo_date, now, utcnow
from .trends import LABELS, explain

INTENT = {"problem": "pain or problem", "treatment": "treatment", "exercise": "exercise", "return": "return to sport", "myth": "myth or debate", "informational": "information"}
LIMITS = ("Other people's Instagram, TikTok and Facebook content is not covered. Your own account numbers are kept apart and never enter this report. Scores and outlier ratios are calculated by this tool. They do not come from YouTube. Google Trends values are relative (0-100), never search volumes. "
          "Autocomplete shows how people phrase a search, not how many do. Study design sets the evidence level; quality is not appraised automatically.")


def esc(s):
    return " ".join((s or "").replace("[", "(").replace("]", ")").replace("|", "/").replace("<", "‹").replace(">", "›").split())


def link(label, url):
    if urlparse(url or "").scheme not in ("http", "https"):
        return esc(label)
    return f"[{esc(label)[:140]}]({url.replace(')', '%29').replace('(', '%28').replace(' ', '%20')})"


def get(con, oid):
    o = con.execute("SELECT o.*, t.name topic, t.name_ar, t.category FROM opportunities o LEFT JOIN topics t ON t.id=o.topic_id WHERE o.id=?", (oid,)).fetchone()
    if not o:
        raise SystemExit(f"No opportunity with id {oid}. List them with: ./ci show opportunities")
    d = dict(o)
    d["signals"] = json.loads(d.pop("signals_json"))
    d["scores"] = [dict(r) for r in con.execute("SELECT * FROM scores WHERE opportunity_id=?", (oid,))]
    d["evidence"] = [dict(r) for r in con.execute("SELECT * FROM evidence_references WHERE opportunity_id=?", (oid,))]
    a = con.execute("SELECT * FROM annotations WHERE opportunity_key=? ORDER BY id DESC LIMIT 1", (d["key"],)).fetchone()
    if a and youtube_api.active() and "youtube.com" in a["body_json"]:
        a = None        # written from public YouTube pages, so it is hidden (not deleted) while an API key is set
    d["annotation"] = {**json.loads(a["body_json"]), "_author": a["author"], "_at": a["created_at"]} if a else None
    return d


def ranked(con, run_id, limit=None, kind=None):
    """Highest score first; LOW confidence never outranks better evidence at a similar score."""
    rows = con.execute("SELECT o.id, o.key, o.kind, o.title, o.topic_id, o.trend_class, o.total, o.available_max, o.confidence, o.flags, t.name_ar FROM opportunities o LEFT JOIN topics t ON t.id=o.topic_id "
                       "WHERE run_id=? AND (? IS NULL OR kind=?)", (run_id, kind, kind)).fetchall()
    pen = {"HIGH": 0, "MEDIUM": 3, "LOW": 10}
    out = sorted((dict(r) for r in rows), key=lambda r: -(r["total"] - pen[r["confidence"]]))
    return out[:limit] if limit else out


def dossier(con, oid, level=2):
    d = get(con, oid)
    s, h, L = d["signals"], "#" * level, []
    sub = "#" * (level + 1)
    a = d["annotation"] or {}
    se, di, vi, ga, ne, sc = s["search"], s["discussion"], s["video"], s["gap"], s["news"], s["science"]
    ev = s.get("event")
    L += [f"{h} {esc(d['title'])}" + (f" ({d['name_ar']})" if d["name_ar"] else ""), ""]
    L += [f"**{d['total']:.0f}/100, {d['confidence']} confidence, {LABELS.get(d['trend_class'], 'News story, event-driven')}.** Opportunity {d['id']}, scored {cairo(d['created_at'])} Cairo time.", ""]
    for f in (d["flags"] or "").split("\n"):
        if f:
            L.append(f"- ⚠ {f}")
    if d["flags"]:
        L.append("")

    L += [f"{sub} 1. Why this matters", ""]
    if a.get("why"):
        L += [a["why"], ""]
    top_int = {}
    for x in se["suggestions"]:
        top_int[x["intent"]] = top_int.get(x["intent"], 0) + 1
    if ev:
        L.append(f"- {ev['outlets']} outlets published {ev['articles']} headlines between {cairo_date(ev['first'])} and {cairo_date(ev['last'])}." + (f" {ev['recurrence_mentions']} of them mention a recurrence or setback." if ev.get("recurrence_mentions") else ""))
    L.append(f"- {di['questions']} audience questions collected on this subject" + (f", {di['egyptian']} discussions carry Egyptian signals." if di["egyptian"] else "; none carries a clear Egyptian signal."))
    if top_int:
        L.append("- Autocomplete intent: " + ", ".join(f"{INTENT[k]} {v}" for k, v in sorted(top_int.items(), key=lambda x: -x[1])) + ".")
    L.append("")

    L += [f"{sub} 2. Audience evidence", ""]
    if di["items"]:
        L.append(f"Sample: {di['total']} discussions ({', '.join(f'{k} {v}' for k, v in di['platforms'].items())}), {di['recent_30d']} from the last 30 days.")
        L.append("")
        for x in di["items"][:6]:
            eng = f", {x['score']} like{'' if x['score'] == 1 else 's'}" if x["score"] is not None else ""
            L.append(f"- «{esc(x['title'] or x['excerpt'])[:220]}» — {link(x['platform'], x['url'])}, {'about ' if x['published_precision'] == 'approximate' else ''}{cairo_date(x['published_at'])}{eng}")
    else:
        L.append("No audience discussion was found. This is a real gap in the evidence, not proof of low interest.")
    L.append("")
    if se["suggestions"]:
        L += ["People in Egypt are offered these searches (autocomplete): " + "، ".join(esc(x["text"]) for x in [y for y in se["suggestions"] if y["language"] != "en"][:12]) + ".", ""]

    L += [f"{sub} 3. Trend evidence", ""]
    for t in [x for x in (se["best"], se["youtube"]) if x]:
        L.append(f"- {link('Google Trends, Egypt, ' + ('web' if t['property'] == 'web' else 'YouTube'), t['url'])}, «{t['keyword']}»{' (broader proxy term)' if t['proxy'] else ''}: {explain(t['trend'])}. Collected {cairo_date(t['collected_at'])}.")
    if not se["best"] and not se["youtube"]:
        L.append("- **Unknown.** Google Trends has too few searches in Egypt for this topic's terms. No growth claim can be made.")
    rd = se["relative_demand"]
    if rd:
        L.append(f"- Relative demand: «{rd['keyword']}» {'has no measurable searches' if rd['ratio'] < 0.003 else 'is searched ' + format(rd['ratio'], '.2f') + ' times as much as «' + rd['anchor'] + '»'} in Egypt over 12 months.")
    if se["rising"]:
        L.append("- Rising related searches (Google's percentages, small bases exaggerate them): " + "، ".join(f"{esc(q['query'])} ({q['formatted']})" for q in se["rising"][:8]) + ".")
    if ev:
        L.append(f"- This story: {ev['articles']} headlines from {ev['outlets']} outlets. News attention, not a search trend.")
    L.append(f"- News{' on the general topic' if ev else ''}: {ne['last_7d']} injury headlines in the last 7 days, {ne['prior_7d']} in the 7 before.")
    L.append("")

    L += [f"{sub} 4. Competitor analysis", "", "Official YouTube numbers are not used in scores or saved in reports, because YouTube allows neither. See them live: dashboard, Competitor Intelligence, or "
          f"`./ci show videos --topic {d['topic_id']}`." if vi.get("official") else f"Sample: {vi['total']} relevant videos ({vi['arabic']} Arabic), {vi['with_baseline']} with a fair channel baseline.", ""]
    show = vi["outliers"][:5] or [x for x in vi["top"] if x["language"] in ("ar", "arz")][:4]
    if show:
        L += ["| Video | Channel | Views | vs channel median | Views/day | Published |", "|---|---|---|---|---|---|"]
        for v in show:
            r = f"**{v['ratio']}x** (n={v['baseline_n']})" if v["ratio"] else "no fair baseline"
            L.append(f"| {link(v['title'], v['url'])} | {esc(v['channel'])} | {v['views']:,} | {r} | {format(v['views_per_day'], ',.0f') if v['views_per_day'] is not None else '–'} | {cairo_date(v['published_at'])} |")
        if not vi["outliers"]:
            L += ["", "No genuine outlier was found; these are only the most viewed Arabic videos."]
    if a.get("competitors"):
        L += ["", a["competitors"]]
    L.append("")

    L += [f"{sub} 5. Content gap", ""]
    if ga["sample"] >= config.settings()["scoring"]["min_gap_sample"] and ga["asks"]:
        L += [f"Checked {ga['sample']} Arabic videos ({ga['transcripts']} with captions, the rest by title and description) against {ga['asks']} audience questions and search phrases.", "",
              "| Aspect | Asked | Covered by videos |", "|---|---|---|"]
        for x in [y for y in ga["aspects"] if y["asked"]][:7]:
            L.append(f"| {x['label']} | {x['asked']} | {x['covered_share']:.0%} |")
        L += ["", "Coverage is a keyword check on a sample. A low figure means \"rarely mentioned in what we saw\", not \"nobody covers it\"."]
    else:
        L.append(f"Not assessed: {ga['sample']} Arabic videos and {ga['asks']} questions are too few for a fair judgement.")
    if a.get("gap"):
        L += ["", a["gap"]]
    L.append("")

    L += [f"{sub} 6. Scientific evidence", ""]
    if a.get("science"):
        L += [a["science"], ""]
    if sc["items"]:
        if sc["levels"]:
            L.append(f"{sc['on_topic']} of {sc['total']} collected papers are about this topic by title. Levels: " + ", ".join(f"{k} {v}" for k, v in sc["levels"].items()) + " (by study design; read the paper before citing it).")
        else:
            L.append(f"None of the {sc['total']} collected papers names this topic in its title. The ones below are only related.")
        for p in ([x for x in sc["items"] if x["on_topic"]] or sc["items"])[:6]:
            L.append(f"- {link(p['title'], p['url'])}. {p['study_type']}, {esc(p['journal'])}, {p['year']}" + (f", cited {p['citations']}x" if p["citations"] is not None else "") + ".")
    else:
        L.append("No research collected for this topic yet.")
    L.append("")

    L += [f"{sub} 7. Suggested Reel angles", ""]
    if a.get("angles"):
        for i, x in enumerate(a["angles"][:3], 1):
            L.append(f"{i}. **{x['title']}** {x['idea']} _Evidence: {x['evidence']}_")
    else:
        L.append("_Not written yet. Run `/content-research weekly` (or `investigate`) in Claude Code: it writes these from the evidence above. The engine does not generate filler angles._")
    L += ["", f"{sub} 8. Suggested hooks", ""]
    L += [f"- {x}" for x in a["hooks"]] if a.get("hooks") else ["_Not written yet (see section 7)._"]
    if a:
        L += ["", f"_Sections 7 and 8 and the commentary were written by {a['_author']} on {cairo_date(a['_at'])}._"]

    L += ["", f"{sub} 9. Opportunity score", "", "| Component | Points | Why |", "|---|---|---|"]
    for c in d["scores"]:
        L.append(f"| {NAMES[c['component']]} | {'missing' if c['points'] is None else format(c['points'], '.1f')}/{c['max_points']:.0f} | {esc(c['explanation'].replace(' | ', '; '))} |")
    L.append(f"| **Total** | **{d['total']:.1f}/100** | {d['available_max']:.0f} points could be measured; the rest is missing and earned nothing |")
    L += ["", f"{sub} 10. Confidence", "", f"**{d['confidence']}.** {d['confidence_reason']}", "", f"{sub} 11. Original sources", ""]
    for e in d["evidence"]:
        L.append(f"- {e['role']}: {link(e['label'] or e['url'], e['url'])}" + (f" ({esc(e['detail'])})" if e["detail"] else ""))
    L.append("")
    return "\n".join(L)


def health_rows(con):
    return [dict(r) for r in con.execute(
        "SELECT s.id, s.name, s.family, s.note, r.status, r.finished_at, r.units_ok, r.units_failed, r.records, r.new_records, r.error, "
        "(SELECT MAX(finished_at) FROM collector_runs x WHERE x.source_id=s.id AND x.units_ok>0) AS last_success "
        "FROM sources s LEFT JOIN collector_runs r ON r.id=(SELECT MAX(id) FROM collector_runs WHERE source_id=s.id) ORDER BY s.family, s.id")]


def health(con):
    L = ["# Source health", "", f"Generated {cairo(utcnow())} Cairo time.", "", "| Source | Last status | Last success | Records in last run | Problem |", "|---|---|---|---|---|"]
    for r in health_rows(con):
        L.append(f"| {r['name']} | {r['status'] or 'never run'} | {cairo(r['last_success']) if r['last_success'] else 'never'} | {r['records'] if r['records'] is not None else '–'} | {esc((r['error'] or '')[:160]) or '–'} |")
    return "\n".join(L) + "\n"


def weekly(con, top=6, run_id=None):
    run_id = run_id or latest_run(con)
    if not run_id:
        raise SystemExit("Nothing analysed yet. Run: ./ci daily")
    opp = ranked(con, run_id)
    topics, events = [o for o in opp if o["kind"] == "topic"], [o for o in opp if o["kind"] == "event"]
    end = now().astimezone(CAIRO)
    L = [f"# Weekly content research, {(end - timedelta(days=7)).strftime('%d %b')} to {end.strftime('%d %b %Y')}", "",
         f"Generated {cairo(utcnow())} Cairo time from {con.execute('SELECT COUNT(*) FROM v_discussion_latest').fetchone()[0]:,} discussions, {con.execute('SELECT COUNT(*) FROM v_video_latest').fetchone()[0]:,} videos, "
         f"{con.execute('SELECT COUNT(*) FROM news_articles').fetchone()[0]:,} headlines and {con.execute('SELECT COUNT(*) FROM papers').fetchone()[0]:,} papers in the local database.", ""]
    L += ["## Priorities", "", "| # | Topic | Score | Confidence | Trend |", "|---|---|---|---|---|"]
    pick = topics[:top]
    big = sorted(events, key=lambda o: -(json.loads(con.execute("SELECT signals_json FROM opportunities WHERE id=?", (o["id"],)).fetchone()[0]).get("event") or {}).get("outlets", 0))[:2]
    ev = big + [o for o in events if o not in big][:1]                    # the two biggest stories, then the best-scored one left
    for i, o in enumerate(pick, 1):
        L.append(f"| {i} | {esc(o['title'])} ({o['name_ar']}) | {o['total']:.0f} | {o['confidence']} | {LABELS.get(o['trend_class'], o['trend_class'])} |")
    L.append("")
    if ev:
        L += ["Current injury stories:", ""] + [f"- {esc(o['title'])}: {o['total']:.0f}/100, {o['confidence']}" for o in ev] + [""]
    em = [o for o in topics if o["trend_class"] in ("emerging", "rising")]
    L += ["## Emerging in Egypt", ""]
    L += [f"- **{esc(o['title'])}**: {LABELS[o['trend_class']]}, score {o['total']:.0f}, {o['confidence']}" for o in em] or ["No topic shows a sustained rise in Egyptian Google searches this week. Nothing is being presented as a trend."]
    L += ["", "## Changes since the last comparable run", ""]
    cmp = compare_runs(con, run_id)
    if not cmp:
        L.append("No earlier run at least 5 days old exists yet, so week-over-week change is unknown.")
    else:
        L.append(f"Compared with {cairo_date(cmp['previous'])}. Part of any rise in collected items comes from collecting longer.")
        ch = [r for r in cmp["rows"] if r["metric"] in ("score", "relative_demand", "injury_news_7d", "recent_index") and r["before"] and abs(r["now"] / r["before"] - 1) >= 0.2 and abs(r["now"] - r["before"]) >= {"score": 5, "relative_demand": 0.03, "injury_news_7d": 3, "recent_index": 8}[r["metric"]]]
        L += [""] + ([f"- {r['topic_id']}: {r['metric'].replace('_', ' ')} {r['before']:g} → {r['now']:g}" for r in sorted(ch, key=lambda r: -abs(r["now"] / r["before"] - 1))[:15]] or ["No topic moved by more than 20%."])
    if youtube_api.active():
        L += ["", "## Competitor videos", "", "Not in this report: YouTube's official numbers may be kept for 30 days only and not turned into outlier ratios. See them live in the dashboard, Competitor Intelligence."]
    fresh = fresh_outliers(con)[:10]
    L += [] if not fresh else ["", "## Competitor outliers", "", "| Video | Channel | Views | vs channel median | Reliability | Published | Collected by |", "|---|---|---|---|---|---|---|"]
    for v in fresh:
        L.append(f"| {link(v['title'], v['url'])} | {esc(v['channel'])} | {v['views']:,} | {v['ratio']}x (n={v['baseline_n']}) | {v['strength']} | {cairo_date(v['published_at'])} | public pages, no key |")
    L += ["", "# Opportunities in detail", ""]
    for o in pick + ev:
        L += [dossier(con, o["id"]), "---", ""]
    L += ["# Source health and limits", ""] + health(con).split("\n")[4:] + ["", LIMITS, ""]
    return "\n".join(L)


def fresh_outliers(con, max_age=365, arabic_first=True):
    v = [x for x in outliers(con) if x["outlier"] and x["age_days"] is not None and x["age_days"] <= max_age]
    v.sort(key=lambda x: (-(x["language"] in ("ar", "arz")) if arabic_first else 0, -min(x["ratio"], 50), -x["views"]))
    return v


def save(text, name):
    config.REPORTS.mkdir(parents=True, exist_ok=True)
    p = config.REPORTS / name
    p.write_text(text, encoding="utf-8")
    return p


REQUIRED = {"why": str, "science": str, "angles": list, "hooks": list}


def annotate(con, oid, body, author):
    """Validate and store the editorial layer. Links must already be evidence in the database."""
    d = get(con, oid)
    for k, typ in REQUIRED.items():
        if not isinstance(body.get(k), typ) or not body[k]:
            raise SystemExit(f"annotation needs a non-empty '{k}' ({typ.__name__})")
    if len(body["angles"]) > 3:
        raise SystemExit("at most 3 angles")
    known = {e["url"] for e in d["evidence"]}
    for t in ("papers", "v_discussion_latest", "v_video_latest", "news_articles"):
        known |= {r[0] for r in con.execute(f"SELECT url FROM {t}")}
    import re
    for a in body["angles"]:
        if not all(a.get(k) for k in ("title", "idea", "evidence")):
            raise SystemExit("every angle needs title, idea and evidence")
    bad = [u for u in re.findall(r"https?://[^\s)\]>\"]+", json.dumps(body, ensure_ascii=False)) if u.rstrip(".,;") not in known]
    if bad:
        raise SystemExit("these links are not in the research database, so they cannot be cited: " + ", ".join(bad[:5]))
    con.execute("INSERT INTO annotations(opportunity_key,opportunity_id,body_json,author,created_at) VALUES(?,?,?,?,?)", (d["key"], oid, json.dumps(body, ensure_ascii=False), author, utcnow()))
    con.commit()


__all__ = ["dossier", "weekly", "health", "annotate", "ranked", "save", "injury_stories", "trending_now"]
