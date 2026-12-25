"""Your own Instagram professional account, through Meta's official Instagram API with Instagram Login.

Read-only: the only POST in this file exchanges a login code for a token. There is no scraping, no private messages,
and no other person's account. Competitor data is not available through this login (see DATA_SOURCES.md).
"""
import getpass
import hashlib
import json
import os
import secrets
from datetime import datetime, timedelta
from urllib.parse import parse_qs, urlencode, urlparse

from . import accounts, config, http, safety, usage
from .http import Blocked, RateLimited, SourceError
from .text import excerpt, is_question, is_spam, redact
from .timeutil import CAIRO, age_days, days_ago, iso, now, parse, utcnow

HOST = "https://graph.instagram.com"
BASIC, INSIGHTS, COMMENTS = "instagram_business_basic", "instagram_business_manage_insights", "instagram_business_manage_comments"
# Checked against Meta's insights reference on 25 Dec 2026. `plays` and `impressions` are retired; `views` replaced them.
METRICS = {
    "REELS": ["views", "reach", "likes", "comments", "shares", "saved", "total_interactions", "ig_reels_avg_watch_time", "ig_reels_video_view_total_time", "reels_skip_rate"],
    "FEED": ["views", "reach", "likes", "comments", "shares", "saved", "total_interactions", "follows", "profile_visits"],
}
ACCOUNT_METRICS = ["reach", "views", "accounts_engaged", "total_interactions", "likes", "comments", "shares", "saves"]
MEDIA_FIELDS = "id,caption,media_type,media_product_type,permalink,timestamp,like_count,comments_count"
MEDIA_FIELDS_MIN = "id,media_type,permalink,timestamp,like_count,comments_count"


class NotConnected(SourceError):
    pass


class TokenProblem(Blocked):
    pass


class PermissionMissing(SourceError):
    pass


class BadRequest(SourceError):
    pass


# --- token storage ----------------------------------------------------------
def token_file():
    return config.PRIVATE / "instagram_token.json"


def save_token(d):
    """Written to a private file and moved into place, readable by your user only."""
    p = accounts.private_dir() / "instagram_token.json"
    tmp = p.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, p)
    safety.register(d["access_token"])


def load_token():
    """The stored token, or one supplied by the environment (INSTAGRAM_ACCESS_TOKEN), which is then managed outside this tool."""
    if os.environ.get("INSTAGRAM_ACCESS_TOKEN"):
        return {"access_token": safety.register(os.environ["INSTAGRAM_ACCESS_TOKEN"]), "external": True}
    p = token_file()
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        safety.register(d["access_token"])
        return d
    except (ValueError, KeyError, TypeError):
        raise NotConnected("the stored token file is damaged. Connect again: ./ci instagram login") from None


def api_error(r):
    try:
        e = r.json().get("error", {})
    except (ValueError, AttributeError):
        e = {}
    if not isinstance(e, dict):
        e = {}
    code, sub = e.get("code"), e.get("error_subcode")
    msg = safety.scrub(e.get("message") or "no reason given")[:180]
    tag = f"Instagram error {code if code is not None else r.status_code}" + (f"/{sub}" if sub else "")
    if code in (190, 102):
        return TokenProblem(f"{tag}: the token is expired or was revoked. Connect again: ./ci instagram login")
    if code in (4, 17, 32, 613, 80002) or r.status_code == 429:
        return RateLimited(f"{tag}: Meta's request limit is reached. Try again in an hour")
    if code == 10 or code == 3 or (isinstance(code, int) and 200 <= code <= 299):
        return PermissionMissing(f"{tag}: permission missing. {msg}")
    if code == 100:
        return BadRequest(f"{tag}: {msg}")
    return SourceError(f"{tag}: {msg}")


def refresh(tok, force=False):
    """Extend the 60-day token. Meta allows it once the token is 24 hours old and not yet expired."""
    if tok.get("external"):
        return tok
    left = None if not tok.get("expires_at") else -age_days(tok["expires_at"])
    if left is not None and left <= 0:
        raise TokenProblem("the Instagram token has expired. Connect again: ./ci instagram login")
    if age_days(tok["obtained_at"]) < 1.01 or (not force and left is not None and left > 30):
        return tok
    usage.add("instagram", "calls", "refresh_access_token")
    r = http.get(f"{HOST}/refresh_access_token", {"grant_type": "ig_refresh_token", "access_token": tok["access_token"]}, raw=True)
    if r.status_code != 200:
        raise api_error(r)
    d = r.json()
    tok = {**tok, "access_token": d["access_token"], "obtained_at": utcnow(), "expires_at": iso(now() + timedelta(seconds=int(d["expires_in"])))}
    save_token(tok)
    return tok


