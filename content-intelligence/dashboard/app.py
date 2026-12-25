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
from engine import accounts, config, db, instagram, report, scoring, signals, usage  # noqa: E402
from engine.collectors import youtube_api  # noqa: E402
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
OFFICIAL = youtube_api.active()
YT = "Source: [YouTube](https://www.youtube.com). Read with the YouTube Data API and shown as YouTube returned it on the date shown. Deleted here after 30 days."


@st.cache_data(show_spinner="Reading the database")
def get_outliers(_con, topic, stamp):
    return signals.outliers(_con, topic)


@st.cache_data(show_spinner="Grouping headlines")
def get_stories(_con, days, stamp):
    return signals.injury_stories(_con, days, 2)


SECTIONS = ["My Instagram Performance", "My YouTube Performance", "Competitor Intelligence", "Content opportunities", "Trending in Egypt", "Emerging fitness topics", "Rehabilitation questions", "Sports injury news", "Scientific research", "Historical trends", "Source health"]
with st.sidebar:
    st.title("Content Intelligence")
    section = st.radio("Section", SECTIONS, index=SECTIONS.index("Content opportunities"), label_visibility="collapsed")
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


SRC = {"youtube_keyless": "Public pages, no key"}
C, L, N = st.column_config.TextColumn, st.column_config.LinkColumn, st.column_config.NumberColumn
link = lambda label="Source": L(label, display_text="open", width="small")  # noqa: E731



def num(v, f=",.0f"):
    return "not returned" if v is None else format(v, f)


def line(df, y, title):
    """One series over time."""
    base = alt.Chart(df).encode(x=alt.X("date:T", title=None, axis=alt.Axis(grid=False, format="%d %b", tickCount=6)), y=alt.Y(f"{y}:Q", title=None, scale=alt.Scale(zero=False), axis=alt.Axis(tickCount=3, gridColor="#ececec", domain=False, ticks=False)),
                                tooltip=[alt.Tooltip("date:T", title="Date", format="%d %b %Y"), alt.Tooltip(f"{y}:Q", title=title, format=",.0f")])
    st.markdown(f"**{title}**")
    st.altair_chart((base.mark_line(color=BLUE, strokeWidth=2) + base.mark_circle(color=BLUE, size=50)).properties(height=190).configure_view(stroke=None), width="stretch")


