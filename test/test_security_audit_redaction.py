"""The security audit report points at a hardcoded key without carrying it."""

from __future__ import annotations

from pathlib import Path

import pytest

SKILL_DIR = Path(__file__).resolve().parents[1] / ".claude" / "skills" / "security-audit"
NOT_A_REAL_KEY = "NotARealKeyOnlyForThisTest0123"
HARDCODED_KEY_RULE = "Secrets: hardcoded key literal"


@pytest.fixture
def audit(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(SKILL_DIR))
    import audit as module

    monkeypatch.setattr(module, "REPO", tmp_path)
    monkeypatch.setattr(module, "findings", [])
    monkeypatch.setattr(module, "run", lambda *_args, **_kwargs: (-2, "", "tool not found"))
    (tmp_path / "frontend" / "src").mkdir(parents=True)
    (tmp_path / "frontend" / "package.json").write_text("{}", encoding="utf-8")
    return module


def _write_source(root: Path, text: str) -> Path:
    source = root / "frontend" / "src" / "config.ts"
    source.write_text(text, encoding="utf-8")
    return source.relative_to(root)


def test_a_hardcoded_key_reaches_the_report_as_a_fingerprint(audit, tmp_path):
    relative = _write_source(
        tmp_path, f'const ready = true\nexport const apiKey = "{NOT_A_REAL_KEY}"\n'
    )

    rows = audit.check_frontend()

    [row] = [row for row in rows if row[1] == HARDCODED_KEY_RULE]
    severity, _rule, file, line, source = row
    assert (severity, file, line) == ("CRITICAL", str(relative), 2)
    assert NOT_A_REAL_KEY not in source
    assert source == f'export const apiKey = "<redacted {audit.fingerprint(NOT_A_REAL_KEY)}>"'
    assert not any(
        NOT_A_REAL_KEY in str(value) for found in audit.findings for value in found.values()
    )


def test_a_line_without_a_secret_keeps_its_source(audit, tmp_path):
    _write_source(tmp_path, "el.innerHTML = markup\n")

    rows = audit.check_frontend()

    assert [row[4] for row in rows] == ["el.innerHTML = markup"]
