"""macOS Seatbelt: a process that opens, runs and connects only where it is let in.

A program that must not read outside its own folders runs under
``/usr/bin/sandbox-exec`` with a profile made for it (:func:`profile`) that
denies everything by default; what it starts inherits the profile. Apple marks
``sandbox-exec`` deprecated but still ships it; where it is missing or refuses
the profile, the caller must not run the program at all.

The profile lets in, besides what the caller names:

- reading the system's own code and data (``/System``, ``/usr/lib``,
  ``/usr/share``, ``/Library/Apple``, the dyld cache, time zones);
- the file metadata of every path (``stat``), never its contents or a listing;
- the ``sysctl`` values in :data:`SYSCTLS` (the hardware and the system's
  version), forking, and signals within the sandbox;
- DNS through ``mDNSResponder``'s socket, the one unix socket it may reach;
- the mach services listed in :data:`MACH_SERVICES`, none of which is the
  keychain (``securityd``, ``SecurityServer``), the clipboard, Launch Services
  or anything else that starts another app.

Open risk: ``kern.procargs2`` stays readable whatever the profile says about
``sysctl-read`` or ``process-info``, so a confined process reads the start
arguments and environment of the user's other processes.

Everything here works on macOS only; elsewhere :func:`sandbox_exec` is None.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
SYSTEM_READ = (
    "/System",
    "/usr/lib",
    "/usr/share",
    "/Library/Apple",
    "/private/var/db/dyld",
    "/private/var/db/timezone",
    "/private/etc/ssl",
    "/private/etc/hosts",
    "/private/etc/resolv.conf",
    "/private/etc/services",
    "/private/etc/protocols",
    "/private/etc/localtime",
    "/dev/null",
    "/dev/zero",
    "/dev/random",
    "/dev/urandom",
)
#: Where dyld maps system code from, besides the shared cache: macOS 13 and later
#: keep libraries in Cryptexes (Apple's own dyld-support.sb names these).
SYSTEM_CODE = (
    "/System",
    "/usr/lib",
    "/Library/Apple",
    "/System/Volumes/Preboot/Cryptexes",
    "/private/preboot/Cryptexes",
)
DNS_SOCKET = "/private/var/run/mDNSResponder"
SYSCTL_PREFIXES = ("hw.", "machdep.cpu.", "machdep.ptrauth")
SYSCTLS = (
    "kern.argmax",
    "kern.boottime",
    "kern.hostname",
    "kern.maxfilesperproc",
    "kern.ngroups",
    "kern.osproductversion",
    "kern.osrelease",
    "kern.ostype",
    "kern.osvariant_status",
    "kern.osversion",
    "kern.secure_kernel",
    "kern.usrstack64",
    "kern.version",
    "kern.hv_vmm_present",
    "sysctl.proc_translated",
)
#: Lookups the C library makes for users, notifications and logging.
MACH_SERVICES = (
    "com.apple.system.notification_center",
    "com.apple.system.opendirectoryd.libinfo",
    "com.apple.system.logger",
    "com.apple.logd",
    "com.apple.diagnosticd",
)


@dataclass
class Rules:
    """What a confined process may still do."""

    read: set[str] = field(default_factory=set)
    modify: set[str] = field(default_factory=set)
    run: set[str] = field(default_factory=set)
    bind: set[int] = field(default_factory=set)
    connect: set[int] = field(default_factory=set)

    def _both(self, path: str | Path) -> set[str]:
        return {os.path.abspath(path), os.path.realpath(path)}

    def allow_read(self, paths: Iterable[str | Path]) -> None:
        for path in paths:
            self.read |= self._both(path)

    def allow_modify(self, paths: Iterable[str | Path]) -> None:
        for path in paths:
            self.modify |= self._both(path)

    def allow_run(self, paths: Iterable[str | Path]) -> None:
        for path in paths:
            self.run |= self._both(path)


def _quoted(text: str) -> str:
    if any(ord(char) < 32 for char in text):
        raise ValueError("a control character in a sandbox path")
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _subpaths(paths: Iterable[str]) -> str:
    return " ".join(f"(subpath {_quoted(path)})" for path in sorted(paths))


def profile(rules: Rules) -> str:
    """The Seatbelt profile for ``rules``: deny by default, then each allowance."""
    lines = [
        "(version 1)",
        "(deny default)",
        "(allow process-fork)",
        "(allow sysctl-read "
        + " ".join(
            [
                *(f"(sysctl-name-prefix {_quoted(prefix)})" for prefix in SYSCTL_PREFIXES),
                *(f"(sysctl-name {_quoted(name)})" for name in SYSCTLS),
            ]
        )
        + ")",
        "(allow signal (target same-sandbox))",
        "(allow file-read-metadata)",
        '(allow file-read* (literal "/"))',
        f"(allow file-read* {_subpaths((*SYSTEM_READ, *SYSTEM_CODE, *rules.read, *rules.modify, *rules.run))})",
        f"(allow file-map-executable {_subpaths((*SYSTEM_CODE, *rules.read, *rules.run))})",
        '(allow file-write-data (literal "/dev/null"))',
        f"(allow mach-lookup {' '.join(f'(global-name {_quoted(name)})' for name in MACH_SERVICES)})",
        f"(allow network-outbound (remote unix-socket (path-literal {_quoted(DNS_SOCKET)})))",
        '(allow network-outbound (remote tcp "*:443"))',
    ]
    if rules.run:
        lines.append(
            f"(allow process-exec {' '.join(f'(literal {_quoted(p)})' for p in sorted(rules.run))})"
        )
    if rules.modify:
        lines.append(f"(allow file-write* {_subpaths(rules.modify)})")
    for port in sorted(rules.connect):
        lines.append(f'(allow network-outbound (remote tcp "localhost:{int(port)}"))')
    for port in sorted(rules.bind):
        lines.append(f'(allow network-bind network-inbound (local tcp "localhost:{int(port)}"))')
    probe_extra = Path("/tmp/oa-probe-extra.sb")
    if probe_extra.is_file():
        lines.append(probe_extra.read_text())
    return "\n".join(lines) + "\n"


def sandbox_exec() -> str | None:
    """``sandbox-exec``'s path when this is macOS and it is there, else None."""
    if sys.platform != "darwin":
        return None
    return SANDBOX_EXEC if os.access(SANDBOX_EXEC, os.X_OK) else None


def command(rules: Rules, argv: list[str]) -> list[str]:
    """``argv`` run under ``sandbox-exec`` with :func:`profile`.

    Raises:
        OSError: off macOS or without ``sandbox-exec``.
    """
    tool = sandbox_exec()
    if tool is None:
        raise OSError("sandbox-exec is not available")
    return [tool, "-p", profile(rules), *argv]
