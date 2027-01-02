#!/usr/bin/env python
"""
Send AssetFeed readings to a Flow webhook.

The script reads two daily series for one asset from the AssetFeed API
(https://assetfeed.com/market-data/api?utm_source=github&utm_medium=pr&utm_campaign=integrations&utm_content=openalgo): the number of mentions and the
AssetFeed Sentiment Index (0 = very bearish, 100 = very bullish). It posts the
latest point of each, with the average over the days read, to a Flow webhook,
then exits. It places no orders, and the
readings are not prices or trading signals. What happens next is up to your
workflow.

Settings (add them to OpenAlgo's .env and restart OpenAlgo, or export them when
you run the script by hand):

    ASSETFEED_API_KEY              your AssetFeed API key
    ASSETFEED_FLOW_WEBHOOK_URL     the webhook URL copied from Flow
    ASSETFEED_FLOW_WEBHOOK_SECRET  the webhook secret (payload authentication;
                                   leave unset if the URL carries ?secret=)
    ASSETFEED_CLASS                crypto (default), stock, etf, forex or commodity
    ASSETFEED_IDENTIFIER           bitcoin (default), a ticker such as AAPL, or a
                                   forex pair such as EUR-USD
    ASSETFEED_DAYS                 days to read: 3, 7 (default), 14, 30, 90, 180
                                   or 365; longer periods depend on the account

Fields your workflow receives:

    {{webhook.source}}         "assetfeed"
    {{webhook.asset_class}}    for example "crypto"
    {{webhook.identifier}}     for example "bitcoin"
    {{webhook.mentions}}       mentions on {{webhook.mentions_date}}
    {{webhook.index}}          Sentiment Index on {{webhook.index_date}}
    {{webhook.mentions_average}}, {{webhook.index_average}}
                               averages over {{webhook.days}} days; days without
                               a value are left out

The dates are UTC days and are the latest ones the API returned, so check them
before relying on a value. A day with too few posts has no value: it is sent as
null, never as 0. A Variable Condition on it takes neither branch, Flow records
that run as failed, and this script then exits with an error.

To try it, build a workflow Webhook Trigger -> Variable Condition
({{webhook.index}} > 60) -> Log or Telegram Alert, enable its webhook and
activate it. Then upload this file at /python and schedule it once a day. Pick
the CRYPTO exchange there if it should also run on weekends.
"""

import logging
import os
import sys

import httpx

API_URL = "https://api.assetfeed.com/api/v2/get_chart_data"
DAYS = 7
ALLOWED_DAYS = (3, 7, 14, 30, 90, 180, 365)
TIMEOUT = 30

logger = logging.getLogger("assetfeed")


class ExampleError(Exception):
    """A problem that stops the run. Its message is safe to log."""


def read_days(raw: str) -> int:
    """The ASSETFEED_DAYS setting. Empty means 7."""
    if not raw:
        return DAYS
    if raw.isdigit() and int(raw) in ALLOWED_DAYS:
        return int(raw)
    choices = ", ".join(map(str, ALLOWED_DAYS))
    raise ExampleError(f"ASSETFEED_DAYS must be one of {choices}")


def refusal(response: httpx.Response) -> str:
    """Say why the key was turned down, from the status and the error code."""
    try:
        error = response.json()["error"]
        code = error["code"] if isinstance(error, dict) else error
    except (ValueError, KeyError, TypeError):
        code = None
    status = response.status_code
    if status == 401 or code == "too_many_invalid_keys":
        reason = "AssetFeed did not accept the key (ASSETFEED_API_KEY)"
    elif code == "rate_limited":
        reason = "Too many AssetFeed requests at once. Wait a minute"
    elif status == 429:
        reason = "This AssetFeed key has no requests left for now"
    elif code == "tier_restricted":
        reason = "This key cannot load that many days. Set ASSETFEED_DAYS to 7"
    else:
        reason = "AssetFeed did not allow this account to load data"
    return f"{reason} (HTTP {status})"


