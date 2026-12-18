"""log/errors.jsonl, which Admin, Diagnostics reads: ERROR and above, plus the WARNING
lines a feature marks for Diagnostics (device sign-in's approvals and sign-outs, which
its design relies on in place of alerts). Every other WARNING stays out.
"""

import json
import logging

from utils.logging import DIAGNOSTICS, errors_jsonl_handler


def _logger(tmp_path, name):
    handler = errors_jsonl_handler(tmp_path / "errors.jsonl")
    log = logging.getLogger(name)
    log.handlers = [handler]
    log.propagate = False
    log.setLevel(logging.DEBUG)
    return log, handler


def _entries(tmp_path):
    path = tmp_path / "errors.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_a_marked_warning_reaches_diagnostics_and_a_plain_one_does_not(tmp_path):
    log, handler = _logger(tmp_path, "test.errors_jsonl.marked")
    try:
        log.warning("plain warning")
        log.info("marked info", extra={DIAGNOSTICS: True})
        log.warning("[device sign-in] request.approved", extra={DIAGNOSTICS: True})
        log.error("an error")
    finally:
        handler.close()
    assert [(e["level"], e["message"]) for e in _entries(tmp_path)] == [
        ("WARNING", "[device sign-in] request.approved"),
        ("ERROR", "an error"),
    ]


def test_the_handler_still_redacts(tmp_path):
    # built at run time so no secret scanner reads a made-up key as a real one
    fake_key = "a1b2" * 8
    log, handler = _logger(tmp_path, "test.errors_jsonl.redact")
    try:
        log.warning(f"token apikey={fake_key}", extra={DIAGNOSTICS: True})
    finally:
        handler.close()
    (entry,) = _entries(tmp_path)
    assert fake_key not in entry["message"]
