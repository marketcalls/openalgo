"""The prompt section that teaches the model where to look for company figures.

One ordered list of sources, :data:`FUNDAMENTALS_SOURCES`, is rendered for every
model kind: an API model reads it beside OpenAlgo's web tools, an engine with its
own web search and page reading reads the same list. It is added to a run only
when web tools are offered to it: a surface is never taught a tool it does not have.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from services.agent.prompts import PromptSection

__all__ = [
    "FUNDAMENTALS_SOURCES",
    "WEB_SECTION_KEY",
    "WebSource",
    "next_sources",
    "web_prompt_section",
]

WEB_SECTION_KEY = "web_sources"

# Straight after USING TOOLS (20), for the reason the MCP section gives: the same
# rule written at the end of a long prompt was not followed.
_ORDER = 23

_TITLE = "WHERE TO LOOK FOR COMPANY FIGURES"


@dataclass(frozen=True)
class WebSource:
    """One place a listed company's figures are read.

    Attributes:
        site: The site's domain, as the operator's preferred sources name it.
        page: The page to open, written for the model.
        good_for: What the page is read for. Neighbours with the same text share
            one line of the prompt.
    """

    site: str
    page: str
    good_for: str


_SCREENER = "screener.in"
_AGGREGATOR = "if those fail"

#: Where a listed company's fundamentals are read, best first. A dead site is one
#: line here.
FUNDAMENTALS_SOURCES: tuple[WebSource, ...] = (
    WebSource(
        _SCREENER,
        "https://www.screener.in/company/<NSE symbol>/consolidated/ (or /company/<NSE symbol>/)",
        "same-day figures",
    ),
    # nseindia.com refuses most page fetches that do not come from a browser, so the
    # BSE pages, which do answer them, come first.
    WebSource(
        "bseindia.com",
        "BSE's quote page or filings (PDFs)",
        "market cap, P/E, results, shareholding",
    ),
    WebSource(
        "nseindia.com",
        "NSE's quote page or filings",
        "the same",
    ),
    WebSource(
        "",
        "The company's investor pages or annual report",
        "reported results",
    ),
    WebSource("trendlyne.com", "trendlyne.com", _AGGREGATOR),
    WebSource("tickertape.in", "tickertape.in", _AGGREGATOR),
    WebSource("moneycontrol.com", "moneycontrol.com", _AGGREGATOR),
    WebSource("valueresearchonline.com", "valueresearchonline.com", _AGGREGATOR),
)

_RULES = (
    "Move on when a page cannot be read, lacks the symbol or the figure, shows no date, "
    "or a price-based figure is not today's; say in one line which source you used and "
    "why. Sources differing (over 2% on market cap, any reported result): say so, use "
    "the exchange's. News, blogs, LinkedIn and Wikipedia never give a figure."
)

#: How an API model, which has OpenAlgo's web_search and web_fetch, works the list.
_OPENALGO_TOOL_LINES = (
    "- Open a page with web_fetch. To find one, call web_search with topic "
    '"fundamentals"; if a source it found cannot be opened (blocked, not '
    'found, an error), call it again with topic "fundamentals": that source is dropped '
    "and the next one is searched.",
    "- For many companies at once, such as an index's constituents, find one page "
    "that lists them and read it in slices, not one page per company.",
)


def _sources(preferred: Sequence[str]) -> list[WebSource]:
    """The list for one run: screener.in only while the operator prefers it, and their
    other preferred sites first among the aggregators."""
    rows = [s for s in FUNDAMENTALS_SOURCES if s.site != _SCREENER or _SCREENER in preferred]
    listed = {s.site for s in rows}
    added = [WebSource(site, site, _AGGREGATOR) for site in preferred if site not in listed]
    at = next((i for i, s in enumerate(rows) if s.good_for == _AGGREGATOR), len(rows))
    return [*rows[:at], *added, *rows[at:]]


def next_sources(failed: Collection[str], preferred: Sequence[str], count: int = 2) -> list[str]:
    """The sites to read next, in the order every model is taught.

    Args:
        failed: The sites that could not give the figure this turn.
        preferred: The operator's preferred fundamentals sources, best first.
        count: How many to name.

    Returns:
        Up to ``count`` sites not yet failed, best first.
    """
    sites = [s.site for s in _sources([p for p in preferred if p])]
    return [site for site in sites if site and site not in failed][:count]


def _numbered(rows: Sequence[WebSource]) -> list[str]:
    """One numbered line per run of neighbours that are read for the same thing."""
    groups: list[list[WebSource]] = []
    for row in rows:
        if groups and groups[-1][0].good_for == row.good_for:
            groups[-1].append(row)
        else:
            groups.append([row])
    return [
        f"{n}. {', '.join(r.page for r in group)}: {group[0].good_for}"
        for n, group in enumerate(groups, start=1)
    ]


def web_prompt_section(
    preferred_sources: Sequence[str], *, own_web_tools: bool = False
) -> PromptSection | None:
    """The web sources section for one run.

    Args:
        preferred_sources: The operator's preferred fundamentals sources, best
            first.
        own_web_tools: The run is an engine's, with its own web search and page
            reading in place of OpenAlgo's web_search and web_fetch.

    Returns:
        The section, or None when no source is preferred, in which case the model
        searches the open web as it always did.
    """
    preferred = [s for s in preferred_sources if s]
    if not preferred:
        return None
    lines = [
        "A listed company's fundamentals (market cap, P/E, results, ratios, shareholding, "
        "peers): open these pages in order, searching only for one you cannot name:",
        *_numbered(_sources(preferred)),
        _RULES,
        *(() if own_web_tools else _OPENALGO_TOOL_LINES),
    ]
    return PromptSection(key=WEB_SECTION_KEY, title=_TITLE, body="\n".join(lines), order=_ORDER)