# --- connecting -------------------------------------------------------------
def _hidden(prompt):
    return getpass.getpass(prompt).strip()


def connect_with_token():
    """For a token made with 'Generate token' in the Meta App Dashboard. The second choice: that button may grant more than reading, and Meta gives no way to see what it granted."""
    t = _hidden("Paste the Instagram token (it stays invisible), then press Enter: ")
    if len(t) < 30 or any(c.isspace() for c in t):
        raise SystemExit("That does not look like an Instagram token. Nothing was saved.")
    safety.register(t)
    # Meta does not say when this token was created, so the end date is unknown until the first refresh, a day from now.
    return _finish({"access_token": t, "obtained_at": utcnow(), "expires_at": None, "scopes": None})


def authorize_url(state, comments=False):
    cid = os.environ.get("INSTAGRAM_APP_ID")
    if not cid or not os.environ.get("INSTAGRAM_APP_SECRET"):
        raise SystemExit("Put INSTAGRAM_APP_ID and INSTAGRAM_APP_SECRET in .env first (see INSTALLATION.md, step 4), or use: ./ci instagram token")
    scopes = [BASIC, INSIGHTS] + ([COMMENTS] if comments else [])
    return "https://www.instagram.com/oauth/authorize?" + urlencode({"client_id": cid, "redirect_uri": redirect_uri(), "response_type": "code", "scope": ",".join(scopes), "state": state})


def redirect_uri():
    return os.environ.get("INSTAGRAM_REDIRECT_URI") or "https://localhost:8765/callback"


def read_callback(url, state):
    """The code from the address you were sent back to. A wrong state means the answer is not from this login."""
    u, want = urlparse(url.strip()), urlparse(redirect_uri())
    q = {k: v[0] for k, v in parse_qs(u.query).items()}
    if (u.scheme, u.netloc, u.path.rstrip("/")) != (want.scheme, want.netloc, want.path.rstrip("/")):
        raise SystemExit("That address is not the redirect address of this login. Nothing was saved.")
    if not secrets.compare_digest(q.get("state", ""), state):
        raise SystemExit("Security check failed: this address belongs to another login attempt. Start again.")
    if q.get("error"):
        raise SystemExit("Instagram reports that access was not granted. Nothing was saved.")
    if not q.get("code"):
        raise SystemExit("There is no login code in that address. Nothing was saved.")
    return q["code"].removesuffix("#_")


def login(comments=False):
    """Official OAuth flow (Business Login for Instagram)."""
    import webbrowser
    state = secrets.token_urlsafe(24)
    url = authorize_url(state, comments)
    print("Opening Instagram's own login page. If it does not open, copy this address into your browser:\n\n" + url +
          "\n\nAfter you approve, the browser shows a page that cannot load. That is expected: copy its full address.\n")
    webbrowser.open(url)
    code = read_callback(_hidden("Paste that address here (it stays invisible), then press Enter: "), state)
    return _finish(exchange(code))


def exchange(code):
    safety.register(code)
    app = {"client_id": os.environ["INSTAGRAM_APP_ID"], "client_secret": os.environ["INSTAGRAM_APP_SECRET"]}
    r = http.get("https://api.instagram.com/oauth/access_token", data={**app, "grant_type": "authorization_code", "redirect_uri": redirect_uri(), "code": code}, raw=True, retries=0)
    if r.status_code != 200:
        raise SystemExit(f"Instagram refused the login code ({r.status_code}). Codes work once, for one hour. Check that the app ID, app secret and redirect address match the Meta dashboard, then start again.")
    d = r.json()
    d = d["data"][0] if isinstance(d.get("data"), list) and d["data"] else d
    safety.register(d["access_token"])
    scopes = d.get("permissions")
    scopes = scopes.split(",") if isinstance(scopes, str) else scopes
    r = http.get(f"{HOST}/access_token", {"grant_type": "ig_exchange_token", "client_secret": app["client_secret"], "access_token": d["access_token"]}, raw=True)
    if r.status_code != 200:
        raise api_error(r)
    x = r.json()
    return {"access_token": x["access_token"], "obtained_at": utcnow(), "expires_at": iso(now() + timedelta(seconds=int(x["expires_in"]))), "scopes": [s.strip() for s in scopes] if scopes else None}


