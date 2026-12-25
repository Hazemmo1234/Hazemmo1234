"""Local count of API calls. Google and Meta keep the official numbers; this one prevents surprises."""
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config

# YouTube's daily limits since 1 June 2026: searches have their own bucket. Each reset is midnight Pacific time.
YT_LIMITS = {"search": 100, "general": 10_000}


def _con():
    config.DATA.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(config.DATA / "api_usage.db", timeout=30)
    c.execute("CREATE TABLE IF NOT EXISTS api_usage(day TEXT, api TEXT, bucket TEXT, method TEXT, calls INTEGER NOT NULL, units INTEGER NOT NULL, PRIMARY KEY(day,api,bucket,method))")
    return c


def day():
    return datetime.now(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d")


def add(api, bucket, method, units=1):
    c = _con()
    with c:
        c.execute("INSERT INTO api_usage VALUES(?,?,?,?,1,?) ON CONFLICT DO UPDATE SET calls=calls+1,units=units+excluded.units", (day(), api, bucket, method, units))
    c.close()


def used(api, bucket):
    c = _con()
    n = c.execute("SELECT IFNULL(SUM(units),0) FROM api_usage WHERE day=? AND api=? AND bucket=?", (day(), api, bucket)).fetchone()[0]
    c.close()
    return n


def caps():
    y = config.settings()["youtube"]
    return {"search": min(y["daily_searches"], YT_LIMITS["search"]), "general": min(y["daily_units"], YT_LIMITS["general"])}


def rows(days=14):
    c = _con()
    c.row_factory = sqlite3.Row
    r = [dict(x) for x in c.execute("SELECT * FROM api_usage WHERE day>=date('now',?) ORDER BY day DESC, api, bucket, method", (f"-{days} days",))]
    c.close()
    return r


def youtube_report():
    cap = caps()
    L = [f"YouTube Data API, {day()} (Pacific day). Counted on this computer only; the official figure is in Google Cloud > APIs & Services > Quotas.", ""]
    for b, name in (("search", "Searches"), ("general", "Everything else, units")):
        L.append(f"{name}: {used('youtube', b):,} used. This tool stops at {cap[b]:,}. Google's default limit is {YT_LIMITS[b]:,} a day.")
    hist = [r for r in rows() if r["api"] == "youtube"]
    if hist:
        L += ["", "Last 14 days:"] + [f"  {r['day']}  {r['method']:<16} {r['calls']:>5} calls  {r['units']:>6} units ({r['bucket']})" for r in hist]
    return "\n".join(L)
