"""Each section of /agent/config has an address the server serves, so a link or a reload opens it."""

import re
from pathlib import Path

import pytest
from flask import Flask
from werkzeug.exceptions import NotFound
from werkzeug.routing import MapAdapter

from blueprints.react_app import react_bp

SECTIONS = (
    Path(__file__).resolve().parents[1]
    / "frontend"
    / "src"
    / "components"
    / "agent"
    / "config"
    / "sections.ts"
)


def _slugs() -> list[str]:
    return re.findall(r"slug: '([a-z-]+)'", SECTIONS.read_text(encoding="utf-8"))


@pytest.fixture
def pages() -> MapAdapter:
    app = Flask(__name__)
    app.register_blueprint(react_bp)
    return app.url_map.bind("localhost")


def test_every_section_the_page_lists_is_served(pages: MapAdapter) -> None:
    slugs = _slugs()
    assert "models" in slugs
    for slug in slugs:
        assert pages.match(f"/agent/config/{slug}") == (
            "react.react_agent_config_section",
            {"section": slug},
        )
    assert pages.match("/agent/config") == ("react.react_agent_config", {})


def test_a_name_that_is_no_section_is_not_served(pages: MapAdapter) -> None:
    with pytest.raises(NotFound):
        pages.match("/agent/config/nothing")
