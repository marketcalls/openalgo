"""Device sign-in: the bounded JSONL audit log.

Design: docs/prd/device-auth.md, "Audit logging".
"""

import json
import threading

import pytest

from utils import jsonl_audit
from utils.device_auth import audit


def _lines(path):
    return path.read_text(encoding="utf-8").splitlines()


def test_lines_are_json_with_ts_and_event(tmp_path):
    log = jsonl_audit.BoundedJsonlLog(tmp_path / "a.jsonl")
    log.append({"event": "x", "n": 1})
    (line,) = _lines(tmp_path / "a.jsonl")
    entry = json.loads(line)
    assert entry["event"] == "x"
    assert entry["n"] == 1
    assert "ts" in entry


def test_a_file_past_the_threshold_is_cut_to_max_lines(tmp_path):
    path = tmp_path / "a.jsonl"
    log = jsonl_audit.BoundedJsonlLog(path, max_lines=50, trim_bytes=2_000)
    for i in range(200):
        log.append({"event": "x", "i": i, "pad": "p" * 20})
    lines = _lines(path)
    assert len(lines) <= 50 + 1
    for line in lines:
        json.loads(line)
    # The last line written is the last line kept.
    assert json.loads(lines[-1])["i"] == 199
    # One more write past the threshold leaves exactly max_lines.
    log.append({"event": "x", "i": 200, "pad": "p" * 200})
    lines = _lines(path)
    assert len(lines) == 50
    assert json.loads(lines[-1])["i"] == 200


def test_a_failing_write_is_logged_and_does_not_raise(tmp_path, monkeypatch):
    target = tmp_path / "dir-not-file"
    target.mkdir()
    log = jsonl_audit.BoundedJsonlLog(target)
    seen = []
    monkeypatch.setattr(jsonl_audit.logger, "exception", lambda *a, **k: seen.append(a))
    log.append({"event": "x"})
    assert seen


def test_eight_threads_leave_every_line_complete(tmp_path):
    path = tmp_path / "a.jsonl"
    log = jsonl_audit.BoundedJsonlLog(path, max_lines=100_000, trim_bytes=50_000_000)
    barrier = threading.Barrier(8)

    def worker(n):
        barrier.wait()
        for i in range(500):
            log.append({"event": "x", "t": n, "i": i})

    threads = [threading.Thread(target=worker, args=(n,), name=f"audit-test-{n}") for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    lines = _lines(path)
    assert len(lines) == 4000
    pairs = {(json.loads(line)["t"], json.loads(line)["i"]) for line in lines}
    assert len(pairs) == 4000


def test_two_instances_on_one_file_share_one_lock(tmp_path):
    a = jsonl_audit.BoundedJsonlLog(tmp_path / "a.jsonl")
    b = jsonl_audit.BoundedJsonlLog(tmp_path / "a.jsonl")
    assert a._lock is b._lock


# --- the device audit helper ---------------------------------------------------


@pytest.fixture
def device_log(tmp_path, monkeypatch):
    path = tmp_path / "device_auth.jsonl"
    monkeypatch.setattr(audit, "_log", jsonl_audit.BoundedJsonlLog(path))
    return path


def test_audit_writes_event_ts_and_ip(device_log):
    audit.audit("request.created", ip="192.168.1.23", request_id=7, client_id="openalgo-mobile")
    (line,) = _lines(device_log)
    entry = json.loads(line)
    assert entry["event"] == "request.created"
    assert entry["ip"] == "192.168.1.23"
    assert entry["request_id"] == 7
    assert entry["ts"]


def test_forbidden_keys_never_reach_the_file(device_log):
    secret_fields = {key: f"SECRET-{key}" for key in audit.FORBIDDEN_KEYS}
    audit.audit("token.issued", ip="1.2.3.4", device_id="d1", **secret_fields)
    audit.warn("refresh.reuse_detected", ip="1.2.3.4", device_id="d1", **secret_fields)
    text = device_log.read_text(encoding="utf-8")
    assert "SECRET-" not in text
    assert "d1" in text


def test_forbidden_keys_cover_the_design_list():
    assert {
        "access_token",
        "refresh_token",
        "device_code",
        "user_code",
        "typed_code",
        "password",
        "totp_code",
        "apikey",
        "api_key",
        "token",
    } <= audit.FORBIDDEN_KEYS


def test_warn_writes_the_line_and_logs_a_warning_marked_for_diagnostics(
    device_log, caplog, monkeypatch
):
    from utils.logging import DIAGNOSTICS

    seen = []
    monkeypatch.setattr(audit.logger, "warning", lambda msg, *a, **k: seen.append((msg, k)))
    audit.warn("device.signed_out", ip="1.2.3.4", device_id="d1", reason="signed_out", password="x")
    assert json.loads(_lines(device_log)[0])["event"] == "device.signed_out"
    assert len(seen) == 1
    message, kwargs = seen[0]
    assert "device.signed_out" in message
    assert "d1" in message
    assert "password" not in message
    # errors.jsonl takes ERROR and up only; the mark lets this WARNING reach Diagnostics
    assert kwargs.get("extra") == {DIAGNOSTICS: True}


def test_audit_never_raises(monkeypatch):
    class Broken:
        def append(self, entry):
            raise OSError("disk")

    monkeypatch.setattr(audit, "_log", Broken())
    audit.audit("x", ip=None)
    audit.warn("x", ip=None)


def test_the_default_file_is_device_auth_jsonl_under_log_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("LOG_DIR", str(tmp_path))
    assert audit._default_log().path == tmp_path / "device_auth.jsonl"
    assert audit._get_log() is audit._log
