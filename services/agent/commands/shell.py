"""The shell a command runs in, and the environment it gets.

Windows runs PowerShell 7 (``pwsh``) when it is on the PATH and Windows
PowerShell (``powershell.exe``) otherwise; macOS and Linux run ``bash`` when it
is on the PATH and ``/bin/sh`` otherwise.

SECURITY: a command's environment is built from :data:`PASSED_ENV` alone, so
nothing OpenAlgo was started with (its API keys, the pepper, broker keys, the
database URL) reaches it. Its home and temp folders are a folder of its own
that is removed when it ends.
"""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Mapping
from dataclasses import dataclass

IS_WINDOWS = sys.platform == "win32"

#: The variables a command keeps from OpenAlgo's environment: what a shell and
#: the programs it starts need to find themselves and the system, nothing more.
PASSED_ENV: tuple[str, ...] = (
    (
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "OS",
        "PROCESSOR_ARCHITECTURE",
        "NUMBER_OF_PROCESSORS",
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "PROGRAMDATA",
    )
    if IS_WINDOWS
    else ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "TZ")
)
#: The variables pointed at the command's own temporary folder.
HOME_ENV: tuple[str, ...] = ("HOME", "USERPROFILE") if IS_WINDOWS else ("HOME",)
TEMP_ENV: tuple[str, ...] = ("TEMP", "TMP") if IS_WINDOWS else ("TMPDIR", "TEMP", "TMP")
OWN_FOLDER_ENV: tuple[str, ...] = (*HOME_ENV, *TEMP_ENV)
#: The bot's own home inside its work folder, kept between commands, so git's
#: settings, ``pip install --user`` and a tool's sign-in last.
HOME_FOLDER = ".home"
MARKER_ENV = "OPENALGO_COMMAND_RUN"

#: Run before the command in PowerShell: UTF-8 output for the pipe OpenAlgo
#: reads, and no progress records, which PowerShell 5.1 writes to a redirected
#: stream as CLIXML.
POWERSHELL_PRELUDE = (
    "$ProgressPreference='SilentlyContinue'; "
    "$OutputEncoding=[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false); "
)


@dataclass(frozen=True)
class Shell:
    """A shell program and how it is named on the setting page.

    Attributes:
        program: The executable to start.
        name: ``pwsh``, ``powershell``, ``bash`` or ``sh``.
    """

    program: str
    name: str


def find() -> Shell:
    """The shell commands run in on this computer."""
    if IS_WINDOWS:
        pwsh = shutil.which("pwsh")
        if pwsh is not None:
            return Shell(pwsh, "pwsh")
        windows = os.environ.get("SYSTEMROOT", r"C:\Windows")
        bundled = os.path.join(windows, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
        return Shell(bundled if os.path.isfile(bundled) else "powershell.exe", "powershell")
    bash = shutil.which("bash")
    if bash is not None:
        return Shell(bash, "bash")
    return Shell("/bin/sh", "sh")


def line(shell: Shell, command: str) -> list[str]:
    """The argument list that runs ``command`` in ``shell``.

    PowerShell gets the command through ``-Command`` rather than
    ``-EncodedCommand``, which makes PowerShell 5.1 write every error as CLIXML,
    or ``-File``, which a group policy's execution policy can refuse.
    """
    if shell.name in ("pwsh", "powershell"):
        return [
            shell.program,
            "-NoLogo",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            POWERSHELL_PRELUDE + command,
        ]
    return [shell.program, "-c", command]


def environment(
    home: str, temp: str, marker: str, source: Mapping[str, str] | None = None
) -> dict[str, str]:
    """A command's whole environment: :data:`PASSED_ENV` from ``source``, the bot's home,
    the run's own temporary folder, and its marker."""
    given = os.environ if source is None else source
    upper = {name.upper(): value for name, value in given.items()} if IS_WINDOWS else dict(given)
    env = {name: upper[name] for name in PASSED_ENV if name in upper}
    env.update(dict.fromkeys(HOME_ENV, home))
    env.update(dict.fromkeys(TEMP_ENV, temp))
    env[MARKER_ENV] = marker
    return env
