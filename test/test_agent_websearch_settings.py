"""Web search configuration: the vocabulary, the validators, and the key rule.

The validators run without a database or Flask app. The settings route test
uses a temporary database and never contacts a provider.

The rule this file exists for is the one in
`docs/design/55-agent/README.md`: a key is never returned by any endpoint, not
masked and not partial, and never appears in a message. That claim has to
resolve to a test or it is only a claim, so it is the first thing below.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from agent_engines_harness import agent_app, scratch_agent_db, signed_in

from services.agent import settings as agent_settings

# A value shaped like a real provider key: long enough that a redaction bug
# would be obvious, and distinctive enough to grep an entire payload for.
FAKE_KEY = "tvly-NotARealKeyJustForThisTest0123456789"


def _payload_text(value: object) -> str:
    """Flatten anything JSON-ish into one string, for a substring search.

    Args:
        value: The structure to flatten.

    Returns:
        Every scalar in the structure, joined, so a key hiding in a nested
        field is still found.
    """
    if isinstance(value, dict):
        return " ".join(_payload_text(item) for pair in value.items() for item in pair)
    if isinstance(value, (list, tuple)):
        return " ".join(_payload_text(item) for item in value)
    return str(value)


@pytest.fixture
def stored_keys(monkeypatch):
    """Report both keyed providers as configured, with no store behind it."""

    def fake_index() -> dict[str, dict[str, object]]:
        return {
            agent_settings.websearch_secret_name(provider): {
                "name": agent_settings.websearch_secret_name(provider),
                "fingerprint": "...6789 sha256:abcdef012345",
                "last_used_at": "2026-01-01T00:00:00+00:00",
                "has_value": True,
            }
            for provider in agent_settings.WEBSEARCH_KEYED_PROVIDER_IDS
        }

    monkeypatch.setattr(agent_settings, "_websearch_secret_index", fake_index)
    monkeypatch.setattr(
        agent_settings,
        "_load_all",
        lambda fresh=False: {
            agent_settings.KEY_WEBSEARCH_PROVIDER: "perplexity",
            agent_settings.KEY_WEBSEARCH_DAILY_CAP: "200",
            agent_settings.KEY_WEBSEARCH_MAX_CALLS_PER_TURN: "5",
        },
    )


def test_config_describes_every_key_and_shows_none(stored_keys):
    """The read model carries a boolean and a fingerprint, never a value."""
    config = agent_settings.get_websearch_config()

    assert FAKE_KEY not in _payload_text(config)
    for entry in config["providers"]:
        assert "api_key" not in entry
        assert set(entry) >= {"has_api_key", "api_key_fingerprint", "ready"}
        if entry["needs_key"]:
            assert entry["has_api_key"] is True
            assert entry["api_key_fingerprint"] == "...6789 sha256:abcdef012345"
        else:
            assert entry["has_api_key"] is False
            assert entry["api_key_fingerprint"] is None
        assert entry["ready"] is True


def test_a_refused_key_is_never_quoted_back():
    """A validation message names the field, never the value it refused.

    The messages from this function reach a log line and an HTTP response, so a
    message that echoed the submitted string would put a key in both.
    """
    spec = agent_settings.websearch_provider_spec("tavily")
    # Surrounding whitespace is stripped rather than refused, so the embedded
    # cases here carry theirs in the middle where stripping cannot reach it.
    for bad in (f"{FAKE_KEY} with a space", f"{FAKE_KEY[:8]}\n{FAKE_KEY[8:]}", FAKE_KEY * 40):
        with pytest.raises(ValueError) as caught:
            agent_settings._validated_websearch_key(spec, bad)
        assert FAKE_KEY not in str(caught.value)


def test_a_usable_key_survives_validation_unchanged():
    """Only surrounding whitespace is removed, so the stored value is the key."""
    spec = agent_settings.websearch_provider_spec("tavily")
    assert agent_settings._validated_websearch_key(spec, f"  {FAKE_KEY}  ") == FAKE_KEY


@pytest.mark.parametrize("blank", ["", "   ", None, 42, b"bytes"])
def test_a_blank_key_is_refused_rather_than_read_as_a_clear(blank):
    """Clearing a key is the DELETE route, so blank here is an error."""
    spec = agent_settings.websearch_provider_spec("tavily")
    with pytest.raises(ValueError):
        agent_settings._validated_websearch_key(spec, blank)


@pytest.mark.parametrize("provider", ["duckduckgo", " Tavily ", "PERPLEXITY"])
def test_the_provider_vocabulary_is_closed_and_case_insensitive(provider):
    """An id resolves whatever its case and padding, or it does not resolve."""
    assert agent_settings.websearch_provider_spec(provider).id in (
        agent_settings.WEBSEARCH_PROVIDER_IDS
    )


@pytest.mark.parametrize("provider", ["bing", "", None, "duckduckgo2"])
def test_an_unknown_provider_is_refused_at_the_edge(provider):
    """Writing one would leave the tool falling back while the UI claimed otherwise."""
    with pytest.raises(ValueError):
        agent_settings.websearch_provider_spec(provider)


def test_the_keyless_provider_may_not_hold_a_key():
    """DuckDuckGo takes no credential, so both key routes refuse it."""
    with pytest.raises(ValueError):
        agent_settings._keyed_provider_spec("duckduckgo")


@pytest.mark.parametrize(
    ("value", "maximum"),
    [(-1, 50), (51, 50), (10001, 10000), ("five", 50), (None, 50), (True, 50)],
)
def test_an_out_of_range_tunable_is_refused_not_clamped(value, maximum):
    """An operator who typed 5000 is told the ceiling, not silently given 50."""
    with pytest.raises(ValueError):
        agent_settings._validated_websearch_int("daily_cap", value, maximum)


@pytest.mark.parametrize(("value", "expected"), [(0, 0), (50, 50), ("7", 7), (7, 7)])
def test_a_tunable_in_range_is_taken_as_given(value, expected):
    """Zero is a real setting: it means the agent does not search at all."""
    assert agent_settings._validated_websearch_int("daily_cap", value, 50) == expected


def test_a_blank_perplexity_model_restores_the_shipped_default():
    """Clearing the field means "use the default", not "run no model"."""
    assert (
        agent_settings._validated_perplexity_model("   ")
        == agent_settings.DEFAULT_WEBSEARCH_PERPLEXITY_MODEL
    )


# The last case is written as an escape so this file itself stays pure ASCII,
# which is a house rule; the value under test is deliberately not.
@pytest.mark.parametrize("value", ["a b", "model\twith\ttabs", "x" * 200, "mod\u00e9l/name"])
def test_a_perplexity_model_id_is_a_plain_ascii_token(value):
    """This string is sent to a provider, so it is bounded before it is stored."""
    with pytest.raises(ValueError):
        agent_settings._validated_perplexity_model(value)


def test_an_unknown_setting_key_is_rejected_rather_than_ignored():
    """A typo that silently does nothing looks exactly like a setting that did not apply."""
    with pytest.raises(ValueError) as caught:
        agent_settings.update_websearch({"provdier": "tavily"})
    assert "provdier" in str(caught.value)


def test_a_key_may_not_travel_in_the_settings_payload():
    """Keys have their own routes, so this shape must not quietly accept one."""
    assert "api_key" not in agent_settings.WEBSEARCH_UPDATABLE_KEYS
    with pytest.raises(ValueError):
        agent_settings.update_websearch({"api_key": FAKE_KEY})


def test_the_literals_match_the_tool_module_they_were_copied_from():
    """The two copies must stay in step, and only a test can say that they are.

    `settings.py` repeats the setting keys, the secret prefix and the defaults
    rather than importing them, because `tools/websearch.py` pulls in `agno`
    and reading configuration must not require the agent runtime. That is a
    sound reason to duplicate and a bad reason to let them drift.
    """
    websearch = pytest.importorskip(
        "services.agent.tools.websearch",
        reason="the web search tools need the optional agno package",
    )

    assert agent_settings.WEBSEARCH_SECRET_PREFIX == websearch.SECRET_PREFIX
    assert agent_settings.KEY_WEBSEARCH_PROVIDER == websearch.SETTING_PROVIDER
    assert agent_settings.KEY_WEBSEARCH_PERPLEXITY_MODEL == websearch.SETTING_PERPLEXITY_MODEL
    assert agent_settings.KEY_WEBSEARCH_MAX_CALLS_PER_TURN == websearch.SETTING_MAX_CALLS_PER_TURN
    assert agent_settings.KEY_WEBSEARCH_DAILY_CAP == websearch.SETTING_DAILY_CAP
    assert agent_settings.KEY_WEBSEARCH_USAGE == websearch.SETTING_USAGE
    assert agent_settings.DEFAULT_WEBSEARCH_PROVIDER == websearch.DEFAULT_PROVIDER
    assert agent_settings.DEFAULT_WEBSEARCH_PERPLEXITY_MODEL == websearch.DEFAULT_PERPLEXITY_MODEL
    assert agent_settings.DEFAULT_WEBSEARCH_MAX_CALLS_PER_TURN == (
        websearch.DEFAULT_MAX_CALLS_PER_TURN
    )
    assert agent_settings.DEFAULT_WEBSEARCH_DAILY_CAP == websearch.DEFAULT_DAILY_CAP
    assert agent_settings.websearch_secret_name("tavily") == websearch.websearch_secret_name(
        "tavily"
    )
    assert set(agent_settings.WEBSEARCH_PROVIDER_IDS) == {
        websearch.PROVIDER_DUCKDUCKGO,
        *websearch.KEYED_LINK_PROVIDERS,
        *websearch.RESEARCH_PROVIDERS,
    }
    assert {spec.id for spec in agent_settings.WEBSEARCH_PROVIDERS if spec.research} == set(
        websearch.RESEARCH_PROVIDERS
    )
    assert agent_settings.KEY_WEBFETCH_PROVIDER == websearch.SETTING_FETCH_PROVIDER
    assert agent_settings.DEFAULT_WEBFETCH_PROVIDER == websearch.DEFAULT_FETCH_PROVIDER
    assert set(agent_settings.WEBFETCH_PROVIDER_IDS) == set(websearch.FETCH_PROVIDERS)


def test_the_providers_are_listed_by_name():
    labels = [spec.label for spec in agent_settings.WEBSEARCH_PROVIDERS]

    assert labels == [
        "DuckDuckGo",
        "Exa",
        "Firecrawl",
        "Perplexity",
        "SearchApi",
        "SerpApi",
        "Tavily",
        "TinyFish",
    ]


@pytest.mark.usefixtures("rollover_half_a_day_away")
def test_serpapi_selection_and_key_are_saved_through_the_api(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from database import agent_db
    from limiter import limiter

    _session, cleanup = scratch_agent_db(monkeypatch, tmp_path)
    monkeypatch.setattr(agent_db._VaultHolder, "vault", None)
    monkeypatch.setattr(limiter, "enabled", False)
    client = signed_in(agent_app(), "websearch-tests")
    url = "/agent/api/websearch"
    key = "fake-serpapi-saved-key"

    try:
        initial = client.get(url)
        assert initial.status_code == 200 and initial.json["data"]["provider"] == "duckduckgo"
        assert client.put(url, json={"provider": "serpapi"}).status_code == 200
        saved = client.put(f"{url}/providers/serpapi/key", json={"api_key": key})
        assert saved.status_code == 200

        loaded = client.get(url)
        assert loaded.status_code == 200 and loaded.json["data"]["provider"] == "serpapi"
        entry = next(row for row in loaded.json["data"]["providers"] if row["id"] == "serpapi")
        assert entry["ready"] and entry["has_api_key"]
        assert key not in saved.get_data(as_text=True) + loaded.get_data(as_text=True)
        assert agent_db.get_secret("websearch:serpapi") == key
    finally:
        cleanup()


def test_the_settings_page_names_the_providers_in_the_order_the_agent_asks_them():
    websearch = pytest.importorskip("services.agent.tools.websearch")
    page = (
        Path(__file__).parents[1] / "frontend/src/components/agent/config/settingsStatus.ts"
    ).read_text(encoding="utf-8")

    def order(name: str) -> tuple[str, ...]:
        listed = re.search(rf"const {name}[^=]*= \[([^\]]*)\]", page)
        assert listed, f"{name} is gone from the settings page"
        return tuple(re.findall(r"'(\w+)'", listed.group(1)))

    assert order("LINK_ORDER") == websearch.KEYED_LINK_PROVIDERS
    assert order("RESEARCH_ORDER") == websearch.RESEARCH_PROVIDERS
    # The page takes the first page provider in the order it is given.
    assert agent_settings.WEBFETCH_PROVIDER_IDS == websearch.FETCH_PROVIDERS


def test_the_page_reading_providers_are_keyed_link_providers():
    for provider in ("exa", "firecrawl", "tinyfish"):
        spec = agent_settings.websearch_provider_spec(provider)
        assert spec.needs_key and spec.fetch and spec.result_kind == "links"
        assert spec.tool == "web_search"
    assert not agent_settings.websearch_provider_spec("tavily").fetch
    assert agent_settings.WEBFETCH_PROVIDER_IDS == ("exa", "firecrawl", "tinyfish")


@pytest.mark.parametrize("provider", ["exa", "firecrawl", "tinyfish"])
def test_the_test_button_reads_a_page_too_where_the_key_can(monkeypatch, provider):
    websearch = pytest.importorskip("services.agent.tools.websearch")
    asked: list[str] = []

    def search(query, count, key):
        asked.append(f"search {key}")
        return websearch.ProviderOutcome(ok=True, provider=provider, results=({"url": "u"},))

    def fetch(url, key):
        asked.append(f"page {key}")
        return websearch.ProviderOutcome(ok=False, provider=provider, error="No page.")

    monkeypatch.setattr(websearch, "_LINK_SEARCH", {provider: search})
    monkeypatch.setattr(websearch, "_PAGE_FETCH", {provider: fetch})
    monkeypatch.setattr(agent_settings, "_load_all", lambda fresh=False: {})

    probe = agent_settings.probe_websearch_provider(provider, "typed")

    assert asked == ["search typed", "page typed"] and probe.ok is False


def test_config_reports_the_fetch_provider_and_whether_fetch_can_run(stored_keys):
    config = agent_settings.get_websearch_config()

    assert config["fetch_provider"] == agent_settings.DEFAULT_WEBFETCH_PROVIDER
    assert config["fetch_ready"] is True
    assert agent_settings.get_websearch_defaults()["fetch_provider"] == "firecrawl"


def test_fetch_is_not_ready_when_only_a_non_fetching_provider_has_a_key(monkeypatch):
    only_tavily = {"websearch:tavily": {"fingerprint": "f", "has_value": True}}
    monkeypatch.setattr(agent_settings, "_websearch_secret_index", lambda: only_tavily)
    monkeypatch.setattr(
        agent_settings, "_load_all", lambda fresh=False: {"webfetch_direct": "false"}
    )

    config = agent_settings.get_websearch_config()

    assert (config["fetch_direct"], config["fetch_ready"]) == (False, False)


def test_reading_pages_from_this_server_is_on_until_switched_off(monkeypatch):
    monkeypatch.setattr(agent_settings, "_websearch_secret_index", lambda: {})
    monkeypatch.setattr(agent_settings, "_load_all", lambda fresh=False: {})

    config = agent_settings.get_websearch_config()

    assert (config["fetch_direct"], config["fetch_ready"]) == (True, True)
    assert agent_settings.get_websearch_defaults()["fetch_direct"] is True


@pytest.mark.parametrize("value", ["false", 0, None, "off"])
def test_the_direct_read_switch_takes_only_true_or_false(value):
    with pytest.raises(ValueError, match="fetch_direct must be true or false"):
        agent_settings.update_websearch({"fetch_direct": value})


@pytest.mark.parametrize("provider", ["tavily", "perplexity", "duckduckgo", "bing", ""])
def test_a_provider_that_cannot_read_a_page_is_refused_as_the_fetch_provider(provider):
    with pytest.raises(ValueError, match="fetch_provider must be one of: exa, firecrawl, tinyfish"):
        agent_settings.update_websearch({"fetch_provider": provider})


def test_a_fetch_provider_choice_is_validated_before_anything_is_written(monkeypatch):
    written: list[str] = []
    from database import agent_db

    monkeypatch.setattr(agent_db, "set_setting", lambda key, value: written.append(key) or True)

    with pytest.raises(ValueError):
        agent_settings.update_websearch({"daily_cap": 50, "fetch_provider": "tavily"})

    assert written == []


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("screener.in", "screener.in"),
        ("https://www.Screener.in/company/TCS/", "screener.in"),
        ("  SCANX.trade  ", "scanx.trade"),
        ("http://user@scanx.trade:8080/x?y=1", "scanx.trade"),
    ],
)
def test_a_pasted_address_is_reduced_to_its_domain(typed, expected):
    assert agent_settings.normalise_source(typed) == expected


@pytest.mark.parametrize(
    "typed", ["", "screener", "not a site", "a..b", "-x.com", "x" * 200 + ".in"]
)
def test_something_that_is_not_a_website_is_refused(typed):
    with pytest.raises(ValueError, match="not a website address"):
        agent_settings.normalise_source(typed)


def test_preferred_sources_default_to_three_in_priority_order_and_empty_turns_them_off():
    assert agent_settings.preferred_sources_from(None) == (
        "screener.in",
        "scanx.trade",
        "tickertape.in",
    )
    assert agent_settings.preferred_sources_from("") == (
        "screener.in",
        "scanx.trade",
        "tickertape.in",
    )
    assert agent_settings.preferred_sources_from("[]") == ()
    assert agent_settings.preferred_sources_from('["scanx.trade"]') == ("scanx.trade",)


@pytest.mark.parametrize("raw", ["not json", '{"a": 1}', '["not a site"]'])
def test_a_damaged_preference_row_reads_as_the_default(raw):
    assert agent_settings.preferred_sources_from(raw) == (
        "screener.in",
        "scanx.trade",
        "tickertape.in",
    )


def test_preferred_sources_are_validated_before_anything_is_written(monkeypatch):
    written: list[str] = []
    from database import agent_db

    monkeypatch.setattr(agent_db, "set_setting", lambda key, value: written.append(key) or True)

    for bad in (["screener.in", "nonsense"], "a.com b.com c.com d.com e.com f.com", 5):
        with pytest.raises(ValueError):
            agent_settings.update_websearch({"daily_cap": 10, "preferred_sources": bad})

    assert written == []


def test_the_config_reports_the_preferred_sources(stored_keys):
    assert agent_settings.get_websearch_config()["preferred_sources"] == [
        "screener.in",
        "scanx.trade",
        "tickertape.in",
    ]
    assert agent_settings.get_websearch_defaults()["preferred_sources"] == [
        "screener.in",
        "scanx.trade",
        "tickertape.in",
    ]


def test_the_preferred_sources_key_matches_the_tool_module():
    websearch = pytest.importorskip(
        "services.agent.tools.websearch",
        reason="the web search tools need the optional agno package",
    )

    assert agent_settings.KEY_WEBSEARCH_PREFERRED_SOURCES == websearch.SETTING_PREFERRED_SOURCES
