"""The web the scripted run reads: what a search finds and what each page says.

The scripted run has no network, so its web search and page reads are answered here.
The pages are dated today in IST, so a figure dated on the page is the same session's
on whatever day the run happens. The BSE and NSE quote pages answer as they do to a
plain read: they need a browser.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

__all__ = ["Page", "SHAREHOLDING_PAGE", "page", "search"]

#: The page the scripted web search finds for a RELIANCE shareholding question.
SHAREHOLDING_PAGE = "https://www.bseindia.com/corporates/shpSecurities.aspx?scripcd=500325"

_NO_BROWSER = (
    "The page has no readable text without a browser. An Exa, Firecrawl or TinyFish key under "
    "Web search in the agent settings reads such pages."
)
_NOT_FOUND = "The page answered with HTTP 404, so there was nothing to read."
_UNREACHABLE = "The page could not be read."


@dataclass(frozen=True)
class Page:
    """One page's answer: its text, or the error a read of it ends in."""

    title: str = ""
    text: str = ""
    error: str = ""


def _today(*, year: bool = False) -> str:
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    return f"{now.day} {now:%b}, {now.year}" if year else f"{now.day} {now:%b}"


def _screener(name: str, symbol: str, cap: str, pe: str, *, dated: bool = True) -> Page:
    close = f"{_today()} - close price\n\n" if dated else ""
    return Page(
        title=f"{name} share price | {symbol}",
        text=(f"# {name}\n\n{close}NSE: {symbol}\n\nMarket Cap ₹ {cap} Cr.\nStock P/E {pe}\n"),
    )


def _screener_url(symbol: str) -> str:
    return f"https://www.screener.in/company/{symbol}/consolidated/"


def _moneycontrol_url(slug: str) -> str:
    return f"https://www.moneycontrol.com/india/stockpricequote/{slug}"


def _moneycontrol(name: str, cap: str, pe: str) -> Page:
    return Page(
        title=f"{name} Stock Price",
        text=f"# {name}\n\nAs on {_today(year=True)} | 15:59\n\nMarket Cap (Rs. Cr.) {cap}\nP/E {pe}\n",
    )


def _bse_quote(symbol: str, code: str) -> str:
    return f"https://www.bseindia.com/stock-share-price/{symbol.lower()}/{symbol.lower()}/{code}/"


_LTIM_FILING = "https://www.bseindia.com/xml-data/corpfiling/AttachLive/ltim-results-q2.pdf"

_PAGES: Mapping[str, Page] = {
    _screener_url("TCS"): _screener("Tata Consultancy Services Ltd", "TCS", "9,02,713", "18.4"),
    _screener_url("INFY"): _screener("Infosys Ltd", "INFY", "4,44,495", "17.9"),
    _screener_url("WIPRO"): _screener("Wipro Ltd", "WIPRO", "1,85,946", "16.2"),
    _screener_url("NEWSME"): Page(error=_NOT_FOUND),
    _screener_url("HCLTECH"): Page(error=_UNREACHABLE),
    _screener_url("TECHM"): _screener(
        "Tech Mahindra Ltd", "TECHM", "1,51,220", "34.6", dated=False
    ),
    _screener_url("LTIM"): Page(
        title="LTIMindtree Ltd share price | LTIM",
        text=(
            f"# LTIMindtree Ltd\n\n{_today()} - close price\n\nNSE: LTIM\n\n"
            "Quarterly Results (Rs. Cr.)\n| | Sep 2026 |\n| Net Profit | 1,301 |\n"
        ),
    ),
    _bse_quote("NEWSME", "544999"): Page(error=_NO_BROWSER),
    _bse_quote("HCLTECH", "532281"): Page(error=_NO_BROWSER),
    _bse_quote("TECHM", "532755"): Page(error=_NO_BROWSER),
    _moneycontrol_url("newsme/NSME"): _moneycontrol("New SME Ltd", "412", "22.1"),
    _moneycontrol_url("hcltechnologies/HCL02"): _moneycontrol(
        "HCL Technologies Ltd", "4,38,617", "24.8"
    ),
    _moneycontrol_url("techmahindra/TM4"): _moneycontrol("Tech Mahindra Ltd", "1,51,220", "34.6"),
    _LTIM_FILING: Page(
        title="LTIMindtree Ltd: financial results for the quarter ended 30 September 2026",
        text=(
            "LTIMindtree Limited\nConsolidated financial results for the quarter ended "
            "30 September 2026\nNet profit for the period (Rs. crore): 1,254\n"
        ),
    ),
}


def _result(title: str, url: str, snippet: str) -> dict[str, str]:
    return {"title": title, "url": url, "snippet": snippet}


#: What a search finds, by a word of its query; a query with none of them finds the
#: RELIANCE shareholding page.
_SEARCHES: tuple[tuple[str, tuple[dict[str, str], ...]], ...] = (
    (
        "infosys",
        (_result("Infosys Ltd share price", _screener_url("INFY"), "Market Cap, P/E, results."),),
    ),
    (
        "newsme",
        (
            _result("New SME Ltd stock quote", _bse_quote("NEWSME", "544999"), "BSE: 544999"),
            _result("New SME Ltd Stock Price", _moneycontrol_url("newsme/NSME"), "Market Cap"),
        ),
    ),
    (
        "hcltech",
        (
            _result("HCL Technologies stock quote", _bse_quote("HCLTECH", "532281"), "BSE"),
            _result(
                "HCL Technologies Stock Price",
                _moneycontrol_url("hcltechnologies/HCL02"),
                "Market Cap",
            ),
        ),
    ),
    (
        "techm",
        (
            _result("Tech Mahindra stock quote", _bse_quote("TECHM", "532755"), "BSE"),
            _result(
                "Tech Mahindra Stock Price", _moneycontrol_url("techmahindra/TM4"), "Market Cap"
            ),
        ),
    ),
    (
        "ltim",
        (
            _result(
                "LTIMindtree results, quarter ended 30 September 2026", _LTIM_FILING, "BSE filing"
            ),
        ),
    ),
)

_SHAREHOLDING = (
    _result(
        "Reliance Industries Ltd shareholding pattern",
        SHAREHOLDING_PAGE,
        "Promoters 50.1%, FIIs 19.2%, DIIs 19.5%, Public 11.2%.",
    ),
)


def search(query: str) -> tuple[dict[str, str], ...]:
    """The results a search for ``query`` finds."""
    lowered = query.lower()
    return next((found for word, found in _SEARCHES if word in lowered), _SHAREHOLDING)


def page(url: str) -> Page:
    """What a read of ``url`` returns; an unknown page is not found."""
    return _PAGES.get(url, Page(error=_NOT_FOUND))
