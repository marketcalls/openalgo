"""Linux Landlock and seccomp: a process that opens, runs and connects only where it is let in.

A program that must not read outside its own folders restricts itself just
before it runs that program (:func:`confine`), and everything it then starts
inherits the restriction:

- Landlock (kernel 5.13+) refuses every file access outside the folders and
  files given, by right: read, run, write. From ABI 4 (kernel 6.7) it also
  refuses a TCP connect or bind to any port not given; from ABI 6 (kernel
  6.12) it refuses signals to processes outside the restriction and abstract
  unix sockets.
- A seccomp filter (:func:`seccomp_program`) lets only TCP sockets be made
  (Landlock does not stop a connect to a socket file such as ``docker.sock``
  or the SSH agent's) and refuses TCP Fast Open (which connects around
  Landlock's port check), io_uring (which reaches sockets and files around
  both), and ``ptrace`` and ``process_vm_readv`` / ``writev``.

Known limit: before ABI 6 a signal can still reach the same user's other
processes.

Everything here exists on Linux only; elsewhere it raises ``OSError``.
"""

from __future__ import annotations

import ctypes
import errno
import os
import platform
import signal
import struct
import sys
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

#: The lowest Landlock ABI that limits TCP; below it the boundary is refused.
MIN_ABI = 4

_CREATE_RULESET, _ADD_RULE, _RESTRICT_SELF = 444, 445, 446
_RULESET_VERSION = 1
_RULE_PATH_BENEATH, _RULE_NET_PORT = 1, 2

EXECUTE = 1 << 0
WRITE_FILE = 1 << 1
READ_FILE = 1 << 2
READ_DIR = 1 << 3
REMOVE_DIR = 1 << 4
REMOVE_FILE = 1 << 5
MAKE_CHAR = 1 << 6
MAKE_DIR = 1 << 7
MAKE_REG = 1 << 8
MAKE_SOCK = 1 << 9
MAKE_FIFO = 1 << 10
MAKE_BLOCK = 1 << 11
MAKE_SYM = 1 << 12
REFER = 1 << 13
TRUNCATE = 1 << 14
IOCTL_DEV = 1 << 15
_FILE_RIGHTS = EXECUTE | WRITE_FILE | READ_FILE | TRUNCATE | IOCTL_DEV

READ = READ_FILE | READ_DIR
#: For one program file: the kernel opens it to run it.
RUN = READ_FILE | EXECUTE
#: Everything in a working folder but running what was written and making
#: sockets or device files.
MODIFY = (
    READ
    | WRITE_FILE
    | REMOVE_DIR
    | REMOVE_FILE
    | MAKE_DIR
    | MAKE_REG
    | MAKE_FIFO
    | MAKE_SYM
    | REFER
    | TRUNCATE
)
DEVICE = READ_FILE | WRITE_FILE | TRUNCATE | IOCTL_DEV

_BIND_TCP, _CONNECT_TCP = 1, 2
_SCOPE_ABSTRACT_UNIX, _SCOPE_SIGNAL = 1, 2

_PR_SET_NO_NEW_PRIVS = 38
_PR_SET_PDEATHSIG = 1
_PR_SET_CHILD_SUBREAPER = 36
_PR_CAPBSET_DROP = 24
_PR_CAP_AMBIENT = 47
_PR_CAP_AMBIENT_CLEAR_ALL = 4
_CAPABILITY_V3 = 0x20080522
_CAP_SETPCAP = 8
_PR_SET_SECCOMP = 22
_SECCOMP_MODE_FILTER = 2
_O_PATH = 0o10000000


@dataclass(frozen=True)
class Arch:
    audit: int
    calls: dict[str, int]
    x32: bool = False


