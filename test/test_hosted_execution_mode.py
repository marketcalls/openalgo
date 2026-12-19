"""Run with python -m unittest discover -s test -p test_hosted_execution_mode.py. Never connects to a broker."""

import importlib.util
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import chdir, nullcontext
from datetime import UTC
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

from flask import Blueprint, Flask, request

from utils import strategy_execution as modes

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / (name.replace(".", "/") + ".py"))
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class HostedModes(unittest.TestCase):
    def setUp(self):
        self.enterContext(chdir(self.enterContext(tempfile.TemporaryDirectory())))
        self.enterContext(patch.dict(os.environ, {"DATABASE_URL": "sqlite://"}, clear=True))
        mocks = {
            name: MagicMock()
            for name in """
            database.auth_db database.action_center_db database.market_calendar_db
            utils.logging utils.thread_safe_cache utils.session utils.db_sessions utils.shutdown
            utils.constants utils.broker_backpressure utils.event_bus utils.httpx_client
            apscheduler.schedulers.background apscheduler.triggers.cron psutil pytz
            events extensions restx_api.schemas services.sandbox_service
        """.split()
        }

        def replace_module(name, module):
            if name in sys.modules:
                self.addCleanup(sys.modules.__setitem__, name, sys.modules[name])
            else:
                self.addCleanup(sys.modules.pop, name, None)
            sys.modules[name] = module

        for name, module in mocks.items():
            replace_module(name, module)
        mocks["utils.session"].check_session_validity = lambda f: f
        mocks["utils.db_sessions"].releases_scoped_sessions = lambda f: f
        mocks["pytz"].timezone.return_value = UTC
        mocks["utils.httpx_client"].watch_for_unanswered_writes = lambda: nullcontext([])
        self.auth = mocks["database.auth_db"]
        self.auth.PEPPER = "test-only"
        self.auth.get_api_key_for_tradingview.return_value = "mock-key"
        self.settings = load("database.settings_db")
        replace_module("database.settings_db", self.settings)
        self.settings._settings_cache.get.return_value = False
        with patch("atexit.register"):
            self.host = load("blueprints.python_strategy")
        self.host.check_master_contract_ready = lambda: (True, "")
        self.host.create_subprocess_args = dict
        self.host.get_python_executable = lambda: "mock"
        self.host.subprocess = MagicMock()
        self.host.subprocess.Popen.return_value.pid = 123
        self.orders = load("services.place_order_service")
        self.orders.import_broker_module = MagicMock()
        self.live = self.orders.import_broker_module.return_value.place_order_api
        self.live.return_value = (MagicMock(status=200), {}, "live")
        self.paper = mocks["services.sandbox_service"].sandbox_place_order
        self.paper.return_value = (True, {"orderid": "paper"}, 200)
        self.engine = self.enterContext(patch.object(modes, "ensure_sandbox"))
        self.barrier = None
        self.app = Flask(__name__)
        self.app.secret_key = "test"
        self.app.testing = True
        self.app.register_blueprint(self.host.python_strategy_bp)
        api = Blueprint("api", __name__, url_prefix="/api/v1")
        modes.register_strategy_modes(api)

        @api.post("/placeorder")
        def place():
            if self.barrier:
                self.barrier.wait(timeout=5)
            _, result, status = self.orders.place_order_with_auth(
                {}, "mock", "mock", request.json, emit_event=False
            )
            return result, status

        @api.post("/analyzer")
        def analyzer():
            self.fail("The strategy must never reach the account toggle")

        @api.get("/instruments")
        def instruments():
            return {"authenticated": request.args["apikey"] == "mock-key"}

        self.app.register_blueprint(api)
        self.client = self.app.test_client()
        with self.client.session_transaction() as session:
            session["user"] = "owner"
        for name in ("a", "b", "legacy"):
            Path(name).touch()
            self.host.STRATEGY_CONFIGS[name] = {"user_id": "owner", "file_path": name}

    def change(self, name, mode):
        return self.client.post("/python/execution-mode/" + name, json={"execution_mode": mode})

    def launch(self, name):
        ok, message = self.host.start_strategy_process(name)
        self.assertTrue(ok, message)
        return self.host.subprocess.Popen.call_args.kwargs["env"]["OPENALGO_API_KEY"]

    def send(self, key):
        result = self.app.test_client().post("/api/v1/placeorder", json={"apikey": key})
        self.assertIsNone(modes.execution_mode.get())
        return result

    def test_upload_and_reload(self):
        self.host.schedule_strategy = MagicMock()
        self.host.get_schedule_status = lambda config: ("scheduled", "")
        ids = []
        for mode in ("sandbox", "live"):
            response = self.client.post(
                "/python/new",
                data={
                    "strategy_file": (BytesIO(b"# inert"), "same.py"),
                    "execution_mode": mode,
                },
            )
            self.assertEqual(response.status_code, 200, response.data)
            ids.append(response.get_json()["data"]["strategy_id"])
        self.assertNotEqual(*ids)
        self.host.load_configs()
        strategies = self.client.get("/python/api/strategies").get_json()["strategies"]
        saved = {s["id"]: s["execution_mode"] for s in strategies}
        self.assertEqual([saved[i] for i in ids], ["sandbox", "live"])
        self.assertEqual(saved["legacy"], "default")

    def test_concurrent_modes_and_legacy(self):
        self.assertEqual(self.change("a", "sandbox").status_code, 200)
        self.assertEqual(self.change("b", "live").status_code, 200)
        keys = [self.launch(name) for name in ("a", "b", "legacy")]
        self.assertEqual(keys[2], "mock-key")
        self.assertEqual(self.change("a", "live").status_code, 409)
        self.barrier = threading.Barrier(3)
        with ThreadPoolExecutor(3) as pool:
            for default in (False, True):
                self.settings._settings_cache.get.return_value = default
                results = list(pool.map(self.send, keys))
                self.assertEqual(
                    [r.json["orderid"] for r in results],
                    ["paper", "live", "paper" if default else "live"],
                )
        self.assertEqual(self.live.call_count, 3)
        self.assertEqual(self.paper.call_count, 3)

    def test_restart_rotation_and_failure(self):
        self.change("a", "sandbox")
        key = self.launch("a")
        self.host.STRATEGY_CONFIGS.clear()
        self.host.load_configs()
        self.assertTrue(modes.sandbox_configured())
        self.assertEqual(self.send(key).json["orderid"], "paper")
        self.engine.side_effect = RuntimeError()
        self.assertEqual(self.send(key).status_code, 503)
        self.engine.side_effect = None
        self.assertEqual(self.send(key + "x").status_code, 403)
        self.host.RUNNING_STRATEGIES.clear()
        self.host.STRATEGY_CONFIGS["a"]["is_running"] = False
        self.assertEqual(self.change("a", "live").status_code, 200)
        self.assertEqual(self.send(key).status_code, 403)
        modes.CONFIG_FILE.write_text("{")
        self.assertEqual(self.send(key).status_code, 403)
        self.live.assert_not_called()

    def test_scope_and_exception_cleanup(self):
        self.change("a", "sandbox")
        key = self.launch("a")
        self.assertEqual(
            self.client.post("/api/v1/analyzer", json={"apikey": key}).status_code, 403
        )
        data = self.client.get("/api/v1/instruments", query_string={"apikey": key}).get_json()
        self.assertTrue(data["authenticated"])
        self.paper.side_effect = RuntimeError("mock failure")
        with self.assertRaises(RuntimeError):
            self.send(key)
        self.assertIsNone(modes.execution_mode.get())
        self.live.assert_not_called()
        self.assertEqual(self.send("mock-key").json["orderid"], "live")

    def test_invalid_saved_mode(self):
        self.change("a", "sandbox")
        del self.host.STRATEGY_CONFIGS["a"]["execution_mode"]
        self.assertFalse(self.host.start_strategy_process("a")[0])
        self.host.subprocess.Popen.assert_not_called()

    def test_mode_owner_comes_from_session(self):
        del self.host.STRATEGY_CONFIGS["legacy"]["user_id"]
        body = {"execution_mode": "sandbox", "user_id": "other"}
        url = "/python/execution-mode/legacy"
        self.assertEqual(self.app.test_client().post(url, json=body).status_code, 401)
        self.assertEqual(self.client.post(url, json=body).status_code, 200)
        self.host.load_configs()
        self.assertEqual(self.host.STRATEGY_CONFIGS["legacy"]["user_id"], "owner")

    def test_validation_and_rollback(self):
        self.assertEqual(self.change("a", "unsafe").status_code, 400)
        self.host.STRATEGY_CONFIGS["b"]["user_id"] = "other"
        self.assertEqual(self.change("b", "live").status_code, 403)
        self.change("a", "sandbox")
        with patch.object(self.host, "save_configs", return_value=False):
            self.assertEqual(self.change("a", "live").status_code, 500)
        self.assertEqual(self.host.STRATEGY_CONFIGS["a"]["execution_mode"], "sandbox")
        self.auth.get_api_key_for_tradingview.return_value = None
        self.assertFalse(self.host.start_strategy_process("a")[0])
        self.host.subprocess.Popen.assert_not_called()

    def test_deferred_order_refused(self):
        from database.order_mode import OrderMode

        router = load("services.order_router_service")
        router.order_mode_for_api_key = lambda key: OrderMode.SEMI_AUTO
        router.queue_order = MagicMock()
        token = modes.execution_mode.set("sandbox")
        try:
            self.assertEqual(router.hold_for_approval("mock", {}, "placeorder")[2], 403)
            router.queue_order.assert_not_called()
        finally:
            modes.execution_mode.reset(token)
