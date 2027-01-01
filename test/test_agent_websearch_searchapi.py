"""SearchApi as a web search provider.

Three things have to hold. SearchApi reports an empty search and a failed one
inside the same 200 answer, so the two must not be confused. A result carries
base64 images beside its text, and none of them may reach the model. And some
results are Google redirects, which have to say what site they lead to and must
not be handed to a page reader as if they were the page.
"""

import json

import pytest

pytest.importorskip("agno")

from services.agent.tools import ToolContext, base, websearch

KEY = "searchapi-secret-key"
SCREENER = "https://www.screener.in/company/RELIANCE/"
GOTO = "https://www.google.com/goto?url=CAESabcDEF"
IMAGE = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUg=="
ROW = {"position": 1, "title": "Reliance", "link": SCREENER, "snippet": "PE 24"}
NO_RESULTS = "Google didn't return any results."


class _Response:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status_code = status

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


def _answer(monkeypatch, body, status=200):
    """Answer every SearchApi request with ``body`` and hand back what was sent."""
    sent: dict = {}

    def get(url, **kwargs):
        sent.update(url=url, **kwargs)
        return _Response(body, status)

    monkeypatch.setattr(websearch, "_get", get)
    monkeypatch.setattr(websearch, "_mark_key_used", lambda name: sent.update(used=name))
    return sent


def _toolkit(monkeypatch, keys=("searchapi",), provider="searchapi"):
    monkeypatch.setattr(websearch, "_configured_provider", lambda: provider)
    monkeypatch.setattr(websearch, "_configured_fetch_provider", lambda: "firecrawl")
    monkeypatch.setattr(websearch, "_direct_fetch_enabled", lambda: True)
    monkeypatch.setattr(websearch, "_provider_key", lambda name: KEY if name in keys else "")
    monkeypatch.setattr(websearch, "_get_setting", lambda key, default: default)
    monkeypatch.setattr(websearch, "_setting_int", lambda key, default, lo, hi: default)
    monkeypatch.setattr(websearch, "_read_usage", lambda: ("2027-01-01", 0))
    monkeypatch.setattr(websearch, "_increment_usage", lambda: 1)
    context = ToolContext(api_key="k", extras={"user_message": "reliance results today"})
    return websearch.WebSearchToolkit(context)


def _body(text):
    return json.loads(text[text.index("{") : text.rindex("}") + 1])


def _no_duckduckgo(monkeypatch):
    asked: list[str] = []

    def search(query, count):
        asked.append(query)
        return websearch.ProviderOutcome(ok=True, provider="duckduckgo", results=())

    monkeypatch.setattr(websearch, "_duckduckgo_search", search)
    return asked


# ---------------------------------------------------------------------------
# The request and the rows
# ---------------------------------------------------------------------------


def test_a_search_sends_the_query_and_keeps_the_key_in_the_header(monkeypatch):
    sent = _answer(monkeypatch, {"organic_results": [{**ROW, "date": "Dec 4, 2026"}]})

    outcome = websearch._searchapi_search("reliance pe site:screener.in", 5, KEY)

    assert sent == {
        "url": websearch.SEARCHAPI_URL,
        "params": {"engine": "google", "q": "reliance pe site:screener.in"},
        "headers": {"Authorization": f"Bearer {KEY}"},
        "timeout": websearch.SEARCH_TIMEOUT_SECONDS,
        "used": "searchapi",
    }
    assert outcome.ok and outcome.results == (
        {"title": "Reliance", "url": SCREENER, "snippet": "PE 24", "published": "Dec 4, 2026"},
    )


def test_only_as_many_results_as_asked_for_are_kept_and_unusable_rows_do_not_count(monkeypatch):
    rows = [
        "not a row",
        {"title": "No address"},
        {"title": "An image", "link": IMAGE},
        {"title": "A script", "link": "javascript:alert(1)"},
        *({**ROW, "link": f"https://example.com/{n}"} for n in range(5)),
    ]
    _answer(monkeypatch, {"organic_results": rows})

    outcome = websearch._searchapi_search("reliance", 2, KEY)

    assert [row["url"] for row in outcome.results] == [
        "https://example.com/0",
        "https://example.com/1",
    ]


def test_no_base64_image_reaches_the_model(monkeypatch):
    row = {
        **ROW,
        "favicon": IMAGE,
        "thumbnail": IMAGE,
        "sitelinks": {"inline": [{"title": "x", "image": IMAGE}]},
    }
    _answer(
        monkeypatch,
        {
            "organic_results": [row, {"title": "An image", "link": IMAGE}],
            "knowledge_graph": {"image": IMAGE},
        },
    )

    text = _toolkit(monkeypatch).web_search("reliance results")

    assert "data:image" not in text and "base64" not in text
    assert _body(text)["results"] == [{"title": "Reliance", "url": SCREENER, "snippet": "PE 24"}]