ARCHES = {
    "x86_64": Arch(
        0xC000003E,
        {
            "socket": 41,
            "socketpair": 53,
            "sendto": 44,
            "sendmsg": 46,
            "sendmmsg": 307,
            "setsockopt": 54,
            "io_uring_setup": 425,
            "io_uring_enter": 426,
            "io_uring_register": 427,
            "ptrace": 101,
            "process_vm_readv": 310,
            "process_vm_writev": 311,
            "chmod": 90,
            "fchmod": 91,
            "fchmodat": 268,
            "fchmodat2": 452,
            "chown": 92,
            "fchown": 93,
            "lchown": 94,
            "fchownat": 260,
            "setxattr": 188,
            "lsetxattr": 189,
            "fsetxattr": 190,
            "setxattrat": 463,
            "removexattr": 197,
            "lremovexattr": 198,
            "fremovexattr": 199,
            "removexattrat": 466,
            "utime": 132,
            "utimes": 235,
            "futimesat": 261,
            "utimensat": 280,
            "file_setattr": 469,
            "setsid": 112,
            "setpgid": 109,
            "prlimit64": 302,
            "setpriority": 141,
            "ioprio_set": 251,
            "sched_setaffinity": 203,
            "sched_setscheduler": 144,
            "sched_setparam": 142,
            "sched_setattr": 314,
        },
        x32=True,
    ),
    "aarch64": Arch(
        0xC00000B7,
        {
            "socket": 198,
            "socketpair": 199,
            "sendto": 206,
            "sendmsg": 211,
            "sendmmsg": 269,
            "setsockopt": 208,
            "io_uring_setup": 425,
            "io_uring_enter": 426,
            "io_uring_register": 427,
            "ptrace": 117,
            "process_vm_readv": 270,
            "process_vm_writev": 271,
            "fchmod": 52,
            "fchmodat": 53,
            "fchmodat2": 452,
            "fchown": 55,
            "fchownat": 54,
            "setxattr": 5,
            "lsetxattr": 6,
            "fsetxattr": 7,
            "setxattrat": 463,
            "removexattr": 14,
            "lremovexattr": 15,
            "fremovexattr": 16,
            "removexattrat": 466,
            "utimensat": 88,
            "file_setattr": 469,
            "setsid": 157,
            "setpgid": 154,
            "prlimit64": 261,
            "setpriority": 140,
            "ioprio_set": 30,
            "sched_setaffinity": 122,
            "sched_setscheduler": 119,
            "sched_setparam": 118,
            "sched_setattr": 274,
        },
    ),
}
#: Refused whatever their arguments, where the architecture has them. Landlock
#: has no right for a file's mode, owner, flags, extended attributes or times,
#: so without this the engine could change them on any file it may only read,
#: or name: OpenAlgo's database and .env among them. ``setsid`` and ``setpgid``
#: keep every process of the turn in the launcher's child's group, which the
#: launcher kills in one step.
REFUSED = (
    "io_uring_setup",
    "io_uring_enter",
    "io_uring_register",
    "ptrace",
    "process_vm_readv",
    "process_vm_writev",
    "chmod",
    "fchmod",
    "fchmodat",
    "fchmodat2",
    "chown",
    "fchown",
    "lchown",
    "fchownat",
    "setxattr",
    "lsetxattr",
    "fsetxattr",
    "setxattrat",
    "removexattr",
    "lremovexattr",
    "fremovexattr",
    "removexattrat",
    "utime",
    "utimes",
    "futimesat",
    "utimensat",
    "file_setattr",
    "setsid",
    "setpgid",
)
#: Refused for any process but the caller's own (process id 0): the engine
#: cannot pin OpenAlgo to one CPU, put it in the idle class or change its limits.
OWN_PROCESS_ONLY = (
    "prlimit64",
    "sched_setaffinity",
    "sched_setscheduler",
    "sched_setparam",
    "sched_setattr",
)