def _finish(tok):
    """Nothing is saved until the token has really read the account."""
    me = Client(tok).me()
    want = (os.environ.get("INSTAGRAM_USERNAME") or "").lstrip("@").lower()
    if want and (me.get("username") or "").lower() != want:
        raise SystemExit(f"This token belongs to @{me.get('username')}, not @{want}. Nothing was saved.")
    save_token({**tok, "username": me.get("username"), "user_id": me.get("user_id") or me.get("id")})
    return me


def disconnect():
    p = token_file()
    had = p.exists()
    p.unlink(missing_ok=True)
    return had


# --- API client -------------------------------------------------------------
class Client:
    def __init__(self, tok):
        self.token = safety.register(tok["access_token"])
        self.base = f"{HOST}/{config.settings()['instagram']['graph_version']}"
        self.busy = 0

    def get(self, path, **params):
        if self.busy >= config.settings()["instagram"]["stop_at_usage_percent"]:
            raise RateLimited(f"stopped early: Meta says {self.busy:.0f}% of this hour's allowance is used")
        usage.add("instagram", "calls", "media/" + path.split("/")[1] if "/" in path else "account")
        # The token goes in a header, never in the address.
        r = http.get(f"{self.base}/{path}", params, pause=0.3, headers={"Authorization": f"Bearer {self.token}"}, raw=True)
        self.busy = self._load(r.headers)
        if r.status_code != 200:
            raise api_error(r)
        return r.json()

    @staticmethod
    def _load(headers):
        worst = 0
        for h in ("X-App-Usage", "X-Business-Use-Case-Usage"):
            try:
                d = json.loads(headers.get(h) or "{}")
                rows = [d] if h == "X-App-Usage" else [x for v in d.values() for x in v]
                worst = max([worst, *(x.get(k) or 0 for x in rows for k in ("call_count", "total_cputime", "total_time"))])
            except (ValueError, TypeError, AttributeError):
                pass
        return worst

    def me(self):
        d = self.get("me", fields="id,user_id,username,name,account_type,followers_count,follows_count,media_count")
        d = d["data"][0] if isinstance(d.get("data"), list) and d["data"] else d
        if not (d.get("user_id") or d.get("id")):
            raise SourceError("Instagram answered without an account id")
        return d

    def pages(self, path, limit, **params):
        """Follow cursors, not Meta's 'next' address: that address contains the token."""
        got, after = 0, None
        while got < limit:
            d = self.get(path, limit=min(50, limit - got), **params, **({"after": after} if after else {}))
            rows = d.get("data") or []
            yield from rows
            got += len(rows)
            pg = d.get("paging") or {}
            after = (pg.get("cursors") or {}).get("after")
            if not rows or not after or not pg.get("next"):
                return

    def insights(self, path, metrics, bad, **params):
        """Values Instagram returned. One unsupported metric makes Meta refuse the whole request, so then each is asked alone."""
        ask = [m for m in metrics if m not in bad]
        if not ask:
            return {}
        try:
            return values(self.get(f"{path}/insights", metric=",".join(ask), **params))
        except BadRequest as e:
            out, refused = {}, {}
            for m in ask:
                try:
                    out.update(values(self.get(f"{path}/insights", metric=m, **params)))
                except BadRequest as x:
                    refused[m] = str(x)
            if len(refused) == len(ask):
                raise e      # nothing works for this item: the item is the problem, not a metric
            bad.update(refused)
            return out


def values(d):
    out = {}
    for m in d.get("data") or []:
        v = (m.get("total_value") or {}).get("value")
        if v is None and m.get("values"):
            v = m["values"][0].get("value")
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            out[m["name"]] = v
    return out


def kind_of(m):
    k = m.get("media_product_type")
    return k if k in METRICS else "REELS" if "/reel/" in (m.get("permalink") or "") else "FEED"


