"""Docker keeps the engines a trader installs in the container, and their sign-ins.

``docker-compose.yaml`` and the compose file ``install/install-docker.sh``
writes keep appuser's home on a named volume, so Claude Code, Codex, Grok Build,
OpenCode and Antigravity, installed there with their own installers, outlive an
image update. The installer asks before installing them, runs only the vendors'
installers, and leaves every sign-in to the trader; its backup never copies
that home.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

from services.agent.engines import discovery, procs
from services.agent.engines.discovery import CommandContext, install_command, sign_in_command
from services.agent.engines.spec import get_spec

ROOT = Path(__file__).resolve().parents[1]
HOME = "/home/appuser"
DOCKER = CommandContext("linux", home=HOME, container=discovery.DOCKER_CONTAINER)
QUESTION = (
    "Install Claude Code, Codex, Grok Build, OpenCode and Antigravity in the container for "
    "the Agent's engines? You sign in to each yourself. [y/N]: "
)
ENGINES = ("claude_code", "codex", "grok", "opencode", "antigravity")
PROGRAMS = {
    "claude_code": f"{HOME}/.local/bin/claude",
    "codex": f"{HOME}/.local/bin/codex",
    "grok": f"{HOME}/.grok/bin/grok",
    "opencode": f"{HOME}/.opencode/bin/opencode",
    "antigravity": f"{HOME}/.local/bin/agy",
}
#: Whose sign-in depends on the release installed and on this install, so the
#: container prints it (``scripts/engine_sign_in_command.py``).
ASKED_IN_THE_CONTAINER = ("opencode",)
ASK = "sudo docker exec openalgo-web /app/.venv/bin/python /app/scripts/engine_sign_in_command.py"
#: A sign-in run in the engine's own home names that home, which a Windows server
#: does not name as the container's server does.
SHOWN = tuple(
    kind
    for kind in ENGINES
    if kind not in ASKED_IN_THE_CONTAINER
    and not (procs.IS_WINDOWS and get_spec(kind).private_home_kept)
)


@pytest.fixture
def as_appuser(monkeypatch):
    """The environment the server has in the image, where agy's home is named from."""
    monkeypatch.setenv("HOME", HOME)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)


def _installer() -> str:
    return (ROOT / "install" / "install-docker.sh").read_text(encoding="utf-8")


def _written_compose() -> dict:
    written = re.search(
        r"tee docker-compose\.yaml > /dev/null << EOF\n(.*?)^EOF$", _installer(), re.S | re.M
    )
    assert written is not None
    return yaml.safe_load(written.group(1))


def _composes() -> list[dict]:
    shipped = yaml.safe_load((ROOT / "docker-compose.yaml").read_text(encoding="utf-8"))
    return [shipped, _written_compose()]


def test_each_compose_keeps_appusers_home_on_the_volume_discovery_names() -> None:
    for compose in _composes():
        service = compose["services"]["openalgo"]

        assert service["container_name"] == discovery.DOCKER_CONTAINER
        assert f"{discovery.DOCKER_HOME_VOLUME}:{HOME}" in service["volumes"]
        assert discovery.DOCKER_HOME_VOLUME in compose["volumes"]


def test_every_other_starter_keeps_the_home_and_names_its_container() -> None:
    mounts = f"{discovery.DOCKER_HOME_VOLUME}:{HOME}"
    named = {
        "docker-build.sh": f"-e {discovery.CONTAINER_ENV}=${{CONTAINER_NAME}}",
        "install/docker-run.sh": f'-e "{discovery.CONTAINER_ENV}=$CONTAINER"',
        "install/docker-run.bat": f'-e "{discovery.CONTAINER_ENV}=%CONTAINER%"',
        "install/install-docker-multi-custom-ssl.sh": (
            f"- {discovery.CONTAINER_ENV}=${{PROJECT_NAME}}-web"
        ),
    }

    for name, sets_container in named.items():
        text = (ROOT / name).read_text(encoding="utf-8")
        assert mounts in text, name
        assert sets_container in text, name


