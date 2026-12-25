"""The AssetFeed to Flow webhook example in strategies/examples.

No network and no real key: both APIs are answered by ``httpx.MockTransport``.
"""

import importlib.util
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import httpx
import pytest

from services.flow_executor_service import NodeExecutor, WorkflowContext

SCRIPT = Path(__file__).parents[1] / "strategies" / "examples" / "assetfeed_flow_webhook.py"
WEBHOOK = "http://127.0.0.1:5000/flow/webhook/test-token"
ENV = {
    "ASSETFEED_API_KEY": "test-key",
    "ASSETFEED_FLOW_WEBHOOK_URL": WEBHOOK,
    "ASSETFEED_FLOW_WEBHOOK_SECRET": "test-secret",
}
# Seven UTC days ending the day before yesterday.
DAYS = [(datetime.now(UTC).date() - timedelta(days=n)).isoformat() for n in range(8, 1, -1)]
MENTIONS = [120, 135, 128, 60, 55, 131, 142]
INDEX = [48, 51, 55, 57, 56, 61, 64]

spec = importlib.util.spec_from_file_location("assetfeed_flow_webhook", SCRIPT)
assert spec and spec.loader
example = importlib.util.module_from_spec(spec)
spec.loader.exec_module(example)


def run(env=ENV, mentions=MENTIONS, index=INDEX, status=None, flow_status=200, body=None):
    """Run the example against mocked APIs. Return exit code and requests."""
    requests = []
    values = {"mentions": mentions, "index": index}

    def handler(request):
        requests.append(request)
        if request.url.host != "api.assetfeed.com":
            return httpx.Response(flow_status, json={"status": "success"})
        kind = request.url.params["kind"]
        code = (status or {}).get(kind, 200)
        if code != 200:
            return httpx.Response(code, json=body or {"success": False})
        series = [{"date": d, "value": v} for d, v in zip(DAYS, values[kind], strict=False)]
        return httpx.Response(200, json={"success": True, "data": {"series": series}})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        return example.run(client, env), requests


def sent(requests):
    """The body posted to the webhook."""
    return json.loads(requests[-1].content)


def test_sends_latest_points_to_the_webhook():
    code, requests = run()

    assert code == 0
    assert [r.url.params["kind"] for r in requests[:2]] == ["mentions", "index"]
    for request in requests[:2]:
        assert request.url.path == "/api/v2/get_chart_data"
        assert request.url.params["class"] == "crypto"
        assert request.url.params["identifier"] == "bitcoin"
        assert request.url.params["days"] == "7"
        assert request.headers["Authorization"] == "Bearer test-key"
    assert str(requests[2].url) == WEBHOOK
    assert "Authorization" not in requests[2].headers
    assert sent(requests) == {
        "source": "assetfeed",
        "asset_class": "crypto",
        "identifier": "bitcoin",
        "mentions": 142,
        "mentions_date": DAYS[-1],
        "mentions_average": 110.1,
        "index": 64,
        "index_date": DAYS[-1],
        "index_average": 56.0,
        "days": 7,
        "secret": "test-secret",
    }


def test_asset_comes_from_the_environment_and_secret_is_optional():
    env = {**ENV, "ASSETFEED_CLASS": "stock", "ASSETFEED_IDENTIFIER": "AAPL"}
    del env["ASSETFEED_FLOW_WEBHOOK_SECRET"]

    code, requests = run(env)

    assert code == 0
    assert requests[0].url.params["class"] == "stock"
    assert requests[0].url.params["identifier"] == "AAPL"
    assert "secret" not in sent(requests)


def test_a_day_without_a_value_is_sent_as_null_and_flow_takes_neither_branch():
    code, requests = run(index=[*INDEX[:-1], None])

    assert code == 0
    body = sent(requests)
    assert body["index"] is None
    assert body["index_date"] == DAYS[-1]

    context = WorkflowContext()
    context.set_variable("webhook", body)
    executor = NodeExecutor(client=Mock(), context=context, logs=[])
    node = {"leftValue": "{{webhook.index}}", "operator": "<", "rightValue": "30"}
    result = executor.execute_var_condition(node)
    assert result["status"] == "error"
    assert result["condition"] is False


def test_a_kind_without_data_is_null():
    code, requests = run(status={"index": 422})

    assert code == 0
    assert sent(requests)["index"] is None
    assert sent(requests)["mentions"] == 142


def test_webhook_is_not_called_when_there_is_nothing_to_send():
    code, requests = run(mentions=[], index=[])

    assert code == 0
    assert len(requests) == 2


def test_days_setting_changes_the_request_and_the_average():
    code, requests = run(
        {**ENV, "ASSETFEED_DAYS": "30"}, index=[None, 40, None, 60, None, 50, None]
    )

    assert code == 0
    assert [r.url.params["days"] for r in requests[:2]] == ["30", "30"]
    assert sent(requests)["days"] == 30
    assert sent(requests)["index"] is None
    assert sent(requests)["index_average"] == 50.0


@pytest.mark.parametrize("value", ["10", "0", "week"])
def test_an_unknown_days_value_sends_nothing(value, caplog):
    code, requests = run({**ENV, "ASSETFEED_DAYS": value})

    assert code == 1
    assert requests == []
    assert "ASSETFEED_DAYS must be one of" in caplog.text


@pytest.mark.parametrize(
    "status, error, message",
    [
        (401, {"code": "invalid_api_key"}, "did not accept the key"),
        (429, {"code": "too_many_invalid_keys"}, "did not accept the key"),
        (429, {"code": "credits_exhausted"}, "no requests left"),
        (429, {"code": "insufficient_credits"}, "no requests left"),
        (429, {"code": "rate_limited"}, "Wait a minute"),
        (403, {"code": "tier_restricted"}, "Set ASSETFEED_DAYS to 7"),
        (403, "account_blocked", "did not allow this account"),
    ],
)
def test_a_refusal_is_explained(status, error, message, caplog):
    code, requests = run(status={"mentions": status}, body={"success": False, "error": error})

    assert code == 1
    assert len(requests) == 1
    assert message in caplog.text
    assert f"HTTP {status}" in caplog.text
    assert "test-key" not in caplog.text


@pytest.mark.parametrize("status", [401, 429, 500])
def test_an_api_error_stops_before_the_webhook(status, caplog):
    code, requests = run(status={"mentions": status})

    assert code == 1
    assert len(requests) == 1
    assert f"HTTP {status}" in caplog.text
    assert "test-key" not in caplog.text


def test_a_refused_webhook_fails_without_logging_the_url_or_secret(caplog):
    code, _ = run(flow_status=401)

    assert code == 1
    assert "Flow answered HTTP 401" in caplog.text
    assert "test-token" not in caplog.text
    assert "test-secret" not in caplog.text


@pytest.mark.parametrize("missing", ["ASSETFEED_API_KEY", "ASSETFEED_FLOW_WEBHOOK_URL"])
def test_missing_settings_send_nothing(missing):
    env = {k: v for k, v in ENV.items() if k != missing}

    code, requests = run(env)

    assert code == 1
    assert requests == []
