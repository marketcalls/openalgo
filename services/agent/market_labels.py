"""Whether a label names a figure OpenAlgo reads: a price, a candle, volume, open interest or P&L.

``render_ui`` refuses a dashboard whose written numbers sit under such a
label. A list of words is never complete, so this rule only turns away the
labels it is sure of; the label every written number carries in the browser
("Numbers typed by the assistant") is what holds for all of them.

An ordinary label that shares a word with a market one is let through, because
its figures come from the web: price-to-book, an issue price, consumer price
inflation, a volume in tonnes, a company's P&L statement.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

__all__ = ["names_market_figure", "names_market_figures", "names_ordinary_figure"]

#: Spellings of one term, each written as the single word the lists below hold.
_SPELLINGS: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), word)
    for pattern, word in (
        (r"\bp\s*(?:&|/|and)\s*l\b|\bpnl\b|\bprofits?\s*(?:&|/|-|and)\s*loss(?:es)?\b", " pnl "),
        (r"लाभ\s*(?:और|एवं|व|-|/|&)?\s*(?:हानि|नुकसान)", " pnl "),
        (r"\bmark(?:ed)?[\s-]+to[\s-]+market\b", " mtm "),
        (r"\b(?:open\s+interest)\b|ओपन\s+इंटरेस्ट", " oi "),
        (r"\bimplied\s+vol(?:atility)?\b", " iv "),
        (r"\bopen[\s,/-]*high[\s,/-]*low[\s,/-]*close\b", " ohlc "),
        (r"\b(?:put[\s/-]*call\s+ratio)\b", " pcr "),
        (r"\bmax\s+pain\b", " maxpain "),
        (r"\b52[\s-]*(?:weeks?|wks?|w)[\s-]+range\b", " yearrange high "),
        (r"\b52[\s-]*(?:weeks?|wks?|w)\b", " yearrange "),
        (r"\b(?:all|life)[\s-]*time\b", " alltime "),
        (r"%", " percent "),
    )
)

#: Terms with the word "price" or "P&L" in them that no read here brings.
_ORDINARY = re.compile(
    r"\bprices?[\s-]*(?:to|/)[\s-]*[a-z]+(?:[\s-]+value)?\b"
    r"|\b(?:consumer|producer|wholesale|retail|house|home|housing|property|food|fuel|petrol|diesel"
    r"|lpg|electricity|power|cement|ticket|unit|product|selling|issue|ipo|offer|buy[\s-]?back|tender"
    r"|floor|reserve|support|procurement|target|strike|exercise|subscription|constant)"
    r"[\s-]+prices?\b"
    r"|\bprices?[\s-]+(?:index|indices|inflation|band|elasticity|targets?|hikes?|cuts?)\b"
    r"|\b(?:at|in)\s+current\s+prices\b"
    r"|\bpnl[\s-]+(?:statements?|accounts?|a/c)\b|\b(?:consolidated|standalone)\s+pnl\b"
    r"|(?:निर्गम|उपभोक्ता|थोक|समर्थन)\s+(?:मूल्य|कीमत)",
    re.IGNORECASE,
)

#: Words that name a market figure wherever they stand in a label.
_ALWAYS = frozenset(
    {
        *("ltp", "cmp", "price", "prices", "vwap", "ohlc", "candle", "candles", "oi", "pnl", "mtm"),
        *("greeks", "pcr", "maxpain", "gainer", "gainers", "loser", "losers"),
        *("एलटीपी", "भाव", "कीमत", "वॉल्यूम"),
    }
)
#: Words that name one only when nothing else in the label says otherwise.
_PLAIN = frozenset(
    {
        *("open", "high", "low", "close", "closing", "spot", "volume", "volumes", "iv", "delta"),
        *("gamma", "theta", "vega", "rho", "bid", "ask", "premium", "मूल्य", "उच्च", "निम्न", "बंद"),
    }
)
_CHANGE = frozenset({"change", "chg", "बदलाव", "परिवर्तन"})
#: Words that qualify a market figure without making it something else.
_INSTRUMENTS = frozenset(
    {
        *(
            "nifty",
            "india",
            "banknifty",
            "finnifty",
            "midcpnifty",
            "sensex",
            "bankex",
            "vix",
            "index",
        ),
        *("stock", "share", "equity", "future", "futures", "fut", "option", "options", "call"),
        *("calls", "put", "puts", "ce", "pe", "atm", "itm", "otm", "straddle", "strangle", "शेयर"),
    }
)
_WHEN = frozenset(
    {
        *("day", "days", "daily", "today", "todays", "yesterday", "yesterdays", "prev", "previous"),
        *(
            "last",
            "latest",
            "current",
            "live",
            "session",
            "intraday",
            "week",
            "weekly",
            "yearrange",
        ),
        *("alltime", "1d", "now", "आज", "दिन", "अंतिम", "पिछला"),
    }
)
_QUALIFIERS = (
    _INSTRUMENTS
    | _WHEN
    | frozenset(
        {
            *(
                "net",
                "total",
                "max",
                "min",
                "average",
                "avg",
                "traded",
                "position",
                "percent",
                "pct",
            ),
            *("the", "of", "at", "in", "and", "vs", "s", "का", "की", "के", "और"),
            *("rs", "inr", "rupees", "lots", "lot", "contracts", "shares", "qty", "lakh", "cr"),
        }
    )
)
_FILLERS = frozenset({"the", "of", "at", "in", "and", "vs", "s", "का", "की", "के", "और"})
#: Capitals that are not a trading symbol.
_NOT_SYMBOLS = frozenset(
    {
        *("GDP", "CPI", "WPI", "IIP", "EPS", "IPO", "UPI", "SIP", "AUM", "NAV", "GST", "EV", "SUV"),
        *(
            "ARPU",
            "EBITDA",
            "EBIT",
            "PAT",
            "ROE",
            "ROCE",
            "NPA",
            "NIM",
            "CASA",
            "ETF",
            "FII",
            "DII",
        ),
        *("FPI", "FDI", "US", "UK", "EU", "FY", "YOY", "QOQ", "CAGR", "MSP", "R&D", "AI", "IT"),
    }
)
_SYMBOL = re.compile(r"[A-Z][A-Z0-9&-]{1,19}")
_TOKEN = re.compile(r"[^\s()\[\]{},;:|/+·.'’\"?!-]+")
_SEGMENT = re.compile(r"[,;:|·]")
_OPEN_CLOSE, _HIGH_LOW = frozenset({"open", "close"}), frozenset({"high", "low"})


#: Figures of a company or an economy, which come from the web.
_WEB_FIGURE = re.compile(
    r"\b(?:p/?e|p/?b|p/?s|eps|roe|roce|ebitda|revenue|sales|income|profit|margins?|dividend"
    r"|debt|shareholding|holding|promoters?|market\s+cap(?:italisation)?|book\s+value)\b",
    re.IGNORECASE,
)


def names_ordinary_figure(label: str) -> bool:
    """Whether ``label`` names a company or economic figure of its own, such as
    price-to-book, so a market word in the title above it is not about it."""
    if names_market_figure(label):
        return False
    return _ORDINARY.search(label) is not None or _WEB_FIGURE.search(label) is not None


def _is_qualifier(token: str) -> bool:
    if token.casefold() in _QUALIFIERS or token.isdecimal():
        return True
    return _SYMBOL.fullmatch(token) is not None and token not in _NOT_SYMBOLS


def _names_one(segment: str) -> bool:
    """Whether every word of a label's part names a market figure or qualifies one."""
    tokens = _TOKEN.findall(segment)
    words = [token.casefold() for token in tokens]
    plain = [word for word in words if word in _PLAIN]
    changes = [word for word in words if word in _CHANGE]
    rest = [
        token
        for token, word in zip(tokens, words, strict=True)
        if word not in _PLAIN and word not in _CHANGE
    ]
    if not all(_is_qualifier(token) for token in rest):
        return False
    said = [word for word in (token.casefold() for token in rest) if word not in _FILLERS]
    if plain == ["premium"] or plain == ["मूल्य"]:
        return any(word in _INSTRUMENTS for word in said)
    return bool(plain) or (bool(changes) and bool(said))