def test_the_installer_asks_first_and_installs_as_agent_settings_says() -> None:
    script = _installer()
    asked = re.search(r"^ask_engines\(\) \{\n.*?^\}\n", script, re.S | re.M)
    installs = re.search(r"^install_engines\(\) \{\n.*?^\}\n", script, re.S | re.M)

    assert asked is not None and QUESTION in asked.group(0)
    assert 'ENGINES_WANTED="false"' in asked.group(0)
    assert re.search(r"(?m)^ask_engines$", script)
    assert re.search(
        r'(?m)^\s*if \[ "\$ENGINES_WANTED" = "true" \]; then\n\s*install_engines$', script
    )
    assert installs is not None
    for kind in ENGINES:
        command, _note = install_command(get_spec(kind), DOCKER)
        assert command is not None
        assert f"sudo {command.replace(' -it ', ' ')}" in installs.group(0)


@pytest.mark.usefixtures("as_appuser")
def test_the_installer_runs_no_sign_in_and_shows_the_one_agent_settings_does() -> None:
    script = _installer()
    run = [line for line in script.splitlines() if "docker exec" in line and "log " not in line]

    assert run, "the installer runs the engines' installers"
    assert not [line for line in run if re.search(r"\b(login|logout|auth)\b", line)]
    for kind in SHOWN:
        shown = sign_in_command(get_spec(kind), PROGRAMS[kind], DOCKER)
        assert shown is not None and f"sudo {shown}" in script, kind


def test_the_installer_prints_the_sign_in_the_container_reads_for_the_release_installed() -> None:
    script = _installer()
    steps = script[script.index('log "\\nNext Steps:"') :]

    for kind in ASKED_IN_THE_CONTAINER:
        asked = re.search(rf"^(\w+)=\$\({re.escape(ASK)} {kind} 2>/dev/null\)", script, re.M)
        assert asked is not None, kind
        assert re.search(rf'^\s*log ".*sudo \${asked.group(1)}" ', steps, re.M), kind
        assert script.index(asked.group(0)) < script.index('log "\\nNext Steps:"')
    assert (ROOT / "scripts" / "engine_sign_in_command.py").is_file()


@pytest.mark.usefixtures("as_appuser")
def test_the_readme_shows_each_engine_s_commands_as_agent_settings_does() -> None:
    readme = (ROOT / "install" / "Docker-install-readme.md").read_text(encoding="utf-8")

    for kind in ENGINES:
        spec = get_spec(kind)
        command, _note = install_command(spec, DOCKER)
        assert command is not None and command in readme, kind
    for kind in ("grok", "antigravity"):
        if kind not in SHOWN:
            continue
        shown = sign_in_command(get_spec(kind), PROGRAMS[kind], DOCKER)
        assert shown is not None and shown in readme, kind


def test_the_backup_never_copies_appusers_home() -> None:
    script = _installer()
    backup = re.search(
        r"openalgo-backup > /dev/null << 'EOFSCRIPT'\n(.*?)^EOFSCRIPT$", script, re.S | re.M
    )

    assert backup is not None
    assert "mount_for /app/db" in backup.group(1)
    assert HOME not in backup.group(1) and discovery.DOCKER_HOME_VOLUME not in backup.group(1)


def test_a_rerun_keeps_the_opencode_already_in_the_container() -> None:
    installs = re.search(r"^install_engines\(\) \{\n.*?^\}\n", _installer(), re.S | re.M)
    command, _note = install_command(get_spec("opencode"), DOCKER)
    assert installs is not None and command is not None
    guarded = re.search(
        r"\n\s*if sudo docker exec openalgo-web test -e "
        + re.escape(PROGRAMS["opencode"])
        + r"; then\n(?P<kept>.*?)\n\s*else\n(?P<installs>.*?)\n\s*fi\n",
        installs.group(0),
        re.S,
    )

    assert guarded is not None
    assert f"sudo {command.replace(' -it ', ' ')}" in guarded["installs"]
    assert "opencode.ai" not in guarded["kept"] and "log " in guarded["kept"]
    assert installs.group(0).count("opencode.ai/install") == 1


def test_opencode_installs_and_signs_in_inside_the_container() -> None:
    spec = get_spec("opencode")
    program = f"{HOME}/.opencode/bin/opencode"

    assert install_command(spec, DOCKER) == (
        "docker exec -it openalgo-web bash -c 'curl -fsSL https://opencode.ai/install | bash'",
        None,
    )
    assert sign_in_command(spec, program, DOCKER) == (
        f"docker exec -it openalgo-web {program} auth login"
    )
    assert "~/.opencode/bin" in spec.folders_for("linux")
