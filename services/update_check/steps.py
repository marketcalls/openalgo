"""How to update this install, step by step, as the upgrade guide gives it.

The steps follow the upgrade guide on the documentation site
(``UPGRADE_GUIDE``), shortened to what each kind of install runs. Each
command stands alone on its line, so it works the same in a Unix shell, in
Command Prompt and in Windows PowerShell.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass

from utils.install_kind import InstallKind

UPGRADE_GUIDE = "https://docs.openalgo.in/installation-guidelines/getting-started/upgrade"


@dataclass(frozen=True)
class UpdateStep:
    """One step: what to do, and the commands it runs, if any.

    Attributes:
        text: The step, in the trader's words.
        commands: The commands to run, in order, one per line.
    """

    text: str
    commands: tuple[str, ...] = ()


INSTALL_LABELS: dict[InstallKind, str] = {
    "docker": "Docker",
    "termux": "Termux",
    "server": "Ubuntu server (install.sh)",
    "git": "Git checkout",
    "plain": "Downloaded copy",
}

_RESTART = UpdateStep("Then stop OpenAlgo and start it again.", ("uv run app.py",))

_DOCKER = (
    UpdateStep(
        "Started with docker-run.sh: pull the new image, then restart OpenAlgo on it. "
        "On Windows, run docker-run.bat with the same two words.",
        ("./docker-run.sh pull", "./docker-run.sh restart"),
    ),
    UpdateStep(
        "Installed with install-docker.sh, or run from a clone with docker compose: pull "
        "the code, rebuild the image and start it, in the install folder (with sudo on a "
        "server).",
        ("git pull", "docker compose build --no-cache", "docker compose up -d"),
    ),
    UpdateStep(
        "Your .env, databases and strategies stay on their volumes, and the database "
        "migrations run as the container starts. On Podman or Kubernetes, pull the new "
        "marketcalls/openalgo image and restart the container or roll out the deployment."
    ),
)

_SERVER = (
    UpdateStep(
        "In the OpenAlgo folder, run the update script. It backs up your databases, pulls "
        "the code, updates the dependencies, runs the database migrations and restarts "
        "the service.",
        ("sudo bash install/update.sh",),
    ),
)

_UPDATE_SCRIPT_TEXT = (
    "In the OpenAlgo folder, run the update script. It backs up your databases, pulls the "
    "code, updates the dependencies and runs the database migrations."
)

_TERMUX = (
    UpdateStep(
        "In the OpenAlgo folder, back up your databases.",
        ("mkdir -p db/backup", "cp db/*.db db/backup/"),
    ),
    UpdateStep(
        "Pull the code, update the dependencies and run the database migrations.",
        ("git pull", "uv sync", "uv run upgrade/migrate_all.py"),
    ),
    _RESTART,
)

_PLAIN = (
    UpdateStep("Download the new release from its release page and unpack it into a new folder."),
    UpdateStep(
        "Copy your .env file and the db, strategies and keys folders from this install into "
        "the new folder."
    ),
    UpdateStep(
        "In the new folder, update the dependencies and run the database migrations.",
        ("uv sync", "uv run upgrade/migrate_all.py"),
    ),
    UpdateStep("Stop this OpenAlgo and start the new one.", ("uv run app.py",)),
)


def steps_for(kind: InstallKind, platform: str = sys.platform) -> tuple[UpdateStep, ...]:
    """The steps that update an install of ``kind`` on ``platform`` (``sys.platform``)."""
    if kind == "docker":
        return _DOCKER
    if kind == "server":
        return _SERVER
    if kind == "termux":
        return _TERMUX
    if kind == "plain":
        return _PLAIN
    script = "install\\update.bat" if platform == "win32" else "bash install/update.sh"
    return (UpdateStep(_UPDATE_SCRIPT_TEXT, (script,)), _RESTART)


def step_lines(steps: tuple[UpdateStep, ...]) -> tuple[str, ...]:
    """The steps as numbered lines of text, each with its commands, for a chat message."""
    lines = []
    for number, step in enumerate(steps, start=1):
        commands = "".join(f"\n    {command}" for command in step.commands)
        lines.append(f"{number}. {step.text}{commands}")
    return tuple(lines)
