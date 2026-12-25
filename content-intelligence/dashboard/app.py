"""Local research dashboard. Shows only rows stored in the database; empty means not collected."""
import html
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine import config, db, report, scoring, signals  # noqa: E402
from engine.text import normalize  # noqa: E402
from engine.timeutil import CAIRO, cairo, cairo_date, parse  # noqa: E402
from engine.trends import LABELS, explain  # noqa: E402

BLUE, GREY = "#257de0", "#9a9a9a"
st.set_page_config(page_title="Content Intelligence", layout="wide")
st.markdown("""<style>
[data-testid="stMarkdownContainer"] li, [data-testid="stMarkdownContainer"] p, [data-testid="stMarkdownContainer"] td {unicode-bidi: plaintext; text-align: start;}
.block-container {padding-top: 2.5rem; max-width: 1200px;}
</style>""", unsafe_allow_html=True)




con = db.connect()
stamp = tuple(con.execute("SELECT IFNULL(MAX(id),0) FROM collector_runs").fetchone()) + tuple(con.execute("SELECT IFNULL(MAX(id),0) FROM analysis_runs").fetchone()) + tuple(con.execute("SELECT IFNULL(MAX(id),0) FROM annotations").fetchone())
topics = {r["id"]: r for r in con.execute("SELECT * FROM topics WHERE active=1 ORDER BY name")}
run = scoring.latest_run(con)


@st.cache_data(show_spinner="Reading the database")
def get_outliers(_con, topic, stamp):
    return signals.outliers(_con, topic)


@st.cache_data(show_spinner="Grouping headlines")
def get_stories(_con, days, stamp):
    return signals.injury_stories(_con, days, 2)


SECTIONS = ["Content opportunities", "Trending in Egypt", "Emerging fitness topics", "Rehabilitation questions", "Sports injury news", "Competitor outliers", "Scientific research", "Historical trends", "Source health"]
with st.sidebar:
    st.title("Content Intelligence")
    section = st.radio("Section", SECTIONS, label_visibility="collapsed")
    st.divider()
    topic = st.selectbox("Topic", [None, *topics], format_func=lambda t: "All topics" if t is None else f"{topics[t]['name']} · {topics[t]['name_ar'] or ''}")
    query = st.text_input("Search", placeholder="ركبة, ACL…")
    span = st.date_input("Published between", (date.today() - timedelta(days=365), date.today()))
    platform = st.multiselect("Platform", ["youtube", "reddit"], placeholder="All platforms")
nq = normalize(query)
d0, d1 = (span[0], span[1]) if isinstance(span, tuple) and len(span) == 2 else (date(2000, 1, 1), date.today())


def in_range(ts):
    """Items without a known date stay visible: hiding them would hide missing data."""
    d = parse(ts)
    return d is None or d0 <= d.astimezone(CAIRO).date() <= d1


def hit(*fields):
    return not nq or nq in normalize(" ".join(str(f or "") for f in fields))


def empty(msg="Nothing in the database matches these filters."):
    st.info(msg)


def table(rows, cols, height=None):
    df = pd.DataFrame(rows)
    for k in cols:
        if df[k].dtype == object or str(df[k].dtype).startswith("str"):
            df[k] = df[k].map(lambda v: "" if v is None or v is pd.NaT or v != v else v) if not any(hasattr(v, "year") for v in df[k]) else df[k]
    st.dataframe(df[list(cols)], hide_index=True, width="stretch", column_config=cols, **({"height": height} if height else {}))


C, L, N = st.column_config.TextColumn, st.column_config.LinkColumn, st.column_config.NumberColumn
link = lambda label="Source": L(label, display_text="open", width="small")  # noqa: E731

st.header(section)
if not run and section != "Source health":
    st.warning("Nothing analysed yet. Run `./ci daily` first.")
    st.stop()

