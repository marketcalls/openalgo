"""API tests for the /nifty-options Flask blueprint."""

from __future__ import annotations

from flask import Flask

from blueprints.nifty_options import nifty_options_bp


def _make_app():
    app = Flask(__name__)
    app.secret_key = "test-secret"
    app.config["TESTING"] = True
    app.add_url_rule("/login", endpoint="auth.login", view_func=lambda: ("login", 401))
    app.register_blueprint(nifty_options_bp)
    return app


def test_nifty_options_api_requires_session():
    app = _make_app()
    client = app.test_client()
    resp = client.get("/nifty-options/api/status")
    assert resp.status_code in (302, 401)


def test_nifty_options_config_put_and_scripts(tmp_path, monkeypatch):
    cfg_file = tmp_path / "nifty_options_config.json"
    monkeypatch.setattr("services.nifty_options_config.CONFIG_FILE", cfg_file)
    monkeypatch.setattr(
        "services.nifty_options_config.validate_config",
        lambda payload, **_kw: ({**payload, "lots": int(payload.get("lots", 1))}, None)
        if int(payload.get("lots", 1)) >= 1
        else (None, "lots must be between 1 and 100."),
    )
    monkeypatch.setattr(
        "blueprints.nifty_options.list_oscript_strategies",
        lambda: [{"file": "EMA50_EMA5_ADX.oscript", "title": "EMA50_EMA5_ADX", "inputs": []}],
    )
    monkeypatch.setattr("utils.session.is_session_valid", lambda *_a, **_kw: True)

    app = _make_app()
    client = app.test_client()
    with client.session_transaction() as sess:
        sess["logged_in"] = True
        sess["user"] = "himujay"

    scripts_resp = client.get("/nifty-options/api/scripts")
    assert scripts_resp.status_code == 200
    assert scripts_resp.get_json()["scripts"][0]["file"] == "EMA50_EMA5_ADX.oscript"

    bad_resp = client.put("/nifty-options/api/config", json={"lots": 0})
    assert bad_resp.status_code == 400

    ok_resp = client.put("/nifty-options/api/config", json={"lots": 1, "product": "MIS"})
    assert ok_resp.status_code == 200
    assert ok_resp.get_json()["config"]["lots"] == 1
