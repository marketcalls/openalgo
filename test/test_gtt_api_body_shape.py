"""The GTT cancel and modify endpoints refuse a body that is not a JSON object.

A JSON array, string or number fails the schema, and the error path then read
it as a dict, so the caller got a 500 and the log a traceback. Neither endpoint
may reach its service with such a body, in Live or in Analyze mode.
"""

import pytest
from flask import Flask
from flask_restx import Api

from limiter import limiter
from restx_api import cancel_gtt_order, modify_gtt_order

ENDPOINTS = {
    "/api/v1/cancelgttorder": (cancel_gtt_order, "cancel_gtt_order"),
    "/api/v1/modifygttorder": (modify_gtt_order, "modify_gtt_order"),
}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(limiter, "enabled", False)
    app = Flask(__name__)
    rest_api = Api(app)
    rest_api.add_namespace(cancel_gtt_order.api, path="/api/v1/cancelgttorder")
    rest_api.add_namespace(modify_gtt_order.api, path="/api/v1/modifygttorder")
    return app.test_client()


@pytest.mark.parametrize("analyze", [False, True])
@pytest.mark.parametrize("url", list(ENDPOINTS))
@pytest.mark.parametrize("body", [["apikey", "x"], "trigger", 42])
def test_a_body_that_is_not_an_object_is_refused_with_400(client, monkeypatch, url, body, analyze):
    module, service_name = ENDPOINTS[url]
    called = []
    monkeypatch.setattr(module, "get_analyze_mode", lambda: analyze)
    monkeypatch.setattr(module, service_name, lambda **kwargs: called.append(kwargs))
    published: list[object] = []
    monkeypatch.setattr(module.bus, "publish", published.append)

    response = client.post(url, json=body)

    assert response.status_code == 400
    assert response.get_json() == {
        "status": "error",
        "message": "Send the request as a JSON object.",
    }
    assert called == []


@pytest.mark.parametrize("url", list(ENDPOINTS))
def test_an_object_missing_its_fields_is_still_a_validation_error(client, monkeypatch, url):
    module, service_name = ENDPOINTS[url]
    monkeypatch.setattr(module, "get_analyze_mode", lambda: False)
    monkeypatch.setattr(module, service_name, lambda **kwargs: pytest.fail("service reached"))
    published: list[object] = []
    monkeypatch.setattr(module.bus, "publish", published.append)

    response = client.post(url, json={"apikey": "x"})

    assert response.status_code == 400
    assert response.get_json()["status"] == "error"
    assert len(published) == 1