# --- collection -------------------------------------------------------------
def collect(force=False):
    if not load_token():
        return "not connected"
    con = accounts.connect()
    cfg = config.settings()["instagram"]
    with accounts.OwnRun(con, "instagram") as run:
        tok = load_token()
        try:
            tok = refresh(tok)
        except TokenProblem:
            raise
        except SourceError as e:
            run.problem(f"token could not be renewed yet: {e}")
        c = Client(tok)
        me = c.me()
        aid = accounts.save_account(con, "instagram", me.get("user_id") or me["id"], me.get("username"), me.get("name"), me.get("account_type"), f"https://www.instagram.com/{me.get('username')}/")
        accounts.save_account_metrics(con, aid, {"followers": me.get("followers_count"), "following": me.get("follows_count"), "media_count": me.get("media_count")}, "instagram_api")
        accounts.note(con, "instagram", BASIC, "working")
        run.detail["account"] += 1
        con.commit()

        try:
            rows = list(c.pages("me/media", cfg["max_media"], fields=MEDIA_FIELDS))
        except BadRequest:
            rows = list(c.pages("me/media", cfg["max_media"], fields=MEDIA_FIELDS_MIN))
        todo = []
        for m in rows:
            mid = accounts.save_media(con, aid, m["id"], kind_of(m), m.get("permalink"), excerpt(redact(m.get("caption")), 300) or None, m.get("timestamp"))
            todo.append((mid, m))
        con.commit()
        run.detail["posts listed"] += len(rows)
        _media(con, c, run, cfg, todo, force)
        _days(con, c, run, aid)
        _comments(con, c, run, cfg, todo, me.get("username"), force)
    con.close()
    return run.status


def _due(stamp, published, cfg, force):
    age = age_days(published)
    hours = cfg["insights_refresh_hours_new"] if age is None or age < 30 else cfg["insights_refresh_hours_old"]
    return force or not stamp or age_days(stamp) * 24 >= hours


def _media(con, c, run, cfg, todo, force):
    bad, denied, silent = {k: {} for k in METRICS}, None, 0
    for mid, m in todo:
        if not _due(con.execute("SELECT metrics_at FROM media WHERE id=?", (mid,)).fetchone()[0], m.get("timestamp"), cfg, force):
            continue
        k, vals = kind_of(m), {}
        if not denied:
            try:
                vals = c.insights(m["id"], METRICS[k], bad[k])
                run.detail["posts with insights"] += bool(vals)
            except PermissionMissing as e:
                denied = str(e)
            except (Blocked, RateLimited):
                raise
            except SourceError as e:        # for example: posted before the account became professional
                silent += 1
                accounts.note(con, "instagram", "posts without insights", "unavailable", f"{silent} posts. Last reason: {e}")
        # Counts from the post itself fill in only what insights did not return.
        accounts.save_media_metrics(con, mid, {"likes": m.get("like_count"), "comments": m.get("comments_count"), **vals}, "instagram_api")
        con.commit()
    if denied:
        accounts.note(con, "instagram", INSIGHTS, "not granted", denied)
        run.problem("insights permission is missing, so reach, views, saves and shares are unavailable")
    elif run.detail["posts with insights"]:
        accounts.note(con, "instagram", INSIGHTS, "working")
    if run.detail["posts with insights"] and not silent:
        con.execute("DELETE FROM notes WHERE platform='instagram' AND item='posts without insights'")
    if run.detail["posts with insights"]:
        con.execute("DELETE FROM notes WHERE platform='instagram' AND item LIKE 'metric %'")
        for k, d in bad.items():
            for metric, why in d.items():
                accounts.note(con, "instagram", f"metric {metric} ({k.lower()})", "unavailable", why)


def _days(con, c, run, aid):
    """Account totals for each finished day, 28 days back. The newest three are read again, because Meta reports late."""
    have = {r[0] for r in con.execute("SELECT DISTINCT day FROM account_days WHERE account_id=?", (aid,))}
    today, bad = now().astimezone(CAIRO).date(), {}
    for i in range(1, 29):
        d = today - timedelta(days=i)
        if i > 3 and d.isoformat() in have:
            continue
        a, b = (int(datetime(x.year, x.month, x.day, tzinfo=CAIRO).timestamp()) for x in (d, d + timedelta(days=1)))
        try:
            v = c.insights("me", ACCOUNT_METRICS, bad, period="day", metric_type="total_value", since=a, until=b)
        except (Blocked, RateLimited):
            raise
        except SourceError as e:
            run.problem(f"daily account totals: {e}")
            break
        con.executemany("INSERT OR REPLACE INTO account_days VALUES(?,?,?,?,?)", [(aid, d.isoformat(), k, x, utcnow()) for k, x in v.items()])
        run.detail["days"] += bool(v)
        con.commit()


