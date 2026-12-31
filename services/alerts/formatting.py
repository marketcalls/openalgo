"""What an order alert says, before any channel decides how it looks.

``build_message`` turns an order event's request and response into a title, a
mode banner and a list of plain ``Label: value`` lines. Each channel then
renders that one structure in its own markup: WhatsApp and Slack bold with
``*``, Discord with ``**``, and the webhook channels escape the values first.
Writing the field selection once is the point: a new order type, or a new
field on an existing one, reaches every channel that uses this module.

This is the formatter WhatsApp alerts used, moved here unchanged except for
GTT orders, which it used to describe as a bare "Order Update" with no
fields. WhatsApp's other messages are pinned byte for byte by
``test/test_alerts_formatting.py``.
Telegram keeps its own formatter for now: it marks symbols as code and draws a
different separator, and converging the two would change messages Telegram
users already receive.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from utils.httpx_client import UNANSWERED_ORDER_MESSAGE
from utils.logging import get_logger

logger = get_logger(__name__)

#: The title for each order type. An order type missing here gets
#: ``DEFAULT_TITLE``.
TITLES: dict[str, str] = {
    "placeorder": "Order Placed",
    "placesmartorder": "Smart Order Placed",
    "basketorder": "Basket Order Executed",
    "splitorder": "Split Order Executed",
    "optionsorder": "Options Order Executed",
    "optionsmultiorder": "Options Multi-Order Executed",
    "modifyorder": "Order Modified",
    "cancelorder": "Order Cancelled",
    "cancelallorder": "All Orders Cancelled",
    "closeposition": "Position Closed",
    "placegttorder": "GTT Order Placed",
    "modifygttorder": "GTT Order Modified",
    "cancelgttorder": "GTT Order Cancelled",
    "gtttriggered": "GTT Triggered",
    "gttexpired": "GTT Expired",
}

#: The GTT operations, whose fields come from ``_gtt_lines``.
GTT_TYPES = frozenset(
    {"placegttorder", "modifygttorder", "cancelgttorder", "gtttriggered", "gttexpired"}
)
DEFAULT_TITLE = "Order Update"

#: The ``api_type`` of a needs-you ping, which is not an order.
BOT_REPORT = "botreport"
#: The ``api_type`` of a newer OpenAlgo release, which is not an order either.
RELEASE_NOTICE = "releasenotice"
#: The ``api_type`` of WhatsApp logging OpenAlgo's linked device out.
WHATSAPP_LOGGED_OUT = "whatsapploggedout"
#: The ``api_type`` of a stop that fired and did not close its position, or has now.
STOP_EXIT_NOTICE = "stopexit"
#: Alerts that are not about an order: no mode banner, and their words escaped.
#: OpenAlgo writes their ``request_data`` itself, so its ``skip`` can be trusted.
NOTICE_TYPES = frozenset({BOT_REPORT, RELEASE_NOTICE, WHATSAPP_LOGGED_OUT, STOP_EXIT_NOTICE})
RELEASE_TITLE = "OpenAlgo Update Available"
WHATSAPP_LOGGED_OUT_TITLE = "WhatsApp Logged Out"
STOP_NEEDS_YOU_TITLE = "Stop Needs You"
SPLIT_NEEDS_YOU_TITLE = "Split Order Needs You"
STOP_FINISHED_TITLE = "Stop Exit Finished"

#: A needs-you ping's title for each kind of item.
REPORT_TITLES: dict[str, str] = {
    "approval": "Bot Waits On Your Approval",
    "question": "Bot Asks You",
    "sign_in": "Bot Needs A Sign-In",
    "failed": "Routine Could Not Run",
    "engine": "Engine Safety Test",
}
DEFAULT_REPORT_TITLE = "Needs You"
REPORT_ORIGINS: dict[str, str] = {
    "check_back": "Check-back",
    "routine": "Routine",
    "watch": "Watch",
    "engine": "Engine safety test",
}
#: The origin of a report about an engine, which no bot sent and nobody asked for.
ENGINE_REPORT_ORIGIN = "engine"
ENGINE_REPORT_TITLE = "Engine Safety Test"

LIVE_BANNER = "LIVE MODE - Real Order"
ANALYZE_BANNER = "ANALYZE MODE - No Real Order"

#: Drawn under the banner. Plain hyphens so it reads the same on every
#: channel and in every font.
SEPARATOR = "---------------------"

#: How many legs or child orders a batch alert lists before summarising the
#: rest. A basket of forty orders is one message, not a scroll.
BASKET_LISTED = 3
OPTIONS_LISTED = 5


@dataclass(frozen=True)
class AlertMessage:
    """One alert, channel-neutral.

    Attributes:
        title: The headline, such as "Order Placed".
        lines: The body, one ``Label: value`` line each, ending with the time. A
            bot report's answer of several lines follows its label on a line of
            its own.
        banner: Live or analyze mode. None for the short message sent when the
            event could not be read.
        strategy: The strategy that sent the order, shown above the banner.
    """

    title: str
    lines: tuple[str, ...]
    banner: str | None = None
    strategy: str | None = None


def build_message(
    api_type: str,
    request: dict[str, Any],
    response: dict[str, Any],
    now: datetime | None = None,
) -> AlertMessage:
    """Describe one order event, a bot report or a newer release, as an alert.

    Never raises: an event that cannot be read becomes a short message naming
    the order type and status, so a malformed response costs the detail and
    never the alert.

    Args:
        api_type: The order operation, such as "placeorder".
        request: The order as it was sent.
        response: What the broker or the sandbox answered.
        now: When the alert is raised. Defaults to the server's local time.

    Returns:
        The alert, ready for a channel to render.
    """
    if api_type == BOT_REPORT:
        return report_message(request, now)
    if api_type == RELEASE_NOTICE:
        return release_message(request)
    if api_type == WHATSAPP_LOGGED_OUT:
        return logged_out_message(request, now)
    if api_type == STOP_EXIT_NOTICE:
        return stop_exit_message(request, now)
    title = TITLES.get(api_type, DEFAULT_TITLE)
    try:
        title = order_title(api_type, response)
        return AlertMessage(
            title=title,
            lines=tuple(_detail_lines(api_type, request, response))
            + (f"Time: {(now or datetime.now()).strftime('%H:%M:%S')}",),
            banner=ANALYZE_BANNER if response.get("mode", "live") == "analyze" else LIVE_BANNER,
            strategy=request.get("strategy") or None,
        )
    except Exception:
        logger.exception("Could not read an order event for its alert")
        return AlertMessage(
            title=title,
            lines=(f"Order Type: {api_type}", f"Status: {response.get('status', 'unknown')}"),
        )


def report_message(report: dict[str, Any], now: datetime | None = None) -> AlertMessage:
    """A needs-you ping as an alert. It has no mode banner: it is not an order."""
    kind = str(report.get("kind") or "")
    origin = str(report.get("origin") or "")
    time_line = f"Time: {(now or datetime.now()).strftime('%H:%M:%S')}"
    if origin == ENGINE_REPORT_ORIGIN:
        return _engine_report(report, time_line)
    lines = [
        f"Bot: {report.get('bot') or 'A bot'}",
        f"From: {REPORT_ORIGINS.get(origin, origin or 'A chat')}",
    ]
    if report.get("subject"):
        lines.append(f"About: {report['subject']}")
    if report.get("text"):
        label, text = "Reason" if kind == "failed" else "Details", str(report["text"])
        lines.append(f"{label}:\n{text}" if "\n" in text else f"{label}: {text}")
    lines.append("Open the Inbox in OpenAlgo.")
    lines.append(time_line)
    return AlertMessage(title=REPORT_TITLES.get(kind, DEFAULT_REPORT_TITLE), lines=tuple(lines))


def release_message(release: dict[str, Any]) -> AlertMessage:
    """A newer OpenAlgo release as an alert: what is new, and how to update this install."""
    lines = [
        f"Version: {release.get('version') or 'unknown'} "
        f"(this install runs {release.get('current_version') or 'an older version'})"
    ]
    highlights = [str(point) for point in release.get("highlights") or ()]
    if highlights:
        lines.append("What is new:\n" + "\n".join(f"- {point}" for point in highlights))
    steps = [str(step) for step in release.get("steps") or ()]
    if steps:
        lines.append(
            f"How to update ({release.get('install') or 'this install'}):\n" + "\n".join(steps)
        )
    if release.get("url"):
        lines.append(f"Release notes: {release['url']}")
    if release.get("guide"):
        lines.append(f"Upgrade guide: {release['guide']}")
    return AlertMessage(title=RELEASE_TITLE, lines=tuple(lines))


def logged_out_message(notice: dict[str, Any], now: datetime | None = None) -> AlertMessage:
    """WhatsApp logged OpenAlgo out, as an alert: what stopped, and where to pair again."""
    page = notice.get("link")
    return AlertMessage(
        title=WHATSAPP_LOGGED_OUT_TITLE,
        lines=(
            "WhatsApp logged out the linked device OpenAlgo sends from, so WhatsApp alerts "
            "and bot chats have stopped.",
            f"Pair it again: {page}" if page else "Pair it again on the WhatsApp page in OpenAlgo.",
            f"Time: {(now or datetime.now()).strftime('%H:%M:%S')}",
        ),
    )


def stop_exit_message(notice: dict[str, Any], now: datetime | None = None) -> AlertMessage:
    """A stop that did not close its position, or has now, as an alert."""
    lines = [
        f"Symbol: {notice.get('symbol', 'N/A')}",
        f"Exchange: {notice.get('exchange', 'N/A')}",
        f"Product: {notice.get('product', 'N/A')}",
    ]
    if notice.get("mode") == "analyze":
        lines.append(f"Mode: {ANALYZE_BANNER}")
    lines.append(str(notice.get("text") or ""))
    lines.append(f"Time: {(now or datetime.now()).strftime('%H:%M:%S')}")
    title = STOP_NEEDS_YOU_TITLE if notice.get("needs_trader") else STOP_FINISHED_TITLE
    return AlertMessage(title=title, lines=tuple(lines))


def _engine_report(report: dict[str, Any], time_line: str) -> AlertMessage:
    lines = [f"From: {report.get('bot') or REPORT_ORIGINS[ENGINE_REPORT_ORIGIN]}"]
    if report.get("subject"):
        lines.append(f"Engine: {report['subject']}")
    if report.get("text"):
        lines.append(f"Details: {report['text']}")
    lines.append(time_line)
    return AlertMessage(title=ENGINE_REPORT_TITLE, lines=tuple(lines))


def _detail_lines(api_type: str, request: dict[str, Any], response: dict[str, Any]) -> list[str]:
    """The lines between the banner and the time, for one order type."""
    succeeded = response.get("status") == "success"

    if api_type == "placeorder":
        lines = [
            f"Symbol: {request.get('symbol', 'N/A')}",
            f"Action: {request.get('action', 'N/A')}",
            f"Quantity: {request.get('quantity', 'N/A')}",
            f"Price Type: {request.get('pricetype', 'N/A')}",
            f"Exchange: {request.get('exchange', 'N/A')}",
            f"Product: {request.get('product', 'N/A')}",
        ]
        if succeeded:
            lines.append(f"Order ID: {response.get('orderid', 'N/A')}")
        else:
            lines.append(f"Error: {response.get('message', 'Failed')}")
        return lines

    if api_type == "placesmartorder":
        lines = [
            f"Symbol: {request.get('symbol', 'N/A')}",
            f"Action: {request.get('action', 'N/A')}",
            f"Quantity: {request.get('quantity', 'N/A')}",
            f"Position Size: {request.get('position_size', 'N/A')}",
            f"Exchange: {request.get('exchange', 'N/A')}",
        ]
        if succeeded:
            lines.append(f"Order ID: {response.get('orderid', 'N/A')}")
        return lines

    if api_type == "basketorder":
        if not succeeded:
            return []
        results = response.get("results", [])
        lines = _tally("Total Orders", results)
        for result in results[:BASKET_LISTED]:
            lines.append(
                f"[{_mark(result)}] {result.get('symbol', 'N/A')}: "
                f"{result.get('orderid', result.get('message', 'N/A'))}"
            )
        if len(results) > BASKET_LISTED:
            lines.append(f"... and {len(results) - BASKET_LISTED} more")
        return lines

    if api_type == "splitorder":
        results = response.get("results", [])
        return [
            f"Symbol: {request.get('symbol', 'N/A')}",
            f"Total Quantity: {response.get('total_quantity', 'N/A')}",
            f"Split Size: {response.get('split_size', 'N/A')}",
            *_tally("Total Orders", results),
            *split_outcome(results),
        ]

    if api_type == "modifyorder":
        return [
            f"Order ID: {request.get('orderid', 'N/A')}",
            f"Symbol: {request.get('symbol', 'N/A')}",
            f"New Quantity: {request.get('quantity', 'N/A')}",
            f"New Price: {request.get('price', 'N/A')}",
            _outcome(response, "Modification Successful"),
        ]

    if api_type == "cancelorder":
        return [
            f"Order ID: {request.get('orderid', 'N/A')}",
            _outcome(response, "Cancellation Successful"),
        ]

    if api_type == "cancelallorder":
        if not succeeded:
            return []
        cancelled = response.get("canceled_orders", [])
        failed = response.get("failed_cancellations", [])
        lines = [f"Cancelled: {len(cancelled)} orders", f"Failed: {len(failed)} orders"]
        if cancelled and len(cancelled) <= 5:
            lines.append(f"Order IDs: {', '.join(cancelled[:5])}")
        return lines

    if api_type == "closeposition":
        return _close_position_lines(request, response)

    if api_type in ("optionsorder", "optionsmultiorder"):
        return _options_lines(request, response)

    if api_type in GTT_TYPES:
        return _gtt_lines(api_type, request, response)

    return []


def order_title(api_type: str, response: dict[str, Any]) -> str:
    """The title for an order type, or what a split without a clear answer asks for."""
    if api_type == "splitorder" and _unclear_parts(response.get("results") or []):
        return SPLIT_NEEDS_YOU_TITLE
    return TITLES.get(api_type, DEFAULT_TITLE)


def _unclear_parts(results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        result
        for result in results
        if result.get("unclear") or result.get("message") == UNANSWERED_ORDER_MESSAGE
    ]


def split_outcome(results: list[dict[str, Any]]) -> list[str]:
    """What became of the parts of a split order, when not every one went out."""
    unclear = _unclear_parts(results)
    if unclear:
        return [
            f"No clear answer from the broker: {len(unclear)}",
            "They may have been placed. Check the order book.",
        ]
    failed = [result for result in results if result.get("status") != "success"]
    if not failed:
        return []
    if len(failed) == len(results):
        return ["All orders rejected"]
    reason = failed[0].get("message")
    return ["Partial fill", *([f"Reason: {reason}"] if reason else [])]


def _gtt_lines(api_type: str, request: dict[str, Any], response: dict[str, Any]) -> list[str]:
    """A GTT placed, modified or cancelled by the trader, or fired or lapsed on its own."""
    if api_type == "cancelgttorder":
        return [
            f"Trigger ID: {request.get('trigger_id', 'N/A')}",
            _outcome(response, "Cancellation Successful"),
        ]

    if api_type in ("gtttriggered", "gttexpired"):
        lines = [
            f"Symbol: {request.get('symbol', 'N/A')}",
            f"Exchange: {request.get('exchange', 'N/A')}",
            f"Trigger ID: {request.get('trigger_id', 'N/A')}",
        ]
        if api_type == "gtttriggered":
            prices = ", ".join(str(price) for price in request.get("trigger_prices") or [])
            lines.append(f"Trigger Prices: {prices or 'N/A'}")
            lines.append(f"Order ID: {response.get('orderid') or 'N/A'}")
        elif response.get("message"):
            lines.append(str(response["message"]))
        return lines

    # placegttorder and modifygttorder: the order the GTT will send.
    lines = []
    if api_type == "modifygttorder":
        lines.append(f"Trigger ID: {request.get('trigger_id', 'N/A')}")
    lines.extend(
        [
            f"Symbol: {request.get('symbol', 'N/A')}",
            f"Action: {request.get('action', 'N/A')}",
            f"Quantity: {request.get('quantity', 'N/A')}",
            f"Exchange: {request.get('exchange', 'N/A')}",
            f"Trigger Type: {request.get('trigger_type', 'N/A')}",
        ]
    )
    # A SINGLE GTT sets one of the two; an OCO sets both.
    if request.get("triggerprice_sl"):
        lines.append(f"Stop Loss Trigger: {request['triggerprice_sl']}")
    if request.get("triggerprice_tg"):
        lines.append(f"Target Trigger: {request['triggerprice_tg']}")
    if api_type == "modifygttorder":
        lines.append(_outcome(response, "Modification Successful"))
    elif response.get("status") == "success":
        lines.append(f"Trigger ID: {response.get('trigger_id', 'N/A')}")
    else:
        lines.append(f"Error: {response.get('message', 'Failed')}")
    return lines


def _close_position_lines(request: dict[str, Any], response: dict[str, Any]) -> list[str]:
    """One position closed, or a count of every position closed."""
    if response.get("status") != "success":
        return [f"Error: {response.get('message', 'Failed')}"]
    if request.get("symbol"):
        return [
            f"Symbol: {request.get('symbol', 'N/A')}",
            f"Exchange: {request.get('exchange', 'N/A')}",
            f"Product: {request.get('product', 'N/A')}",
            f"Order ID: {response.get('orderid', 'N/A')}",
        ]
    closed = response.get("closed_positions", 0)
    failed = response.get("failed_closures", 0)
    if closed or failed:
        return [f"Closed: {closed} positions", f"Failed: {failed} positions"]
    return ["All positions closed successfully"]


def _options_lines(request: dict[str, Any], response: dict[str, Any]) -> list[str]:
    """The underlying, each leg's outcome, and the underlying's price."""
    lines = [f"Underlying: {request.get('underlying', 'N/A')}"]
    if response.get("status") != "success":
        lines.append(f"Error: {response.get('message', 'Failed')}")
        return lines
    results = response.get("results", [])
    if results:
        lines.extend(_tally("Total Legs", results))
        for result in results[:OPTIONS_LISTED]:
            symbol = result.get("symbol", "N/A")
            action = result.get("action", "")
            order_id = result.get("orderid", result.get("message", "N/A"))
            lines.append(f"[{_mark(result)}] {symbol} {action} -> {order_id}")
    if response.get("underlying_ltp"):
        lines.append(f"Underlying LTP: {response.get('underlying_ltp')}")
    return lines


def _successes(results: list[dict[str, Any]]) -> int:
    return sum(1 for result in results if result.get("status") == "success")


def _tally(total_label: str, results: list[dict[str, Any]]) -> list[str]:
    """How many child orders there were, and how many went through."""
    success_count = _successes(results)
    return [
        f"{total_label}: {len(results)}",
        f"Successful: {success_count}",
        f"Failed: {len(results) - success_count}",
    ]


def _mark(result: dict[str, Any]) -> str:
    return "OK" if result.get("status") == "success" else "X"


def _outcome(response: dict[str, Any], success_text: str) -> str:
    if response.get("status") == "success":
        return success_text
    return f"Error: {response.get('message', 'Failed')}"