def own_account(platform, name):
    """First-party data only: reads data/private/accounts.db and nothing from the research database."""
    if not accounts.db_path().exists():
        return
    own = accounts.connect()
    fresh, acc = accounts.freshness(own, platform), accounts.account(own, platform)
    if fresh["last"]:
        when = f"Last successful update {cairo(fresh['last_success'])} Cairo time" if fresh["last_success"] else "No successful update yet"
        {"fresh": st.success, "stale": st.warning}.get(fresh["state"], st.error)(f"Data is {fresh['state']}. {when}.", icon={"fresh": ":material/check_circle:", "stale": ":material/schedule:"}.get(fresh["state"], ":material/error:"))
        if fresh["last"]["error"]:
            st.warning(f"Last run reported: {fresh['last']['error']}")
    if not acc:
        return
    snap = {}
    for r in own.execute("SELECT * FROM account_snapshots WHERE account_id=? ORDER BY taken_at", (acc["id"],)):
        snap.setdefault(r["metric"], []).append(r)
    rows = accounts.posts(own, platform)
    judged = [r for r in rows if r["ratio"] is not None]
    st.markdown(f"**{html.escape(acc['name'] or acc['username'] or '')}**" + (f" · @{html.escape((acc['username'] or '').lstrip('@'))}" if acc["username"] else ""))
    c = st.columns(4)
    last = lambda m: snap[m][-1]["value"] if m in snap else None  # noqa: E731
    c[0].metric("Followers" if platform == "instagram" else "Subscribers", num(last("followers")))
    c[1].metric("Posts" if platform == "instagram" else "Videos", num(last("media_count")))
    api = platform == "youtube" and OFFICIAL
    if api:
        c[2].metric("Total views", num(last("views_total")))
        st.caption(YT)
    else:
        c[2].metric("Posts compared fairly", len(judged))
        c[3].metric("Unusually strong", sum(r["verdict"] == "unusually strong" for r in judged))

    left, right = st.columns(2)
    foll = pd.DataFrame([{"date": pd.Timestamp(r["taken_at"]), "n": r["value"]} for r in snap.get("followers", [])])
    days = pd.DataFrame([{"date": pd.Timestamp(r["day"]), "n": r["value"]} for r in own.execute("SELECT day, value FROM account_days WHERE account_id=? AND metric='reach' ORDER BY day", (acc["id"],))])
    with left:
        if len(foll) > 1:
            line(foll, "n", "Followers" if platform == "instagram" else "Subscribers")
        else:
            st.caption("The follower chart starts after the second update.")
    with right:
        if len(days) > 1:
            line(days, "n", "Accounts reached per day")

    st.subheader("Your videos" if api else "Posts against your own history")
    p = config.settings()["performance"]
    st.caption("Your videos are not rated here, because YouTube does not allow new metrics from its API data without approval." if api else f"Each post is compared with the median views of your own posts of the same format and similar age. {p['strong_ratio']:g}x or more is unusually strong. Posts younger than {p['mature_days']} days are not judged. "
               "These comparisons are calculated by this tool" + (", not by Instagram. An empty cell means Instagram did not return the number." if platform == "instagram" else ", not by YouTube. An empty cell means YouTube did not return the number."))
    kinds = sorted({r["kind"] for r in rows})
    a, b = st.columns(2)
    kind = a.selectbox("Format", ["All", *kinds], key=platform + "k", format_func=lambda k: {"REELS": "Reels", "FEED": "Feed posts", "short": "Up to 3 minutes", "video": "Longer videos"}.get(k, k))
    order = b.selectbox("Sort by", ["Newest", "Views"] if api else ["Strongest against your history", "Newest", "Views"], key=platform + "o")
    show = [r for r in rows if (kind == "All" or r["kind"] == kind) and in_range(r["published_at"]) and hit(r["title"])]
    show.sort(key=lambda r: {"Newest": -(parse(r["published_at"]).timestamp() if r["published_at"] else 0), "Views": -(r["metrics"].get("views") or 0)}.get(order, -(r["ratio"] or 0)))
    pct = lambda v: None if v is None else v * 100  # noqa: E731
    out = [{"title": r["title"] or "(no caption returned)", "date": parse(r["published_at"]), "ratio": r["ratio"], "verdict": r["verdict"], "why": "; ".join(r["why"]), **{k: r["metrics"].get(k) for k in ("views", "reach", "likes", "comments", "shares", "saved")},
            "watch": r["metrics"]["ig_reels_avg_watch_time"] / 1000 if r["metrics"].get("ig_reels_avg_watch_time") is not None else None, "save_rate": pct(r["save_rate"]), "share_rate": pct(r["share_rate"]), "url": r["url"]} for r in show]
    cols = {"title": C("Post", width="large"), "date": st.column_config.DateColumn("Published"), "verdict": C("Result"), "ratio": N("vs your median", format="%.1fx"), "views": N("Views", format="localized"), "likes": N("Likes", format="localized"), "comments": N("Comments", format="localized")}
    if api:
        cols = {k: v for k, v in cols.items() if k not in ("verdict", "ratio")}
    if platform == "instagram":
        cols |= {"reach": N("Reach", format="localized"), "shares": N("Shares", format="localized"), "saved": N("Saves", format="localized"), "save_rate": N("Saves/reach", format="%.2f%%"), "share_rate": N("Shares/reach", format="%.2f%%"), "watch": N("Avg watch", format="%.1f s"), "why": C("What stood out", width="medium")}
    table(out, {**cols, "url": link("Post")}, 480) if out else empty("No stored posts match these filters.")

    if rows:
        with st.expander("History of one post"):
            ids = {r["id"]: r for r in rows}
            pick = st.selectbox("Post", list(ids), key=platform + "p", format_func=lambda i: f"{cairo_date(ids[i]['published_at'])} · {(ids[i]['title'] or 'no caption')[:80]}")
            h = pd.DataFrame([dict(r) for r in own.execute("SELECT taken_at, metric, value FROM media_snapshots WHERE media_id=? ORDER BY taken_at", (pick,))])
            if h.empty:
                st.write("No numbers stored for this post.")
            else:
                h["Updated"] = h.taken_at.map(cairo)
                st.dataframe(h.pivot_table(index="Updated", columns="metric", values="value", sort=False).reset_index(), hide_index=True, width="stretch")
    if platform == "instagram":
        st.subheader("Questions your audience keeps asking")
        q = accounts.questions(own)
        if q["groups"]:
            st.caption(f"{q['total']} questions found in comments on your posts. Usernames are not stored.")
            for g in q["groups"]:
                with st.expander(f"{g['aspect']}: {g['questions']} questions on {g['posts']} posts"):
                    st.markdown("\n".join(f"- {report.esc(e['text'])} ({report.link('post', e['post'])})" for e in g["examples"]))
        else:
            st.write("No comment questions stored. Reading comment text needs the optional comments permission.")
    if platform == "youtube":
        st.caption("Public numbers only. Watch time, retention and traffic sources need a Google login, which this tool does not ask for. YouTube's rules limit this history to 30 days.")
    own.close()