@dataclass
class Rules:
    """What a confined process may still do."""

    paths: dict[str, int] = field(default_factory=dict)
    bind: set[int] = field(default_factory=set)
    connect: set[int] = field(default_factory=set)

    def allow(self, path: str | Path, rights: int) -> None:
        """Let ``rights`` in at ``path``, and at its real path when that is elsewhere."""
        for each in {os.path.abspath(path), os.path.realpath(path)}:
            if os.path.exists(each):
                self.paths[each] = self.paths.get(each, 0) | rights

    def allow_all(self, paths: Iterable[str | Path], rights: int) -> None:
        for path in paths:
            self.allow(path, rights)


class Unconfinable(OSError):
    """The kernel cannot confine this process as asked; ``what`` says which part."""

    def __init__(self, what: str, detail: str = "") -> None:
        super().__init__(errno.ENOSYS, f"{what}: {detail}" if detail else what)
        self.what = what


def _libc() -> ctypes.CDLL:
    libc = ctypes.CDLL(None, use_errno=True)
    libc.syscall.restype = ctypes.c_long
    return libc


def _syscall(number: int, *args: object) -> int:
    result = _libc().syscall(ctypes.c_long(number), *args)
    if result < 0:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    return int(result)


def interpreter(program: str | Path) -> str | None:
    """The ELF program interpreter (``ld.so``) ``program`` names, which the kernel
    runs with it and Landlock therefore must let run; None for none."""
    try:
        with open(program, "rb") as handle:
            head = handle.read(64)
            if head[:4] != b"\x7fELF" or head[4] != 2 or head[5] != 1:
                return None
            (phoff,) = struct.unpack_from("<Q", head, 32)
            phentsize, phnum = struct.unpack_from("<HH", head, 54)
            handle.seek(phoff)
            table = handle.read(phentsize * phnum)
            for index in range(phnum):
                kind, _flags, offset, _vaddr, _paddr, size = struct.unpack_from(
                    "<IIQQQQ", table, index * phentsize
                )
                if kind == 3:
                    handle.seek(offset)
                    return handle.read(size).rstrip(b"\0").decode()
    except (OSError, struct.error, UnicodeDecodeError):
        return None
    return None


def landlock_abi() -> int:
    """The kernel's Landlock ABI version; 0 when it has none or it is off."""
    if sys.platform != "linux":
        return 0
    try:
        return _syscall(
            _CREATE_RULESET, None, ctypes.c_size_t(0), ctypes.c_uint32(_RULESET_VERSION)
        )
    except OSError:
        return 0


def _fs_rights(abi: int) -> int:
    rights = (1 << 13) - 1
    if abi >= 2:
        rights |= REFER
    if abi >= 3:
        rights |= TRUNCATE
    if abi >= 5:
        rights |= IOCTL_DEV
    return rights


def _landlock(rules: Rules, abi: int) -> None:
    if sys.platform != "linux":
        raise Unconfinable("platform")
    handled = _fs_rights(abi)
    scoped = _SCOPE_ABSTRACT_UNIX | _SCOPE_SIGNAL if abi >= 6 else 0
    attr = struct.pack("<QQQ", handled, _BIND_TCP | _CONNECT_TCP, scoped)
    size = 24 if abi >= 6 else 16
    buffer = ctypes.create_string_buffer(attr[:size], size)
    try:
        ruleset = _syscall(_CREATE_RULESET, buffer, ctypes.c_size_t(size), ctypes.c_uint32(0))
    except OSError as exc:
        raise Unconfinable("landlock", exc.strerror or "") from exc
    try:
        for path, rights in sorted(rules.paths.items()):
            try:
                fd = os.open(path, _O_PATH | os.O_CLOEXEC)
            except PermissionError as exc:
                raise Unconfinable("unreadable", path) from exc
            try:
                allowed = rights & handled
                if not os.path.isdir(path):
                    allowed &= _FILE_RIGHTS
                rule = ctypes.create_string_buffer(struct.pack("<Qi", allowed, fd), 12)
                _syscall(
                    _ADD_RULE,
                    ctypes.c_int(ruleset),
                    ctypes.c_int(_RULE_PATH_BENEATH),
                    rule,
                    ctypes.c_uint32(0),
                )
            finally:
                os.close(fd)
        for port, access in [
            *((p, _BIND_TCP) for p in rules.bind),
            *((p, _CONNECT_TCP) for p in rules.connect),
        ]:
            rule = ctypes.create_string_buffer(struct.pack("<QQ", access, port), 16)
            _syscall(
                _ADD_RULE,
                ctypes.c_int(ruleset),
                ctypes.c_int(_RULE_NET_PORT),
                rule,
                ctypes.c_uint32(0),
            )
        _syscall(_RESTRICT_SELF, ctypes.c_int(ruleset), ctypes.c_uint32(0))
    except Unconfinable:
        raise
    except OSError as exc:
        raise Unconfinable("landlock", exc.strerror or "") from exc
    finally:
        os.close(ruleset)