if section == "Content opportunities":
    a, b, c = st.columns(3)
    order = a.selectbox("Sort by", ["Recommended", "Score", "Confidence", "Trend"])
    conf = b.multiselect("Confidence", ["HIGH", "MEDIUM", "LOW"], placeholder="Any confidence")
    kind = c.selectbox("Type", ["All", "Topics", "News stories"])
    rows = [r for r in report.ranked(con, run) if (not topic or r["topic_id"] == topic) and hit(r["title"], r["name_ar"]) and (not conf or r["confidence"] in conf) and (kind == "All" or (r["kind"] == "event") == (kind == "News stories"))]
    if order == "Score":
        rows.sort(key=lambda r: -r["total"])
    elif order == "Confidence":
        rows.sort(key=lambda r: ["HIGH", "MEDIUM", "LOW"].index(r["confidence"]))
    elif order == "Trend":
        rows.sort(key=lambda r: ([*signals._rank, "event"].index(r["trend_class"]), -r["total"]))
    if not rows:
        empty()
    else:
        for r in rows:
            r["trend"] = LABELS.get(r["trend_class"], "News story").split(":")[0]
            r["missing"] = 100 - r["available_max"]
            r["flags"] = (r["flags"] or "").replace("\n", " · ")
        table(rows, {"title": C("Opportunity", width="large"), "name_ar": C("Arabic"), "total": st.column_config.ProgressColumn("Score /100", min_value=0, max_value=100, format="%.0f"), "missing": N("Not measurable", format="%.0f pts"), "confidence": C("Confidence"), "trend": C("Trend"), "flags": C("Warnings")})
        ids = {r["id"]: r for r in rows}
        pick = st.selectbox("Open the evidence for", list(ids), format_func=lambda i: f"{ids[i]['total']:.0f} · {ids[i]['title']}")
        st.markdown(report.dossier(con, pick, 3))

elif section == "Trending in Egypt":
    st.caption("Google's own Trending Now list for Egypt. Volumes are Google's rounded minimums. All subjects are listed; matches with our topics come first.")
    m = db.matcher()
    rows = []
    for r in con.execute("SELECT * FROM trending_now ORDER BY volume_min DESC"):
        ids = m.match(f"{r['query']} {r['news_title'] or ''}")
        if in_range(r["started_at"]) and hit(r["query"], r["news_title"]) and (not topic or topic in ids):
            rows.append({**dict(r), "topics": ", ".join(topics[i]["name"] for i in ids if i in topics), "started": cairo(r["started_at"])})
    rows.sort(key=lambda r: (not r["topics"], -(r["volume_min"] or 0)))
    if rows and not any(r["topics"] for r in rows):
        st.info("None of Egypt's trending searches right now is about fitness, injury or rehabilitation.")
    table(rows, {"query": C("Search", width="medium"), "volume_text": C("Searches, at least"), "topics": C("Our topic"), "started": C("Started (Cairo)"), "news_title": C("Related headline", width="large"), "news_url": link("Headline")}, 560) if rows else empty()

elif section == "Emerging fitness topics":
    rows = []
    for r in con.execute("SELECT topic_id, title, trend_class, signals_json FROM opportunities WHERE run_id=? AND kind='topic'", (run,)):
        s = json.loads(r["signals_json"])["search"]
        if (topic and r["topic_id"] != topic) or not hit(r["title"], *(t["keyword"] for t in s["terms"])):
            continue
        t = s["best"]
        rows.append({"topic": r["title"], "cls": r["trend_class"], "trend": LABELS.get(r["trend_class"], r["trend_class"]), "keyword": t["keyword"] + (" (broader term)" if t["proxy"] else "") if t else "–", "growth": (t["trend"].get("growth") or 0) * 100 if t else None,
                     "yoy": t["trend"]["yoy"] * 100 if t and t["trend"].get("yoy") is not None else None, "rel": (s["relative_demand"] or {}).get("ratio"), "rising": "، ".join(f"{q['query']} {q['formatted']}" for q in s["rising"][:4]), "url": t["url"] if t else None})
    rows.sort(key=lambda r: (signals._rank.index(r["cls"]), -(r["rel"] or 0)))
    n = sum(r["cls"] in ("emerging", "rising") for r in rows)
    st.markdown(f"**{n} of {len(rows)} topics show a sustained rise in Egyptian Google searches.**" if n else "**No topic shows a sustained rise in Egyptian Google searches right now.**")
    st.caption(f"Growth compares the last 6 settled weeks with the 12 before. Demand is relative to «{config.settings()['google_trends']['anchor']}» = 1. Neither is a search volume. Google's newest two weeks are ignored because they swing wildly for small terms.")
    table(rows, {"topic": C("Topic", width="medium"), "trend": C("Trend", width="medium"), "keyword": C("Search term"), "growth": N("6 weeks vs 12 before", format="%+.0f%%"), "yoy": N("vs last year", format="%+.0f%%"), "rel": N("Relative demand", format="%.2f"), "rising": C("Rising related searches", width="large"), "url": link("Google Trends")}, 600) if rows else empty()