st.header(section)
if section == "My Instagram Performance":
    s = instagram.status()
    if not s["connected"]:
        st.info(f"Instagram: {s['state']}." + (" Run `./ci instagram token` in a terminal. INSTALLATION.md, step 4, has the full guide." if "not connected" in s["state"] or "expired" in s["state"] else " Run `./ci instagram collect`."))
    else:
        st.markdown(f"**Connected**{' to @' + html.escape(s['username']) if s['username'] else ''}. " + ("The end date of the access is set in the Meta dashboard." if s["unified"] else f"Access ends {cairo_date(s['expires_at'])} and is renewed automatically by the daily run." if s["expires_at"] else "The end date of the access is known after the first automatic renewal."))
    own_account("instagram", "Instagram")
    if s["notes"]:
        st.subheader("Permissions and missing metrics")
        table([{**n, "when": cairo(n["at"])} for n in s["notes"]], {"item": C("Item", width="medium"), "status": C("Status"), "message": C("Detail", width="large"), "when": C("Checked (Cairo)")})
    st.stop()
if section == "My YouTube Performance":
    import os
    if not os.environ.get("YOUTUBE_CHANNEL"):
        st.info("Your channel is not set up. Run `./ci youtube mine @yourhandle` in a terminal.")
    own_account("youtube", "YouTube")
    st.stop()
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
    if OFFICIAL and (not platform or "youtube" in platform):
        yt = [{**r, "date": parse(r["published_at"]), "seen": parse(r["fetched_at"])} for r in youtube_api.comments(topic) if in_range(r["published_at"]) and hit(r["text"])]
        st.subheader("Comments on YouTube")
        st.caption(YT + " Grouped by the search that found the video. The filters above do not apply.")
        table(yt[:500], {"text": C("Comment", width="large"), "video": C("Video"), "likes": N("Likes"), "date": st.column_config.DateColumn("Published"), "seen": st.column_config.DateColumn("Read on"), "url": link("On YouTube")}, 420) if yt else empty("No comments stored. Run `./ci collect youtube comments`.")
        st.subheader("Other sources")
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

