"""Renders every dashboard section, on an empty database and on the real one if it exists."""
import re
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from engine import config, db, scoring

APP = Path(__file__).resolve().parent.parent / "dashboard" / "app.py"
SECTIONS = re.findall(r'"([^"]+)"', re.search(r"SECTIONS = \[(.*?)\]", APP.read_text(encoding="utf-8")).group(1))


def render(section):
    at = AppTest.from_file(str(APP), default_timeout=120).run()
    at.sidebar.radio[0].set_value(section).run()
    assert not at.exception, at.exception
    return at


def test_sections():
    assert len(SECTIONS) == 11 and {"My YouTube Performance", "My Instagram Performance", "Competitor Intelligence"} <= set(SECTIONS)


@pytest.mark.parametrize("section", SECTIONS)
def test_empty_database(section, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "e.db")
    monkeypatch.setattr(config, "PRIVATE", tmp_path / "private")
    c = db.connect()
    db.sync_topics(c)
    scoring.analyze(c)
    c.close()
    assert render(section).header[0].value == section


@pytest.mark.skipif(not config.DB_PATH.exists(), reason="no collected data yet")
@pytest.mark.parametrize("section", SECTIONS)
def test_real_database(section):
    render(section)