elif section == "Rehabilitation questions":
    c1, c2 = st.columns([1, 1])
    eg = c1.toggle("Egyptian signals only", help="Egyptian dialect or an Egyptian community. A rule-based guess, not a location.")
    allq = c2.toggle("Include statements, not only questions")
    names = {k: v["name"] for k, v in topics.items()}
    rows = []
    for r in con.execute("SELECT d.*, GROUP_CONCAT(it.topic_id) tids FROM v_discussion_latest d JOIN item_topics it ON it.item_type='discussion' AND it.item_id=d.id GROUP BY d.id ORDER BY d.published_at DESC"):
        tids = r["tids"].split(",")
        if (allq or r["is_question"]) and (not eg or r["egypt_signal"]) and (not topic or topic in tids) and (not platform or r["platform"] in platform) and in_range(r["published_at"]) and hit(r["title"], r["excerpt"]):
            rows.append({"text": r["title"] or r["excerpt"], "topics": ", ".join(names.get(t, t) for t in tids), "intent": report.INTENT.get(r["intent"], r["intent"]), "platform": r["platform"], "date": parse(r["published_at"]), "likes": r["score"], "url": r["url"]})
    st.caption(f"{len(rows)} items. YouTube comment dates are approximate without an API key. Reddit's public feeds carry no vote counts.")
    table(rows, {"text": C("What people say", width="large"), "topics": C("Topic"), "intent": C("Intent"), "platform": C("Platform"), "date": st.column_config.DateColumn("Published"), "likes": N("Likes"), "url": link()}, 620) if rows else empty()

elif section == "Sports injury news":
    days = st.slider("Days back", 3, 60, 14)
    rows = [s for s in get_stories(con, days, stamp) if (not topic or s["topic_id"] == topic) and hit(*(i["title"] for i in s["items"]))]
    st.caption("Headlines grouped into stories covered by at least two outlets. Body parts are the ones named in headlines; the engine does not infer a diagnosis.")
    if not rows:
        empty()
    for s in rows[:25]:
        with st.expander(f"{s['outlets']} outlets · {s['title']}"):
            st.write(f"{s['articles']} headlines, {cairo_date(s['first'])} to {cairo_date(s['last'])}. Body parts named: {', '.join(f'{k} ({v})' for k, v in s['body_parts'].items()) or 'none'}. Recurrence mentioned in {s['recurrence_mentions']}.")
            st.markdown("\n".join(f"- {cairo_date(i['published_at'])}, {report.esc(i['outlet'])}: {report.link(i['title'], i['url'])}" for i in s["items"][:15]))

elif section == "Competitor outliers":
    c1, c2, c3 = st.columns(3)
    only = c1.toggle("Outliers only", True)
    lang = c2.selectbox("Language", ["Arabic", "English", "All"])
    comp = c3.toggle("Followed competitors only")
    cfg = config.settings()["scoring"]
    st.caption(f"An outlier has at least {cfg['outlier_ratio']:g}x the median views of the same channel's videos of the same format and similar age. Without a fair baseline no ratio is shown.")
    rows = [{**v, "date": parse(v["published_at"]), "eng": v["engagement_rate"] * 100 if v["engagement_rate"] is not None else None, "note": v.get("baseline_note") or f"{v['baseline_n']} videos, median {v['baseline_median']:,.0f}"} for v in get_outliers(con, topic, stamp)
            if (not only or v["outlier"]) and in_range(v["published_at"]) and hit(v["title"], v["channel"]) and (lang == "All" or (v["language"] in ("ar", "arz")) == (lang == "Arabic")) and (not comp or v["is_competitor"])]
    table(rows[:400], {"title": C("Video", width="large"), "channel": C("Channel"), "ratio": N("vs channel median", format="%.1fx"), "views": N("Views", format="localized"), "views_per_day": N("Views/day", format="localized"), "eng": N("Engagement", format="%.1f%%"), "date": st.column_config.DateColumn("Published"), "note": C("Baseline"), "url": link("Video")}, 620) if rows else empty()

elif section == "Scientific research":
    lvl = st.multiselect("Study design level", ["strong", "moderate", "limited", "anecdotal"], placeholder="Any level", help="Strong: guidelines, meta-analyses, systematic reviews. Moderate: randomised trials. Design only; study quality is not appraised.")
    rows = [dict(r) for r in con.execute("SELECT p.*, GROUP_CONCAT(it.topic_id) tids FROM papers p JOIN item_topics it ON it.item_type='paper' AND it.item_id=p.id WHERE p.evidence_level!='none' GROUP BY p.id ORDER BY p.year DESC, IFNULL(p.citations,0) DESC")]
    rows = [r for r in rows if (not topic or topic in r["tids"].split(",")) and (not lvl or r["evidence_level"] in lvl) and hit(r["title"], r["journal"])]
    st.caption(f"{len(rows)} papers from PubMed and Europe PMC. The date filter does not apply here.")
    table(rows, {"title": C("Paper", width="large"), "study_type": C("Design"), "evidence_level": C("Level"), "journal": C("Journal"), "year": N("Year", format="%d"), "citations": N("Citations"), "url": link("PubMed")}, 620) if rows else empty()