def latest_point(
    client: httpx.Client, api_key: str, asset_class: str, identifier: str, kind: str, days: int
) -> tuple[str | None, float | None, float | None]:
    """Return (date, value, average) for one series.

    Date and value belong to the newest point, the average to all days with a
    value. All are None when the asset has no data of this kind.
    """
    try:
        response = client.get(
            API_URL,
            params={"class": asset_class, "identifier": identifier, "kind": kind, "days": days},
            headers={"Authorization": f"Bearer {api_key}"},
        )
    except httpx.HTTPError as error:
        raise ExampleError(f"Could not reach AssetFeed ({type(error).__name__})") from None

    if response.status_code == 422:
        logger.warning("AssetFeed has no %s data for %s %s", kind, asset_class, identifier)
        return None, None, None
    if response.status_code in (401, 403, 429):
        raise ExampleError(refusal(response))
    if response.status_code != 200:
        raise ExampleError(f"AssetFeed answered HTTP {response.status_code} for {kind}")

    try:
        series = response.json()["data"]["series"]
        if not series:
            return None, None, None
        newest = max(series, key=lambda point: point["date"])
        date, value = newest["date"], newest["value"]
        known = [point["value"] for point in series if point["value"] is not None]
        average = round(sum(known) / len(known), 1) if known else None
    except (ValueError, KeyError, TypeError):
        raise ExampleError(f"Unexpected AssetFeed answer for {kind}") from None
    return date, value, average


def read_payload(
    client: httpx.Client, api_key: str, asset_class: str, identifier: str, days: int
) -> dict:
    """Build the webhook body from the latest mentions and Sentiment Index."""
    payload: dict = {"source": "assetfeed", "asset_class": asset_class, "identifier": identifier}
    for kind in ("mentions", "index"):
        date, value, average = latest_point(client, api_key, asset_class, identifier, kind, days)
        payload[f"{kind}_date"] = date
        payload[kind] = value
        payload[f"{kind}_average"] = average
    payload["days"] = days
    return payload


def send_to_flow(client: httpx.Client, url: str, secret: str, payload: dict) -> None:
    """Post the payload to the Flow webhook."""
    body = {**payload, "secret": secret} if secret else payload
    try:
        response = client.post(url, json=body)
    except (httpx.HTTPError, httpx.InvalidURL) as error:
        # The URL holds the webhook token, so only the error type is logged.
        raise ExampleError(f"Could not reach the Flow webhook ({type(error).__name__})") from None
    if not response.is_success:
        raise ExampleError(
            f"Flow answered HTTP {response.status_code}. Check the workflow's execution log."
        )


def run(client: httpx.Client, env: dict) -> int:
    """Read the latest values and forward them. Return the exit code."""
    api_key = env.get("ASSETFEED_API_KEY", "").strip()
    url = env.get("ASSETFEED_FLOW_WEBHOOK_URL", "").strip()
    secret = env.get("ASSETFEED_FLOW_WEBHOOK_SECRET", "").strip()
    asset_class = env.get("ASSETFEED_CLASS", "").strip() or "crypto"
    identifier = env.get("ASSETFEED_IDENTIFIER", "").strip() or "bitcoin"

    if not api_key or not url:
        logger.error("Set ASSETFEED_API_KEY and ASSETFEED_FLOW_WEBHOOK_URL")
        return 1

    try:
        days = read_days(env.get("ASSETFEED_DAYS", "").strip())
        payload = read_payload(client, api_key, asset_class, identifier, days)
        if payload["mentions"] is None and payload["index"] is None:
            logger.warning("No values for %s %s, webhook not called", asset_class, identifier)
            return 0
        send_to_flow(client, url, secret, payload)
    except ExampleError as error:
        logger.error("%s", error)
        return 1

    logger.info(
        "Sent %s %s: mentions=%s (%s), index=%s (%s)",
        asset_class,
        identifier,
        payload["mentions"],
        payload["mentions_date"],
        payload["index"],
        payload["index_date"],
    )
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stdout, format="%(message)s")
    # httpx logs full request URLs at INFO, and the webhook URL is private.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    with httpx.Client(timeout=TIMEOUT) as client:
        return run(client, dict(os.environ))


if __name__ == "__main__":
    sys.exit(main())