_LD, _JEQ, _JGE, _JSET, _RET, _AND = 0x20, 0x15, 0x35, 0x45, 0x06, 0x54
_ALLOW, _KILL, _REFUSE = 0x7FFF0000, 0x80000000, 0x00050000 | errno.EPERM
_PASS, _REFUSED = "pass", "refuse"
AF_INET, AF_INET6, AF_UNIX, SOCK_STREAM, IPPROTO_TCP = 2, 10, 1, 1, 6
MSG_FASTOPEN, TCP_FASTOPEN_CONNECT, TCP_ULP = 0x20000000, 30, 31
PRIO_PROCESS = 0

Step = tuple[int, int | str, int | str, int]


def _arg(index: int) -> int:
    return 16 + 8 * index


def _when(number: int, test: list[Step]) -> list[tuple[int, int, int, int]]:
    """Refuse system call ``number`` when ``test`` runs to its end; a jump to
    ``_PASS`` lets the call through, one to ``_REFUSED`` refuses it."""
    body = [*test, (_RET, 0, 0, _REFUSE)]
    refuse_at, pass_at = len(body) - 1, len(body)

    def offset(at: int, to: int | str) -> int:
        if isinstance(to, int):
            return to
        return (pass_at if to == _PASS else refuse_at) - at - 1

    return [
        (_LD, 0, 0, 0),
        (_JEQ, 0, len(body), number),
        *((op, offset(at, jt), offset(at, jf), k) for at, (op, jt, jf, k) in enumerate(body)),
    ]


def _not_zero(index: int) -> list[Step]:
    """Refuse unless argument ``index``, a process id, is 0: this process."""
    return [(_LD, 0, 0, _arg(index)), (_JEQ, _PASS, 0, 0)]


def _flag_set(index: int, flag: int) -> list[Step]:
    return [(_LD, 0, 0, _arg(index)), (_JSET, 0, _PASS, flag)]