@pytest.mark.parametrize(
    ("row", "title"),
    [
        ({"title": "Reliance", "link": GOTO, "domain": "www.screener.in"}, "www.screener.in"),
        ({"title": "R" * 500, "link": GOTO, "domain": "www.screener.in"}, "www.screener.in"),
        ({"link": GOTO, "domain": "www.screener.in"}, "www.screener.in"),
        ({"link": GOTO}, GOTO),
        ({"link": SCREENER}, SCREENER),
    ],
)
def test_a_result_names_where_it_comes_from(monkeypatch, row, title):
    _answer(monkeypatch, {"organic_results": [row]})

    (result,) = websearch._searchapi_search("reliance", 5, KEY).results

    assert title in result["title"] and len(result["title"]) <= websearch.MAX_TITLE_CHARS
    assert result["url"] == row["link"]


def test_a_site_is_added_only_to_the_title_of_a_redirect(monkeypatch):
    rows = [
        {**ROW, "domain": "www.screener.in"},
        {**ROW, "link": GOTO, "domain": "www.screener.in"},
        {**ROW, "link": GOTO},
    ]
    _answer(monkeypatch, {"organic_results": rows})

    titles = [row["title"] for row in websearch._searchapi_search("reliance", 5, KEY).results]

    assert titles == ["Reliance", "Reliance (www.screener.in)", "Reliance"]


# ---------------------------------------------------------------------------
# An empty search is not a failed one
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {"error": NO_RESULTS},
        {"search_metadata": {"status": "Success"}},
        {"organic_results": []},
    ],
)
def test_an_empty_search_is_an_answer(monkeypatch, body):
    asked = _no_duckduckgo(monkeypatch)
    _answer(monkeypatch, body)

    answer = _body(_toolkit(monkeypatch).web_search("reliance results"))

    assert answer["ok"] and answer["provider"] == "searchapi" and answer["results"] == []
    assert answer["notices"] == [] and asked == []


@pytest.mark.parametrize(
    "body",
    [
        {"error": f"Something broke near {KEY}"},
        {"error": "Something broke", "organic_results": [ROW]},
        {"error": {"message": NO_RESULTS}},
        {"search_metadata": {"status": "Processing"}},
        {"organic_results": "text", "search_metadata": {"status": "Success"}},
        {},
        [],
        None,
        "text",
    ],
)
def test_a_failure_inside_a_200_is_reported_and_the_next_provider_answers(monkeypatch, body):
    asked = _no_duckduckgo(monkeypatch)
    sent = _answer(monkeypatch, body)

    text = _toolkit(monkeypatch).web_search("reliance results")

    assert _body(text)["provider"] == "duckduckgo" and len(asked) == 1
    assert _body(text)["notices"] == [
        "SearchApi could not complete the search. DuckDuckGo answered instead."
    ]
    assert KEY not in text and "used" not in sent


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (401, "rejected the stored key"),
        (429, "rate limited"),
        (503, "outage"),
    ],
)
def test_an_http_failure_says_what_to_do_and_never_shows_the_key(monkeypatch, status, expected):
    _answer(monkeypatch, {"error": f"Invalid API key {KEY}"}, status)

    outcome = websearch._searchapi_search("reliance", 5, KEY)

    assert outcome.ok is False and expected in outcome.error and "SearchApi" in outcome.error
    assert KEY not in outcome.error


def test_a_body_that_is_not_json_is_a_failure(monkeypatch):
    _answer(monkeypatch, ValueError("not json"))

    outcome = websearch._searchapi_search("reliance", 5, KEY)

    assert outcome.ok is False and "not JSON" in outcome.error


def test_a_transport_failure_shows_the_key_neither_in_the_message_nor_in_the_log(monkeypatch):
    logged: list[str] = []

    def refused(url, **kwargs):
        raise ConnectionError(f"refused with {kwargs['headers']}")

    monkeypatch.setattr(websearch, "_get", refused)
    monkeypatch.setattr(
        websearch.logger, "handle", lambda record: logged.append(record.getMessage())
    )

    outcome = websearch._searchapi_search("reliance", 5, KEY)

    assert outcome.ok is False and "could not be reached" in outcome.error
    assert logged == ["SearchApi request failed: ConnectionError"]
    assert KEY not in outcome.error


@pytest.mark.parametrize("odd", [1, True, {"a": 1}, [None, 3], None])
def test_an_oddly_shaped_row_is_never_an_exception(monkeypatch, odd):
    row = {"title": odd, "link": SCREENER, "snippet": odd, "date": odd, "domain": odd}
    _answer(monkeypatch, {"organic_results": [row, {**row, "link": odd}, odd]})

    assert len(websearch._searchapi_search("reliance", 5, KEY).results) == 1


# ---------------------------------------------------------------------------
# Transport and routing
# ---------------------------------------------------------------------------


