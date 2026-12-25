"""Sports news: GDELT, Google News RSS for Egypt, publisher RSS feeds. Headlines and links only."""
import json
import re

import feedparser

from .. import config, http
from ..db import link, matcher
from ..http import SourceError
from ..text import detect_language, normalize
from ..timeutil import iso, parse, utcnow
from .base import Run

INJURY = re.compile(r"اصاب[هات]\w*|يصاب|مصاب|تمزق|قطع في|الصليبي|جراحه|شد عضلي|التواء|تاهيل|يغيب عن|غياب|تعافي|يتعافي|عودته|كسر في|\binjur\w*|\bhamstring|\bacl\b|\bankle|\bknee|\bachilles|"
                    r"\bgroin|\bcalf|\bsidelined|\bsurgery|\brecover\w*|\brehab\w*|ruled out|return from|\bwithdraw\w*|\bmuscle|\bstrain\b|\btorn\b")
SPORT = re.compile(r"لاعب|منتخب|مباراه|الدوري|الاهلي|الزمالك|بيراميدز|صلاح|مرموش|كاس|الملاعب|نادي|مدرب|ليفربول|ريال|برشلونه|سيتي|يونايتد|ارسنال|تشيلسي|مهاجم|مدافع|حارس|هداف|بطوله|تنس|بادل|ماراثون|رياض|"
                   r"\bplayer|\bmatch|\bleague|\bcup\b|\bfootball|\bsoccer|\btennis|\bpadel|\bcoach|\bmidfielder|\bstriker|\bdefender|\bwinger|\bgoalkeeper|\bclub\b|\bseason|\bathlete|\bmarathon|\bolympi|\bsalah\b|"
                   r"\bpremier|\bliga\b|\bmanager|\bsquad|\bnba\b|\bnfl\b|\bmlb\b|\bgame|\bopen\b|\bquarterback|\bfc\b|\bunited\b|\bmadrid|\barsenal|\bchelsea|\bliverpool")
NOT_SPORT = re.compile(r"حادث|انقلاب سياره|قصف|غاره|اطلاق نار|مصرع|حريق|جيش|اسرائيل|غزه|شهيد|مشاجره|سرقه|زلزال|تصادم|عقار|\bcrash|\bshooting|\bwar\b|\bstabb|\bearthquake|\bpolice|\bkilled\b")

QUERIES = {
    # GDELT indexes an English machine translation of every article: Arabic coverage is found with
    # English words plus a language filter. Arabic keywords return nothing.
    "gdelt": [
        ("eg_injury", '(injury OR injured OR "cruciate ligament" OR rehabilitation) (player OR club OR match) sourcecountry:EG sourcelang:arabic'),
        ("eg_players", '(Salah OR Marmoush OR "Al Ahly" OR Zamalek) (injury OR injured OR muscle) sourcelang:arabic'),
        ("football_injury", '(hamstring OR "ACL injury" OR "ankle injury" OR "groin injury") (football OR striker OR midfielder) sourcelang:english'),
        ("tennis_padel", '(tennis OR padel) (injury OR withdraws OR rehab) sourcelang:english'),
        ("return_play", '("return from injury" OR "injury comeback") (footballer OR athlete OR runner) sourcelang:english'),
    ],
    "google_news": [
        ("ar", "إصابة لاعب الدوري المصري"), ("ar", "إصابة محمد صلاح"), ("ar", "إصابة الأهلي الزمالك تأهيل"), ("ar", "الرباط الصليبي لاعب"),
        ("ar", "إصابة العضلة الخلفية لاعب"), ("ar", "إصابة منتخب مصر"), ("ar", "إصابة الكاحل لاعب"), ("ar", "إصابات البادل"),
        ("ar", "العضلة الضامة لاعب"), ("en", "hamstring injury footballer"), ("en", "ACL injury return to play"), ("en", "tennis player injury withdraws"),
        ("en", "padel injury"), ("en", "marathon runner injury comeback"),
    ],
}