def seccomp_program(arch: Arch) -> bytes:
    """The filter, answering EPERM to:

    - every socket but TCP over IPv4 or IPv6 (unix, UDP, raw, netlink, packet,
      vsock, MPTCP and the rest), and every ``socketpair`` but a unix stream;
    - a send with ``MSG_FASTOPEN`` and the ``TCP_FASTOPEN_CONNECT`` option: Fast
      Open connects without the ``connect`` hook that Landlock checks ports in,
      a kernel bug fixed upstream for 7.2 and only in some stable kernels;
    - the ``TCP_ULP`` option: with the kernel's smc module loaded it turns a TCP
      socket into one whose connect Landlock (6.12.20 to 6.19) does not check;
    - io_uring, ``ptrace`` and ``process_vm_*``;
    - changing a file's mode, owner, flags, extended attributes or times, and
      leaving the process group (:data:`REFUSED`);
    - :data:`OWN_PROCESS_ONLY`, ``setpriority`` and ``ioprio_set`` on any process
      but this one (process id 0), so the engine cannot slow or end OpenAlgo.

    Any other architecture is killed; everything else is allowed."""
    calls = arch.calls
    code: list[tuple[int, int, int, int]] = [
        (_LD, 0, 0, 4),
        (_JEQ, 1, 0, arch.audit),
        (_RET, 0, 0, _KILL),
        (_LD, 0, 0, 0),
    ]
    if arch.x32:
        code += [(_JGE, 0, 1, 0x40000000), (_RET, 0, 0, _KILL)]
    for name in REFUSED:
        if name in calls:
            code += _when(calls[name], [])
    for name in OWN_PROCESS_ONLY:
        code += _when(calls[name], _not_zero(0))
    code += _when(
        calls["setpriority"],
        [(_LD, 0, 0, _arg(0)), (_JEQ, 0, _REFUSED, PRIO_PROCESS), *_not_zero(1)],
    )
    code += _when(calls["ioprio_set"], _not_zero(1))
    code += _when(
        calls["socket"],
        [
            (_LD, 0, 0, _arg(0)),
            (_JEQ, 1, 0, AF_INET),
            (_JEQ, 0, _REFUSED, AF_INET6),
            (_LD, 0, 0, _arg(1)),
            (_AND, 0, 0, 0xF),
            (_JEQ, 0, _REFUSED, SOCK_STREAM),
            (_LD, 0, 0, _arg(2)),
            (_JEQ, _PASS, 0, 0),
            (_JEQ, _PASS, _REFUSED, IPPROTO_TCP),
        ],
    )
    code += _when(
        calls["socketpair"],
        [
            (_LD, 0, 0, _arg(0)),
            (_JEQ, 0, _REFUSED, AF_UNIX),
            (_LD, 0, 0, _arg(1)),
            (_AND, 0, 0, 0xF),
            (_JEQ, _PASS, _REFUSED, SOCK_STREAM),
        ],
    )
    code += _when(calls["sendto"], _flag_set(3, MSG_FASTOPEN))
    code += _when(calls["sendmmsg"], _flag_set(3, MSG_FASTOPEN))
    code += _when(calls["sendmsg"], _flag_set(2, MSG_FASTOPEN))
    code += _when(
        calls["setsockopt"],
        [
            (_LD, 0, 0, _arg(1)),
            (_JEQ, 0, _PASS, IPPROTO_TCP),
            (_LD, 0, 0, _arg(2)),
            (_JEQ, _REFUSED, 0, TCP_FASTOPEN_CONNECT),
            (_JEQ, 0, _PASS, TCP_ULP),
        ],
    )
    code.append((_RET, 0, 0, _ALLOW))
    return b"".join(struct.pack("<HBBI", op, jt, jf, k) for op, jt, jf, k in code)


def _capget() -> tuple[int, int]:
    """This process's effective and permitted capability sets, from ``capget``,
    which reads no file and so answers inside the box too."""
    if sys.platform != "linux":
        raise Unconfinable("platform")
    header = (ctypes.c_uint32 * 2)(_CAPABILITY_V3, 0)
    data = (ctypes.c_uint32 * 6)()
    if _libc().capget(header, data) != 0:
        raise Unconfinable("capabilities", os.strerror(ctypes.get_errno()))
    return data[0] | data[3] << 32, data[1] | data[4] << 32


def capabilities() -> int:
    """This process's effective capability set."""
    return _capget()[0]


def adopt_orphans() -> None:
    """Make this process the parent of every process below it whose own parent
    ends, so that none leaves the turn by starting a session of its own."""
    if sys.platform != "linux":
        raise Unconfinable("platform")
    if _libc().prctl(_PR_SET_CHILD_SUBREAPER, 1, 0, 0, 0) != 0:
        raise Unconfinable("prctl", os.strerror(ctypes.get_errno()))


def _parents() -> dict[int, int]:
    found: dict[int, int] = {}
    for entry in os.listdir("/proc"):
        if not entry.isdigit():
            continue
        try:
            stat = Path("/proc", entry, "stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        found[int(entry)] = int(stat.rsplit(")", 1)[1].split()[1])
    return found


