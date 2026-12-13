"""How this copy of OpenAlgo was installed, read from the machine it runs on.

The steps to update differ by install: a container is restarted on a new image,
a git checkout pulls and migrates, a downloaded copy is replaced by the new
download. OpenAlgo Desktop is not one of these: it does not run this server
(its engine is a program of its own) and it updates itself in the app.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Literal

#: ``docker``: a container. ``termux``: Termux on Android. ``server``: a git
#: checkout that install/install.sh put on an Ubuntu server. ``git``: any other
#: git checkout. ``plain``: a copy without git, such as a downloaded archive.
InstallKind = Literal["docker", "termux", "server", "git", "plain"]

REPO_ROOT = Path(__file__).resolve().parent.parent

#: Where install/install.sh puts OpenAlgo, one folder per instance.
SERVER_ROOT = Path("/var/python")

#: The files Docker and Podman put at the root of every container they run.
CONTAINER_MARKERS = (Path("/.dockerenv"), Path("/run/.containerenv"))


def in_docker() -> bool:
    """Whether OpenAlgo runs inside a Docker container."""
    return os.path.exists("/.dockerenv")


def in_container() -> bool:
    """Whether OpenAlgo runs in a container: Docker, Podman, or a Kubernetes pod."""
    if os.getenv("KUBERNETES_SERVICE_HOST"):
        return True
    return any(marker.exists() for marker in CONTAINER_MARKERS)


def in_termux() -> bool:
    """Whether OpenAlgo runs in Termux on Android."""
    return bool(os.getenv("TERMUX_VERSION")) or os.path.isdir("/data/data/com.termux")


def install_kind(root: Path = REPO_ROOT, platform: str = sys.platform) -> InstallKind:
    """How the copy of OpenAlgo at ``root`` was installed, on ``platform`` (``sys.platform``).

    A container comes first: its image carries no ``.git``, and a clone built
    into an image is still updated as an image.
    """
    if in_container():
        return "docker"
    if in_termux():
        return "termux"
    if not (root / ".git").exists():
        return "plain"
    if platform.startswith("linux") and root.is_relative_to(SERVER_ROOT):
        return "server"
    return "git"