def names_market_figure(label: str) -> bool:
    """Whether ``label`` names a figure a read brings, so its numbers are never written.

    Args:
        label: A column, series, axis or card's label, title or description.

    Returns:
        True for a price, a candle or a figure worked out from them, volume,
        open interest, a Greek or P&L.
    """
    text = label
    for pattern, word in _SPELLINGS:
        text = pattern.sub(word, text)
    text = _ORDINARY.sub(" \u25a1 ", text)
    if any(token.casefold() in _ALWAYS for token in _TOKEN.findall(text)):
        return True
    parts = [part for part in _SEGMENT.split(text) if part.strip()]
    if len(parts) > 1 and any(not _names_one(part) for part in parts):
        parts = [part for part in parts if len(_TOKEN.findall(part)) > 1]
    return any(_names_one(part) for part in parts)


def names_market_figures(labels: Iterable[str]) -> list[bool]:
    """Which labels of a list name a market figure.

    ``Open``, ``High``, ``Low`` and ``Close`` are also words for tickets and
    risk levels, so a bare one counts only when the list holds a candle's
    pair: an open or close beside a high or low.
    """
    listed = list(labels)
    bare = {label.strip().casefold() for label in listed}
    candle = bool(bare & _OPEN_CLOSE) and bool(bare & _HIGH_LOW)
    ambiguous = _OPEN_CLOSE | _HIGH_LOW
    return [
        names_market_figure(label) and (candle or label.strip().casefold() not in ambiguous)
        for label in listed
    ]
