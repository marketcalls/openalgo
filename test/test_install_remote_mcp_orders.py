"""The installers let Remote MCP place orders only after the operator says yes.

Each installer that enables Remote MCP asks whether connected AI clients may
place, modify and cancel live orders, defaulting to No. Only a yes writes
MCP_OAUTH_WRITE_SCOPE_ENABLED = 'True'; approval of new connectors keeps the
.sample.env value (issue #2729).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALLERS = ("install.sh", "install-docker.sh", "install-multi.sh")
QUESTION = (
    "Allow AI clients connected through Remote MCP to place, modify and cancel live orders? (y/N): "
)
ORDERS_GUARD = re.compile(r'^\s*if \[ "\$MCP_ALLOW_ORDERS" = "true" \]; then$')
WRITES_ORDERS_ON = re.compile(r"MCP_OAUTH_WRITE_SCOPE_ENABLED = 'True'")
APPLY_BLOCK = re.compile(
    r'^( *)if \[ "\$ENABLE_REMOTE_MCP" = "true" \]; then\n.*?^\1fi\n', re.S | re.M
)
ASK_FUNCTION = re.compile(r"^ask_remote_mcp_orders\(\) \{\n.*?^\}\n", re.S | re.M)
# The installers run only on Linux (they read /etc/os-release and use apt and
# systemd) and edit .env with GNU sed's `sed -i SCRIPT FILE`. BSD sed, as on a
# macOS runner, reads SCRIPT as a backup suffix, so where sed is not GNU the
# test gives `sed -i` its GNU meaning by writing the edit through a redirect.
GNU_SED_IN_PLACE = """\
if ! sed --version >/dev/null 2>&1; then
    sed() {
        if [ "$1" != "-i" ] || [ "$#" -ne 3 ]; then
            command sed "$@"
            return
        fi
        command sed "$2" "$3" > "$3.edited" && cat "$3.edited" > "$3" && rm -f "$3.edited"
    }
fi
"""


def _script(name: str) -> str:
    return (ROOT / "install" / name).read_text(encoding="utf-8")


def _bash() -> str:
    bash = shutil.which("bash")
    # Git for Windows' bash and sed rewrite path-like arguments when a Windows
    # process starts them, and its bash may be WSL's.
    if bash is None or sys.platform == "win32":
        pytest.skip("needs the bash and sed of a POSIX system")
    return bash


def _env_value(text: str, key: str) -> str:
    found = re.findall(rf"(?m)^{key} = '([^']*)'$", text)
    assert len(found) == 1, found
    return found[0]


@pytest.mark.parametrize("installer", INSTALLERS)
def test_each_installer_asks_before_allowing_orders(installer: str) -> None:
    text = _script(installer)
    asked = ASK_FUNCTION.search(text)

    assert asked is not None
    assert QUESTION in asked.group(0)
    assert re.search(r"(?m)^\s*ask_remote_mcp_orders$", text)


@pytest.mark.parametrize("installer", INSTALLERS)
def test_each_installer_turns_orders_on_only_under_a_yes(installer: str) -> None:
    lines = _script(installer).splitlines()
    writes = [index for index, line in enumerate(lines) if WRITES_ORDERS_ON.search(line)]

    assert len(writes) == 1
    assert ORDERS_GUARD.match(lines[writes[0] - 1]), lines[writes[0]]


@pytest.mark.parametrize("installer", (*INSTALLERS, "enable-remote-mcp-docker.sh"))
def test_no_installer_turns_approval_off(installer: str) -> None:
    text = _script(installer)

    assert "MCP_OAUTH_REQUIRE_APPROVAL = 'False'" not in text
    assert not re.search(r"MCP_OAUTH_REQUIRE_APPROVAL['\"]?\s+['\"]?False", text)


@pytest.mark.parametrize("installer", INSTALLERS)
@pytest.mark.parametrize(
    ("answer", "allowed"),
    [
        ("", "false"),
        ("n", "false"),
        ("no", "false"),
        ("nope", "false"),
        ("yess", "false"),
        ("y", "true"),
        ("Y", "true"),
        ("yes", "true"),
        ("YES", "true"),
        (None, "false"),
    ],
)
def test_the_order_question_defaults_to_no(
    installer: str, answer: str | None, allowed: str
) -> None:
    bash = _bash()
    asked = ASK_FUNCTION.search(_script(installer))
    assert asked is not None
    program = f'set -e\n{asked.group(0)}ask_remote_mcp_orders\nprintf "%s" "$MCP_ALLOW_ORDERS"\n'

    result = subprocess.run(
        [bash, "-c", program],
        input=None if answer is None else f"{answer}\n",
        stdin=subprocess.DEVNULL if answer is None else None,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout == allowed


@pytest.mark.parametrize("installer", INSTALLERS)
@pytest.mark.parametrize("allow_orders", ["true", "false"])
def test_enabling_remote_mcp_keeps_approval_and_writes_orders_only_on_a_yes(
    tmp_path: Path, installer: str, allow_orders: str
) -> None:
    bash = _bash()
    block = APPLY_BLOCK.search(_script(installer))
    assert block is not None
    sample = (ROOT / ".sample.env").read_text(encoding="utf-8")
    env_file = tmp_path / ".env"
    env_file.write_text(sample, encoding="utf-8")
    program = (
        "set -e\n"
        f"{GNU_SED_IN_PLACE}"
        'sudo() { "$@"; }\n'
        "log() { :; }\n"
        "log_message() { :; }\n"
        f'SUDO=""\nOPENALGO_PATH="{tmp_path}"\nENV_FILE="{env_file}"\n'
        f'DOMAIN=example.com\nENABLE_REMOTE_MCP=true\nMCP_ALLOW_ORDERS="{allow_orders}"\n'
        f'cd "{tmp_path}"\n'
        f"{block.group(0)}"
    )

    result = subprocess.run([bash, "-c", program], capture_output=True, text=True)

    assert result.returncode == 0, result.stderr
    written = env_file.read_text(encoding="utf-8")
    changed = {
        line
        for line in set(written.splitlines()) ^ set(sample.splitlines())
        if not line.startswith("#")
    }
    assert _env_value(written, "MCP_HTTP_ENABLED") == "True"
    assert _env_value(written, "MCP_PUBLIC_URL") == "https://example.com"
    assert _env_value(written, "MCP_OAUTH_REQUIRE_APPROVAL") == "True"
    expected_orders = "True" if allow_orders == "true" else "False"
    assert _env_value(written, "MCP_OAUTH_WRITE_SCOPE_ENABLED") == expected_orders
    assert len(changed) == (6 if allow_orders == "true" else 4)
