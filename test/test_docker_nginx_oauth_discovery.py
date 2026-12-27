"""The nginx site of a Docker install lets hosted clients find Remote MCP's OAuth.

ChatGPT and Claude read the RFC 9728 and RFC 8414 metadata under /.well-known/
before they register or sign in. A 403 there makes ChatGPT report that the
server does not implement OAuth.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "install" / "install-docker.sh"
ENABLER = ROOT / "install" / "enable-remote-mcp-docker.sh"

OLD_SITE_RULE = "    location ~ /\\. {\n"
DISCOVERY_PATHS = (
    "/.well-known/oauth-protected-resource",
    "/.well-known/oauth-protected-resource/mcp",
    "/.well-known/oauth-authorization-server",
    "/mcp/.well-known/oauth-protected-resource",
)
HIDDEN_PATHS = ("/.env", "/.git/config", "/static/.htaccess", "/.well-known/.git/config")
DENY_BLOCK = re.compile(r"^\s*location ~ (\S+) \{\n\s*deny all;", re.MULTILINE)


def _deny_patterns() -> list[re.Pattern[str]]:
    rules = DENY_BLOCK.findall(INSTALLER.read_text(encoding="utf-8"))
    assert rules, "install-docker.sh no longer hides dot files"
    return [re.compile(rule) for rule in rules]


def _site_rule() -> str:
    """The hidden-file rule line install-docker.sh writes, as nginx reads it."""
    text = INSTALLER.read_text(encoding="utf-8")
    match = re.search(r"^ *location ~ /\\\.\S* \{\n(?= *deny all;)", text, re.MULTILINE)
    assert match is not None
    return match.group(0)


@pytest.mark.parametrize("path", DISCOVERY_PATHS)
def test_the_docker_site_lets_oauth_discovery_reach_openalgo(path: str) -> None:
    assert not [p.pattern for p in _deny_patterns() if p.search(path)]


@pytest.mark.parametrize("path", HIDDEN_PATHS)
def test_the_docker_site_still_hides_dot_files(path: str) -> None:
    assert any(p.search(path) for p in _deny_patterns())


@pytest.mark.parametrize(
    "path", ("/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource")
)
def test_the_enabler_accepts_only_200_from_oauth_discovery(path: str) -> None:
    call = re.search(
        rf'^probe "[^"]+"\s+"\$MCP_URL{re.escape(path)}"(?:\s+\'([^\']+)\')?\s*$',
        ENABLER.read_text(encoding="utf-8"),
        re.MULTILINE,
    )
    assert call is not None
    expected = call.group(1)
    assert expected is not None, "the discovery probe takes the default 200, 401 or 403"
    assert re.search(expected, "200")
    assert not [code for code in ("401", "403", "404", "000") if re.search(expected, code)]


def _run_allow(tmp_path: Path, nginx_test_exit: int) -> tuple[Path, Path, str]:
    """Run the enabler's nginx step for example.com with nginx and systemctl stubbed."""
    bash = shutil.which("bash")
    # Git for Windows' bash and sed rewrite path-like arguments when a Windows
    # process starts them, and its bash may be WSL's.
    if bash is None or sys.platform == "win32":
        pytest.skip("needs the bash and sed of a POSIX system")
    script = ENABLER.read_text(encoding="utf-8")
    step = re.search(r"^allow_oauth_discovery_in_nginx\(\) \{\n.*?^\}\n", script, re.S | re.M)
    assert step is not None

    sites = tmp_path / "sites-available"
    sites.mkdir()
    site = sites / "example.com"
    site.write_text(f"server {{\n{OLD_SITE_RULE}        deny all;\n    }}\n}}\n", encoding="utf-8")
    other = sites / "other.example.org"
    other.write_text(site.read_text(encoding="utf-8"), encoding="utf-8")

    stubs = tmp_path / "bin"
    stubs.mkdir()
    calls = tmp_path / "calls"
    for name, body in (("nginx", f"exit {nginx_test_exit}"), ("systemctl", "exit 0")):
        stub = stubs / name
        stub.write_text(f'#!/bin/sh\necho "{name} $*" >> "{calls}"\n{body}\n', encoding="utf-8")
        stub.chmod(0o755)

    program = (
        "set -e\n"
        'log() { printf "%s\\n" "$1"; }\n'
        f"{step.group(0)}"
        "allow_oauth_discovery_in_nginx example.com\n"
    )
    subprocess.run(
        [bash, "-c", program],
        env={**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}", "NGINX_SITES_DIR": str(sites)},
        capture_output=True,
        text=True,
        check=nginx_test_exit == 0,
    )
    return site, other, calls.read_text(encoding="utf-8") if calls.exists() else ""


def test_the_enabler_opens_discovery_on_a_site_that_hides_it(tmp_path: Path) -> None:
    site, other, calls = _run_allow(tmp_path, nginx_test_exit=0)

    assert _site_rule() in site.read_text(encoding="utf-8")
    assert OLD_SITE_RULE in other.read_text(encoding="utf-8")
    assert [b for b in site.parent.iterdir() if b.name.startswith("example.com.pre-mcp.")]
    assert calls.splitlines() == ["nginx -t", "systemctl reload nginx"]


def test_the_enabler_restores_the_site_when_nginx_refuses_the_change(tmp_path: Path) -> None:
    site, _, calls = _run_allow(tmp_path, nginx_test_exit=1)

    assert OLD_SITE_RULE in site.read_text(encoding="utf-8")
    assert calls.splitlines() == ["nginx -t"]