elif section == "Historical trends":
    pick = [topic] if topic else st.multiselect("Topics (up to 6)", list(topics), default=[t for t in ("low_back_pain", "acl", "shoulder_pain", "disc_sciatica") if t in topics], max_selections=6, format_func=lambda t: topics[t]["name"])
    prop = st.segmented_control("Search on", ["web", "youtube"], default="web", format_func=lambda x: {"web": "Google", "youtube": "YouTube"}[x]) or "web"
    st.caption("Each chart has its own 0 to 100 scale set by Google, so heights cannot be compared between charts. The grey end is provisional and ignored by the trend rules.")
    prov = config.settings()["google_trends"]["provisional_points"]
    shown = 0
    cols = st.columns(2)
    for t in pick:
        s = signals.search_signals(con, t)
        b = s["best"] if prop == "web" else s["youtube"]
        b = b or next((x for x in s["terms"] if x["property"] == prop), None)
        pts = con.execute("SELECT date, value, partial FROM search_points WHERE observation_id=? ORDER BY date", (b["observation_id"],)).fetchall() if b else []
        with cols[shown % 2]:
            shown += 1
            st.markdown(f"**{html.escape(topics[t]['name'])}**" + (f" · {html.escape(b['keyword'])}" if b else ""))
            if not pts:
                st.write("No measurable searches in Egypt for this term.")
                continue
            df = pd.DataFrame([{"date": pd.Timestamp(p["date"][:10]), "index": p["value"]} for p in pts])
            cut = max(len(df) - prov - sum(p["partial"] for p in pts), 1)
            tip = [alt.Tooltip("date:T", title="Week of", format="%d %b %Y"), alt.Tooltip("index:Q", title="Relative interest")]
            x = alt.X("date:T", title=None, axis=alt.Axis(grid=False, format="%b %Y", tickCount=5))
            y = alt.Y("index:Q", title=None, scale=alt.Scale(domain=[0, 100]), axis=alt.Axis(tickCount=3, gridColor="#ececec", domain=False, ticks=False))
            near = alt.selection_point(nearest=True, on="pointerover", fields=["date"], empty=False)
            ch = (alt.Chart(df[:cut]).mark_line(color=BLUE, strokeWidth=2).encode(x=x, y=y) + alt.Chart(df[cut - 1:]).mark_line(color=GREY, strokeWidth=2).encode(x=x, y=y)
                  + alt.Chart(df).mark_circle(size=70, color=BLUE).encode(x=x, y=y, tooltip=tip, opacity=alt.condition(near, alt.value(1), alt.value(0))).add_params(near))
            st.altair_chart(ch.properties(height=190).configure_view(stroke=None), width="stretch")
            st.caption(explain(b["trend"]) + f" [Open in Google Trends]({b['url']})")
            with st.popover("Data table"):
                st.dataframe(df, hide_index=True)
    st.subheader("Our own history")
    hist = pd.DataFrame([dict(r) for r in con.execute("SELECT r.created_at, s.topic_id, s.metric, s.value FROM historical_snapshots s JOIN analysis_runs r ON r.id=s.run_id WHERE s.metric IN ('score','discussions','videos','outliers','injury_news_7d','relative_demand')")])
    if not hist.empty and pick:
        hist = hist[hist.topic_id.isin(pick)]
        hist["run"] = hist.created_at.map(cairo)
        st.dataframe(hist.pivot_table(index=["topic_id", "run"], columns="metric", values="value", sort=False).reset_index(), hide_index=True, width="stretch")
        st.caption("One row per analysis run. This becomes useful after a few weeks of daily runs.")

elif section == "Source health":
    rows = [{**r, "last": cairo(r["last_success"]) if r["last_success"] else "never", "status": r["status"] or "never run"} for r in report.health_rows(con)]
    bad = [r["name"] for r in rows if r["status"] in ("failed", "partial", "never run") and r["id"] != "youtube_api"]
    n = sum(r["id"] != "youtube_api" or r["status"] != "never run" for r in rows)
    st.markdown(f"**{n - len(bad)} of {n} sources are working.**" + (f" Needs attention: {', '.join(bad)}." if bad else ""))
    table(rows, {"name": C("Source", width="medium"), "status": C("Last run"), "last": C("Last success (Cairo)"), "records": N("Records"), "new_records": N("New"), "error": C("Problem", width="large"), "note": C("Good to know", width="large")}, 530)
    st.caption(report.LIMITS)
