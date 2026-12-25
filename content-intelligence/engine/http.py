"""One polite HTTP client: per-host spacing, honest failure types, no block evasion."""
import time
from urllib.parse import urlparse

import requests

UA = "content-intelligence-engine/1.0 (local research tool)"
_last = {}
_session = requests.Session()
_session.headers["User-Agent"] = UA


class SourceError(Exception):
    kind = "error"


class Blocked(SourceError):
    """The source or the local network refuses us. Stop asking this source for this run."""
    kind = "blocked"


class RateLimited(SourceError):
    kind = "rate_limited"


def get(url, params=None, pause=1.0, timeout=30, retries=2, headers=None, raw=False, data=None):
    """raw=True returns 4xx answers instead of raising, so the caller can read the API's own error code. data makes it a POST."""
    host = urlparse(url).netloc
    for attempt in range(retries + 1):
        wait = _last.get(host, 0) + pause - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last[host] = time.monotonic()
        try:
            r = _session.request("POST" if data else "GET", url, params=params, data=data, timeout=timeout, headers=headers, allow_redirects=not raw)
        except requests.exceptions.ProxyError as e:
            if "403" in str(e) or attempt == retries:
                raise Blocked(f"network refused {host} (check the firewall or allowed hosts)") from e
            time.sleep(4 * (attempt + 1))
            continue
        except requests.RequestException as e:
            if attempt == retries:
                raise SourceError(f"{host}: {type(e).__name__}") from e
            time.sleep(2 * (attempt + 1))
            continue
        if raw and r.status_code < 500:
            return r
        if r.status_code == 429:
            ra = r.headers.get("Retry-After", "")
            delay = int(ra) if ra.isdigit() else 15 * (attempt + 1)
            if attempt == retries or delay > 90:
                raise RateLimited(f"{host} answered 429 (too many requests)")
            time.sleep(delay)
            continue
        if r.status_code in (401, 403):
            raise Blocked(f"{host} answered {r.status_code}")
        if r.status_code >= 500 and attempt < retries:
            time.sleep(3 * (attempt + 1))
            continue
        if raw:
            return r
        if r.status_code >= 400:
            raise SourceError(f"{host} answered {r.status_code}")
        return r