def is_injury_story(title):
    n = normalize(title)
    return bool(INJURY.search(n)) and bool(SPORT.search(n)) and not NOT_SPORT.search(n)


def store(con, run, m, source, url, title, outlet, lang, country, published):
    title = re.sub(r"\s+", " ", title or "").strip()
    if not title or not re.match(r"https?://", url or ""):
        return
    inj = is_injury_story(title)
    ids = m.match(title)
    if not inj and not ids:
        return          # not our subject
    cur = con.execute("INSERT OR IGNORE INTO news_articles(source_id,url,title,title_norm,outlet,language,country,is_injury,published_at,collected_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (source, url, title, normalize(title), outlet, lang, country, int(inj), iso(parse(published)), utcnow()))
    run.count(cur.rowcount)
    if cur.rowcount:
        link(con, "news", cur.lastrowid, ids)


def collect_gdelt(con, force=False, topic=None):
    cfg = config.settings()["news"]
    m = matcher()
    with Run(con, "gdelt", force) as run:
        def one(name, q):
            r = http.get("https://api.gdeltproject.org/api/v2/doc/doc",
                         {"query": q, "mode": "artlist", "format": "json", "maxrecords": 100, "timespan": cfg["gdelt_timespan"], "sort": "datedesc"},
                         pause=cfg["gdelt_pause_seconds"], timeout=60)
            try:
                arts = json.loads(r.text, strict=False).get("articles", [])
            except ValueError as e:      # GDELT reports query errors as plain text with status 200
                raise SourceError(f"GDELT: {r.text[:120].strip()}") from e
            for a in arts:
                store(con, run, m, "gdelt", a["url"], a["title"], a.get("domain"), "ar" if a.get("language") == "Arabic" else "en", a.get("sourcecountry"), a.get("seendate"))
        for name, q in run.units(QUERIES["gdelt"], cfg["refresh_hours"], lambda x: "|".join(x)):
            run.attempt(f"{name}|{q}", lambda: one(name, q))
    return run


def collect_google_news(con, force=False, topic=None):
    cfg = config.settings()["news"]
    m = matcher()
    jobs = QUERIES["google_news"]
    if topic:
        jobs = [("en" if k["language"] == "en" else "ar", k["text"]) for k in
                con.execute("SELECT text,language FROM keywords WHERE topic_id=? AND probe=1", (topic,))]
    with Run(con, "google_news", force) as run:
        def one(lang, q):
            loc = {"hl": "ar", "gl": "EG", "ceid": "EG:ar"} if lang == "ar" else {"hl": "en-US", "gl": "US", "ceid": "US:en"}
            r = http.get("https://news.google.com/rss/search", {"q": f"{q} when:14d", **loc}, pause=2)
            for e in feedparser.parse(r.content).entries:
                outlet = (e.get("source") or {}).get("title")
                title = e.get("title", "")
                if outlet and title.endswith(f" - {outlet}"):
                    title = title[: -len(outlet) - 3]
                store(con, run, m, "google_news", e.get("link"), title, outlet, lang, "EG" if lang == "ar" else None, e.get("published"))
        for lang, q in run.units(jobs, cfg["refresh_hours"], lambda x: "|".join(x)):
            run.attempt(f"{lang}|{q}", lambda: one(lang, q))
    return run


def collect_rss(con, force=False, topic=None):
    cfg = config.settings()["news"]
    m = matcher()
    with Run(con, "publisher_rss", force, max_failures=99) as run:
        def one(f):
            d = feedparser.parse(http.get(f["url"], pause=1).content)
            if not d.entries:
                raise SourceError("feed is empty or not RSS")
            for e in d.entries:
                store(con, run, m, "publisher_rss", e.get("link"), e.get("title"), f["name"], f.get("language") or detect_language(e.get("title")), f.get("country"),
                      e.get("published") or e.get("updated"))
        for f in cfg["feeds"]:           # one dead publisher must not stop the others
            run.stop = False
            if run.fresh(f["name"], cfg["refresh_hours"]):
                run.skipped += 1
            else:
                run.attempt(f["name"], lambda: one(f))
    return run
