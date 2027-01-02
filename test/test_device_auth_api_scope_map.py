"""Every /api/v1 endpoint has a scope or is not for devices: deny by default.

Design: docs/prd/device-auth.md, "Scope map" (M-3, M-14). The walk covers the
blueprint as the app registers it, so a new endpoint without an entry fails
here before a device can reach it.
"""

import pytest
from flask import Flask

from utils import mcp_tool_registry
from utils.device_auth import api_scope_map as scope_map
from utils.device_auth.scopes import READ_ACCOUNT, READ_MARKET, WRITE_ORDERS

#: Methods a device request is decided on. HEAD is never mapped; OPTIONS skips the gate.
IGNORED_METHODS = {"HEAD", "OPTIONS"}

#: Remote MCP's write tools and the REST endpoint each one calls.
MCP_WRITE_TOOL_ENDPOINTS = {
    "place_order": "/api/v1/placeorder",
    "place_smart_order": "/api/v1/placesmartorder",
    "place_basket_order": "/api/v1/basketorder",
    "place_split_order": "/api/v1/splitorder",
    "place_options_order": "/api/v1/optionsorder",
    "place_options_multi_order": "/api/v1/optionsmultiorder",
    "modify_order": "/api/v1/modifyorder",
    "cancel_order": "/api/v1/cancelorder",
    "cancel_all_orders": "/api/v1/cancelallorder",
    "close_all_positions": "/api/v1/closeposition",
    "analyzer_toggle": "/api/v1/analyzer/toggle",
}


@pytest.fixture(scope="module")
def api_app():
    from restx_api import api_v1_bp

    app = Flask(__name__)
    app.register_blueprint(api_v1_bp)
    return app


def _rules(app):
    return [rule for rule in app.url_map.iter_rules() if rule.rule.startswith("/api/v1")]


def _pairs(app):
    pairs = set()
    for rule in _rules(app):
        for method in rule.methods - IGNORED_METHODS:
            pairs.add((scope_map.normalize_rule(rule.rule), method))
    return pairs


def test_every_registered_pair_is_in_exactly_one_list(api_app):
    pairs = _pairs(api_app)
    mapped = set(scope_map.API_SCOPES)
    refused = set(scope_map.NOT_FOR_DEVICES)
    assert not mapped & refused
    missing = pairs - mapped - refused
    assert not missing, f"endpoints with no scope and not refused: {sorted(missing)}"
    stale = (mapped | refused) - pairs
    assert not stale, f"map entries for endpoints that do not exist: {sorted(stale)}"


def test_the_counts_are_the_designs(api_app):
    by_scope = {}
    for scope in scope_map.API_SCOPES.values():
        by_scope[scope] = by_scope.get(scope, 0) + 1
    assert by_scope == {WRITE_ORDERS: 17, READ_ACCOUNT: 17, READ_MARKET: 25, scope_map.ANY_SCOPE: 1}
    assert len(scope_map.NOT_FOR_DEVICES - scope_map.RESTX_OWN_ROUTES) == 18
    assert ("/api/v1/placeorder/protected", "POST") in scope_map.NOT_FOR_DEVICES
    assert scope_map.RESTX_OWN_ROUTES <= scope_map.NOT_FOR_DEVICES


def test_restx_own_routes_are_named_one_by_one(api_app):
    assert scope_map.RESTX_OWN_ROUTES == frozenset(
        {("/api/v1/swagger.json", "GET"), ("/api/v1", "GET")}
    )
    restx_own = set()
    for rule in _rules(api_app):
        if rule.endpoint in ("api_v1.specs", "api_v1.root"):
            for method in rule.methods - IGNORED_METHODS:
                restx_own.add((scope_map.normalize_rule(rule.rule), method))
    assert restx_own == scope_map.RESTX_OWN_ROUTES


def test_head_is_never_mapped(api_app):
    for rule in _rules(api_app):
        assert scope_map.required_scope(rule.rule, "HEAD") is None, rule.rule
    assert scope_map.required_scope("/api/v1/ticker/<string:symbol>", "GET") == READ_MARKET
    assert scope_map.required_scope("/api/v1/ticker/<string:symbol>", "HEAD") is None
    assert scope_map.required_scope("/api/v1/instruments/", "GET") == READ_MARKET
    assert scope_map.required_scope("/api/v1/instruments/", "HEAD") is None
    assert all(method != "HEAD" for _rule, method in scope_map.API_SCOPES)


def test_analyzer_toggle_is_not_for_devices():
    assert ("/api/v1/analyzer/toggle", "POST") in scope_map.NOT_FOR_DEVICES
    assert scope_map.required_scope("/api/v1/analyzer/toggle", "POST") is None
    assert scope_map.required_scope("/api/v1/analyzer/", "POST") == READ_ACCOUNT


def test_every_mcp_write_tool_with_an_endpoint_maps_to_trading():
    write_tools = {
        name
        for name, scope in mcp_tool_registry.TOOL_SCOPES.items()
        if scope == mcp_tool_registry.SCOPE_WRITE_ORDERS
    }
    assert write_tools == set(MCP_WRITE_TOOL_ENDPOINTS)
    for tool, rule in MCP_WRITE_TOOL_ENDPOINTS.items():
        if tool == "analyzer_toggle":
            continue
        assert scope_map.required_scope(rule, "POST") == WRITE_ORDERS, tool


def test_trailing_slashes_do_not_matter():
    assert scope_map.required_scope("/api/v1/placeorder/", "POST") == WRITE_ORDERS
    assert scope_map.required_scope("/api/v1/placeorder", "POST") == WRITE_ORDERS
    assert scope_map.required_scope("/api/v1/", "GET") is None


def test_anything_unmapped_is_refused():
    assert scope_map.required_scope("/api/v1/somethingnew", "POST") is None
    assert scope_map.required_scope("/api/v1/placeorder", "GET") is None
    assert scope_map.required_scope("/api/v1/placeorder", "DELETE") is None
    assert scope_map.required_scope("/api/v1/telegram/config", "GET") is None
    assert scope_map.required_scope("/api/v1/chart", "GET") is None
    assert scope_map.required_scope(None, "POST") is None


def test_ping_takes_any_granted_scope():
    assert scope_map.required_scope("/api/v1/ping/", "POST") == scope_map.ANY_SCOPE