def descendants(pid: int) -> set[int]:
    """Every process below ``pid``, read from ``/proc``."""
    parents = _parents()
    below: set[int] = set()
    frontier = [pid]
    while frontier:
        parent = frontier.pop()
        for child, its_parent in parents.items():
            if its_parent == parent and child not in below:
                below.add(child)
                frontier.append(child)
    return below


def end_descendants(timeout: float = 5.0) -> bool:
    """Kill every process below this one and reap those that come back to it
    (:func:`adopt_orphans`); False if some still ran after ``timeout``."""
    if sys.platform != "linux":
        return True
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        below = descendants(os.getpid())
        if not below:
            return True
        for pid in below:
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                continue
        while True:
            try:
                pid, _status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                break
            if pid == 0:
                time.sleep(0.01)
                break
    return not descendants(os.getpid())


def _drop_capabilities() -> None:
    """Leave this process, and everything it runs, with no capability: none
    effective, permitted or inheritable, no ambient ones, and an empty bounding
    set, so that even root gets none back at ``exec``."""
    if sys.platform != "linux":
        raise Unconfinable("platform")
    effective, permitted = _capget()
    if effective == 0 and permitted == 0 and os.geteuid() != 0:
        return
    libc = _libc()
    if effective & (1 << _CAP_SETPCAP):
        with open("/proc/sys/kernel/cap_last_cap", encoding="ascii") as last:
            top = int(last.read())
        for cap in range(top + 1):
            if libc.prctl(_PR_CAPBSET_DROP, cap, 0, 0, 0) != 0:
                raise Unconfinable("capabilities", os.strerror(ctypes.get_errno()))
    if libc.prctl(_PR_CAP_AMBIENT, _PR_CAP_AMBIENT_CLEAR_ALL, 0, 0, 0) != 0:
        raise Unconfinable("capabilities", os.strerror(ctypes.get_errno()))
    header = (ctypes.c_uint32 * 2)(_CAPABILITY_V3, 0)
    data = (ctypes.c_uint32 * 6)()
    if libc.capset(header, data) != 0:
        raise Unconfinable("capabilities", os.strerror(ctypes.get_errno()))
    if _capget() != (0, 0):
        raise Unconfinable("capabilities", "still held after capset")


def _seccomp() -> None:
    arch = ARCHES.get(platform.machine())
    if arch is None:
        raise Unconfinable("seccomp", f"no filter for {platform.machine()}")
    program = seccomp_program(arch)
    filters = ctypes.create_string_buffer(program, len(program))
    fprog = struct.pack("<HxxxxxxQ", len(program) // 8, ctypes.addressof(filters))
    prog = ctypes.create_string_buffer(fprog, len(fprog))
    libc = _libc()
    if libc.prctl(_PR_SET_SECCOMP, _SECCOMP_MODE_FILTER, prog, 0, 0) != 0:
        raise Unconfinable("seccomp", os.strerror(ctypes.get_errno()))


def confine(rules: Rules) -> int:
    """Restrict this process, and all it starts, to ``rules``; returns the
    Landlock ABI used. Call it in the child just before ``exec``.

    Raises:
        Unconfinable: no Landlock, an ABI below :data:`MIN_ABI`, or a filter
            the kernel refused. Nothing is half applied that the caller then
            runs: the caller must not exec after this raises.
    """
    if sys.platform != "linux":
        raise Unconfinable("platform")
    abi = landlock_abi()
    if abi < MIN_ABI:
        raise Unconfinable("kernel" if abi else "landlock", str(abi))
    libc = _libc()
    if (
        libc.prctl(_PR_SET_PDEATHSIG, 9, 0, 0, 0) != 0
        or libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0
    ):
        raise Unconfinable("prctl", os.strerror(ctypes.get_errno()))
    _drop_capabilities()
    _landlock(rules, abi)
    _seccomp()
    return abi