def _comments(con, c, run, cfg, todo, me, force):
    """Only with the optional comments permission. Usernames are compared with your own, then dropped."""
    todo = [(mid, m) for mid, m in todo if m.get("comments_count")]
    empty = read = 0
    for mid, m in todo[:cfg["max_comment_media"]]:
        last = con.execute("SELECT comments_at FROM media WHERE id=?", (mid,)).fetchone()[0]
        if last and not force and age_days(last) * 24 < cfg["comments_refresh_hours"]:
            continue
        try:
            rows = list(c.pages(f"{m['id']}/comments", cfg["max_comments_per_media"], fields="id,text,timestamp,like_count,username"))
        except PermissionMissing:
            accounts.note(con, "instagram", COMMENTS, "not granted", "Optional. Without it the text of comments cannot be read; comment counts still work.")
            return
        except (Blocked, RateLimited):
            raise
        except SourceError as e:
            run.problem(f"comments: {e}")
            return
        if not rows:
            empty += 1
            if empty >= 3 and not read:
                accounts.note(con, "instagram", COMMENTS, "no comments returned", "Posts have comments but Instagram returned none. Most likely the optional comments permission was not granted.")
                return
            continue
        read += 1
        t = utcnow()
        for x in rows:
            text = x.get("text") or ""
            if not text.strip() or is_spam(text) or (me and (x.get("username") or "").lower() == me.lower()):
                continue
            con.execute("INSERT OR REPLACE INTO comments VALUES(?,?,?,?,?,?,?)", (mid, hashlib.sha256(str(x["id"]).encode()).hexdigest()[:24], redact(excerpt(text)), int(is_question(text)),
                                                                              x.get("like_count"), iso(parse(x.get("timestamp"))), t))
            run.detail["comments"] += 1
        if len(rows) < cfg["max_comments_per_media"]:       # complete list: comments deleted on Instagram are deleted here
            con.execute("DELETE FROM comments WHERE media_id=? AND last_seen<?", (mid, t))
        con.execute("UPDATE media SET comments_at=? WHERE id=?", (t, mid))
        con.commit()
    if read:
        accounts.note(con, "instagram", COMMENTS, "working")


# --- status -----------------------------------------------------------------
def status():
    """Connection facts without the token. 'connected' means the last real call worked."""
    out = {"connected": False, "state": "not connected", "username": None, "expires_at": None, "days_left": None, "scopes": None, "notes": []}
    try:
        tok = load_token()
    except NotConnected as e:
        return {**out, "state": str(e)}
    if accounts.db_path().exists():
        con = accounts.connect()
        out["notes"] = [dict(r) for r in con.execute("SELECT item, status, message, at FROM notes WHERE platform='instagram' ORDER BY item")]
        f = accounts.freshness(con, "instagram")
        out["fresh"] = f
        con.close()
    if not tok:
        return out
    out.update(username=tok.get("username"), expires_at=tok.get("expires_at"), scopes=tok.get("scopes"), external=bool(tok.get("external")))
    if tok.get("expires_at"):
        out["days_left"] = -age_days(tok["expires_at"])
        if out["days_left"] <= 0:
            return {**out, "state": "token expired"}
    last = (out.get("fresh") or {}).get("last")
    if not last:
        return {**out, "state": "token saved, nothing collected yet"}
    if last["status"] == "failed":
        return {**out, "state": "last collection failed"}
    return {**out, "connected": True, "state": "connected"}


def test_connection():
    """Live check with the stored token: one call per permission."""
    tok = load_token()
    if not tok:
        raise SystemExit("Not connected. Run: ./ci instagram login")
    c, out = Client(tok), []
    try:
        me = c.me()
        out.append(("Account", True, f"@{me.get('username')}, {me.get('account_type') or 'type not returned'}, {me.get('media_count', 'unknown')} posts"))
        media = c.get("me/media", fields=MEDIA_FIELDS_MIN, limit=10).get("data") or []
        out.append(("Posts", bool(media), f"{len(media)} read" if media else "none returned"))
    except SourceError as e:
        return out + [("Account" if not out else "Posts", False, str(e))]
    old = [m for m in media if (age_days(m.get("timestamp")) or 0) >= 2] or media
    if old:
        try:
            v = c.insights(old[0]["id"], METRICS[kind_of(old[0])], {})
            out.append(("Insights", bool(v), f"returned: {', '.join(v)}" if v else "no values returned (Instagram can take 48 hours)"))
        except SourceError as e:
            out.append(("Insights", False, str(e)))
    talk = next((m for m in media if m.get("comments_count")), None)
    if talk:
        try:
            n = len(c.get(f"{talk['id']}/comments", fields="id", limit=5).get("data") or [])
            out.append(("Comments (optional)", n > 0, f"{n} read" if n else "none returned: the optional permission is probably not granted"))
        except SourceError as e:
            out.append(("Comments (optional)", False, str(e)))
    return out
