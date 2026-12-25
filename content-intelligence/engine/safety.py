"""Keeps keys and tokens out of logs, error messages and reports."""
import logging
import re

_known = set()
_PARAM = re.compile(r"((?:access_token|client_secret|refresh_token|code|key|api_key)[\"']?\s*[=:]\s*[\"']?)[^&\s\"'#<>,}]{6,}", re.I)
_SHAPE = re.compile(r"AIza[\w-]{20,}|\b(?:IG|EAA)[\w-]{40,}")


def register(value):
    if value and len(value) >= 8:
        _known.add(value)
    return value


def scrub(s):
    s = str(s)
    for v in _known:
        s = s.replace(v, "[hidden]")
    return _SHAPE.sub("[hidden]", _PARAM.sub(r"\1[hidden]", s))


class ScrubFormatter(logging.Formatter):
    """Scrubs the finished line, including tracebacks."""

    def format(self, record):
        return scrub(super().format(record))