def test_the_request_runs_on_the_hub_with_a_longer_wait(monkeypatch):
    waits: list[float] = []
    asked: list[dict] = []

    def run_on_hub(fn, *args, timeout, **kwargs):
        waits.append(timeout)
        return fn(*args, **kwargs)

    class Client:
        def get(self, url, **kwargs):
            asked.append({"url": url, "timeout": kwargs["timeout"]})
            return _Response({"organic_results": [ROW]})

    monkeypatch.setattr(base.real_threading, "run_on_hub", run_on_hub)
    monkeypatch.setattr(websearch, "get_httpx_client", lambda: Client())
    monkeypatch.setattr(websearch, "_mark_key_used", lambda name: None)

    assert websearch._searchapi_search("reliance", 5, KEY).ok
    assert asked == [{"url": websearch.SEARCHAPI_URL, "timeout": websearch.SEARCH_TIMEOUT_SECONDS}]
    assert waits == [websearch.SEARCH_TIMEOUT_SECONDS + websearch.HUB_WAIT_MARGIN_SECONDS]


def test_a_busy_hub_names_this_platform_and_nothing_falls_back(monkeypatch):
    def full(*_args, **_kwargs):
        raise base.real_threading.HubQueueFull("full")

    asked = _no_duckduckgo(monkeypatch)
    monkeypatch.setattr(websearch, "_get", full)

    body = json.loads(_toolkit(monkeypatch).web_search("reliance results"))

    assert body["error"] == "platform_busy" and asked == []


@pytest.mark.parametrize(
    ("provider", "keys", "order"),
    [
        ("duckduckgo", (), []),
        ("tavily", ("tavily", "exa", "firecrawl", "tinyfish"), None),
        (
            "tavily",
            ("tavily", "exa", "firecrawl", "tinyfish", "searchapi"),
            ["tavily", "exa", "firecrawl", "tinyfish", "searchapi"],
        ),
        ("searchapi", ("tavily", "searchapi"), ["searchapi", "tavily"]),
    ],
)
def test_searchapi_is_asked_only_with_a_key_and_last_unless_chosen(
    monkeypatch, provider, keys, order
):
    asked: list[str] = []

    def failing(name):
        def run(query, count, key):
            asked.append(name)
            return websearch.ProviderOutcome(ok=False, provider=name, error=f"{name} is down.")

        return run

    _no_duckduckgo(monkeypatch)
    monkeypatch.setattr(
        websearch, "_LINK_SEARCH", {name: failing(name) for name in websearch._LINK_SEARCH}
    )

    body = _body(_toolkit(monkeypatch, keys, provider).web_search("reliance results"))

    assert asked == (list(keys) if order is None else order)
    assert body["provider"] == "duckduckgo"


# ---------------------------------------------------------------------------
# A Google redirect is not the page
# ---------------------------------------------------------------------------


def test_a_redirect_from_a_search_is_not_sent_to_a_page_reader(monkeypatch):
    read: list[str] = []

    def fetch(url, key):
        read.append(url)
        return websearch.ProviderOutcome(ok=True, provider="direct", text="PE 24")

    monkeypatch.setattr(websearch, "_PAGE_FETCH", {"direct": fetch})
    _answer(
        monkeypatch,
        {"organic_results": [{**ROW, "link": GOTO, "domain": "www.screener.in"}, ROW]},
    )
    kit = _toolkit(monkeypatch)
    kit.web_search("reliance results")
    used = kit.budget.used_this_turn

    refused = json.loads(kit.web_fetch(GOTO))

    assert refused["error"] == "url_not_allowed" and "Google redirect" in refused["message"]
    assert read == [] and kit.budget.used_this_turn == used, "a refusal costs no call"
    assert _body(kit.web_fetch(SCREENER))["ok"] and read == [SCREENER]


@pytest.mark.parametrize(
    "requested",
    [GOTO, GOTO.replace("/goto", "/GOTO"), GOTO.replace("google.com", "google.com.")],
)
def test_a_redirect_is_refused_whoever_gave_it(requested):
    pasted = websearch.check_fetch_url(requested, f"read {GOTO} or {requested}", {})
    found = websearch.check_fetch_url(requested, "reliance", {websearch.url_key(GOTO): GOTO})

    assert not pasted.allowed and "Google redirect" in pasted.reason
    assert not found.allowed and "Google redirect" in found.reason


@pytest.mark.parametrize(
    "url",
    [
        "https://www.google.com/finance/quote/RELIANCE:NSE",
        "https://example.com/goto?url=x",
        "https://notgoogle.com/goto?url=x",
    ],
)
def test_other_addresses_a_search_returned_still_open(url):
    check = websearch.check_fetch_url(url, "reliance", {websearch.url_key(url): url})

    assert check.allowed and check.source == "search"


def test_a_preferred_source_search_keeps_only_pages_that_can_be_opened(monkeypatch):
    redirect = {**ROW, "link": GOTO, "domain": "www.screener.in"}
    _answer(monkeypatch, {"organic_results": [redirect, ROW]})

    body = _body(_toolkit(monkeypatch).web_search("reliance results", topic="fundamentals"))

    assert [row["url"] for row in body["results"]] == [SCREENER]
    assert body["preferred_sources_searched"] == ["screener.in"]
