"""Collector registry. Every collector is isolated: one failing source never stops the rest."""
import logging

from .collectors import news, reddit, science, search, youtube

log = logging.getLogger("ci")

COLLECTORS = {
    "trends": search.collect_trends,
    "trending": search.collect_trending_now,
    "suggest": search.collect_suggest,
    "youtube": youtube.collect,
    "comments": youtube.collect_comments,
    "transcripts": youtube.collect_transcripts,
    "reddit": reddit.collect,
    "gdelt": news.collect_gdelt,
    "googlenews": news.collect_google_news,
    "rss": news.collect_rss,
    "pubmed": science.collect_pubmed,
    "europepmc": science.collect_europepmc,
}
ALIASES = {"news": ["gdelt", "googlenews", "rss"], "science": ["pubmed", "europepmc"], "search": ["trends", "trending", "suggest"],
           "social": ["reddit", "comments"], "video": ["youtube", "comments", "transcripts"]}


def run(con, names=None, force=False, topic=None):
    todo = []
    for n in names or COLLECTORS:
        todo += ALIASES.get(n, [n])
    out = {}
    for n in dict.fromkeys(todo):
        if n not in COLLECTORS:
            raise SystemExit(f"Unknown source '{n}'. Choose from: {', '.join([*COLLECTORS, *ALIASES])}")
        if topic and n in ("trending", "gdelt", "rss"):
            continue
        try:
            r = COLLECTORS[n](con, force=force, topic=topic)
            out[n] = [x.status for x in r] if isinstance(r, list) else r.status if r else "skipped"
        except Exception as e:  # noqa: BLE001 - setup failure of one collector (import, config)
            con.rollback()
            log.error("%s could not start: %s: %s", n, type(e).__name__, e)
            out[n] = f"crashed: {type(e).__name__}: {e}"
    return out