elif section == "Competitor Intelligence" and OFFICIAL:
    st.caption("Public data about other YouTube channels. Your own account is never included here. Instagram competitors are not available through your own account's connection.")
    c1, c2 = st.columns(2)
    lang = c1.selectbox("Title language", ["Arabic", "English", "All"])
    comp = c2.toggle("Followed channels only")
    st.caption(YT)
    mine = accounts.own_youtube_id()
    rows = [{**v, "date": parse(v["published_at"]), "seen": parse(v["fetched_at"])} for v in youtube_api.videos(topic) if v["channel_id"] != mine and in_range(v["published_at"]) and hit(v["title"], v["channel"])
            and (lang == "All" or (v["language"] in ("ar", "arz")) == (lang == "Arabic")) and (not comp or v["followed"])]
    table(rows[:400], {"title": C("Video", width="large"), "channel": C("Channel"), "views": N("Views", format="localized"), "likes": N("Likes", format="localized"), "comments": N("Comments", format="localized"), "date": st.column_config.DateColumn("Published"), "url": link("On YouTube"), "seen": st.column_config.DateColumn("Read on"), "found_by": C("Found by searching")}, 520) if rows else empty("No videos stored for these filters. Run `./ci collect youtube`.")
    with st.expander("Why there is no outlier ratio"):
        st.write(youtube_api.WHY_NOT + " The opportunity scores in this dashboard are this tool's own. They use no YouTube API data.")
    st.subheader("Channels")
    ch = [{**c, "followed": "yes" if c["followed"] else "", "seen": parse(c["fetched_at"])} for c in youtube_api.channels() if c["id"] != mine and hit(c["title"]) and (not comp or c["followed"])]
    table(ch[:200], {"title": C("Channel", width="large"), "followed": C("Followed"), "subscribers": N("Subscribers", format="localized"), "videos": N("Videos", format="localized"), "views": N("Total views", format="localized"), "seen": st.column_config.DateColumn("Read on"), "url": link("On YouTube")}, 360) if ch else empty("No channels stored yet.")

elif section == "Competitor Intelligence":
    st.caption("Public data about other YouTube channels. Your own account is never included here. Instagram competitors are not available: the connected Instagram login only covers your own account.")
    c1, c2, c3 = st.columns(3)
    only = c1.toggle("Outliers only", True)
    lang = c2.selectbox("Language", ["Arabic", "English", "All"])
    comp = c3.toggle("Followed competitors only")
    cfg = config.settings()["scoring"]
    st.caption(f"An outlier has at least {cfg['outlier_ratio']:g}x the median views of the same channel's videos of the same format and similar age, and stands clear of that channel's normal ups and downs. Ratios are calculated by this tool, not by YouTube. Without a fair baseline no ratio is shown.")
    rows = [{**v, "src": SRC.get(v["metrics_source"], "unknown"), "date": parse(v["published_at"]), "eng": v["engagement_rate"] * 100 if v["engagement_rate"] is not None else None, "note": v.get("baseline_note") or f"{v['baseline_n']} videos, median {v['baseline_median']:,.0f}"} for v in get_outliers(con, topic, stamp)
            if (not only or v["outlier"]) and in_range(v["published_at"]) and hit(v["title"], v["channel"]) and (lang == "All" or (v["language"] in ("ar", "arz")) == (lang == "Arabic")) and (not comp or v["is_competitor"])]
    table(rows[:400], {"title": C("Video", width="large"), "channel": C("Channel"), "ratio": N("vs channel median", format="%.1fx"), "strength": C("Reliability"), "views": N("Views", format="localized"), "views_per_day": N("Views/day", format="localized"), "eng": N("Engagement", format="%.1f%%"), "date": st.column_config.DateColumn("Published"), "note": C("Baseline"), "src": C("Collected by"), "url": link("Video")}, 520) if rows else empty()
    st.subheader("Channels")
    ch = [c for c in signals.channel_table(con) if hit(c["title"]) and c["videos"] >= 5 and (not comp or c["is_competitor"])]
    ch.sort(key=lambda c: (-c["is_competitor"], -(c["median_views_long"] or 0)))
    table([{**c, "followed": "yes" if c["is_competitor"] else "", "src": SRC.get(c["source_id"], "unknown")} for c in ch[:200]], {"title": C("Channel", width="large"), "followed": C("Followed"), "subscribers": N("Subscribers", format="localized"), "videos": N("Videos stored"), "median_views_long": N("Median views, longer videos", format="localized"), "src": C("Collected by"), "url": link("Channel")}, 360) if ch else empty()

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
    st.subheader("YouTube API quota today")
    st.text(usage.youtube_report())
