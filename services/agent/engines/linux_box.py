"""Linux Landlock and seccomp: a process that opens, runs and connects only where it is let in.

A program that must not read outside its own folders restricts itself just
before it runs that program (:func:`confine`), and everything it then starts
inherits the restriction:

- Landlock (kernel 5.13+) refuses every file access outside the folders and
  files given, by right: read, run, write. From ABI 4 (kernel 6.7) it also
  refuses a TCP connect or bind to any port not given; from ABI 6 (kernel
  6.12) it refuses signals to processes outside the restriction and abstract
  unix sockets.
- A seccomp filter refuses creating a unix socket (``socket(AF_UNIX)``: Landlock
  does not stop a connect to a socket file such as ``docker.sock`` or the SSH
  agent's), io_uring (which reaches sockets and files around both), and
  ``ptrace`` and ``process_vm_readv`` / ``writev``.

Known limits: UDP is not limited (DNS needs it), and before ABI 6 a signal can
still reach the same user's other processes.

Everything here exists on Linux only; elsewhere it raises ``OSError``.
"""

from __future__ import annotations

import ctypes
import errno
import os
import platform
import struct
import sys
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
_PR_SET_SECCOMP = 22
_SECCOMP_MODE_FILTER = 2
_O_PATH = 0o10000000


@dataclass(frozen=True)
class Arch:
    audit: int
    socket: int
    denied: tuple[int, ...]
    x32: bool = False


#: io_uring_setup, enter and register are 425 to 427 on both; then ptrace,
#: process_vm_readv and process_vm_writev.
ARCHES = {
    "x86_64": Arch(0xC000003E, 41, (425, 426, 427, 101, 310, 311), x32=True),
    "aarch64": Arch(0xC00000B7, 198, (425, 426, 427, 117, 270, 271)),
}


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
            fd = os.open(path, _O_PATH | os.O_CLOEXEC)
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
    except OSError as exc:
        raise Unconfinable("landlock", exc.strerror or "") from exc
    finally:
        os.close(ruleset)


def seccomp_program(arch: Arch) -> bytes:
    """The filter: every socket but TCP over IPv4 or IPv6 (unix, UDP, raw,
    netlink, packet, vsock and the rest), io_uring, ptrace and process_vm_*
    refused with EPERM, any other architecture killed, everything else allowed.
    ``socketpair`` stays allowed: Node.js and Python talk to their own child
    processes through it, and it reaches no one else."""
    ld, jeq, jge, ret, mask = 0x20, 0x15, 0x35, 0x06, 0x54
    allow, kill, refuse = 0x7FFF0000, 0x80000000, 0x00050000 | errno.EPERM
    code: list[tuple[int, int, int, int]] = [
        (ld, 0, 0, 4),
        (jeq, 1, 0, arch.audit),
        (ret, 0, 0, kill),
        (ld, 0, 0, 0),
    ]
    if arch.x32:
        code += [(jge, 0, 1, 0x40000000), (ret, 0, 0, kill)]
    for number in arch.denied:
        code += [(jeq, 0, 1, number), (ret, 0, 0, refuse)]
    af_inet, af_inet6, sock_stream, sock_type_mask, ipproto_tcp = 2, 10, 1, 0xF, 6
    code += [
        (jeq, 0, 10, arch.socket),
        (ld, 0, 0, 16),
        (jeq, 1, 0, af_inet),
        (jeq, 0, 6, af_inet6),
        (ld, 0, 0, 24),
        (mask, 0, 0, sock_type_mask),
        (jeq, 0, 3, sock_stream),
        (ld, 0, 0, 32),
        (jeq, 2, 0, 0),
        (jeq, 1, 0, ipproto_tcp),
        (ret, 0, 0, refuse),
        (ret, 0, 0, allow),
    ]
    return b"".join(struct.pack("<HBBI", op, jt, jf, k) for op, jt, jf, k in code)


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
    _landlock(rules, abi)
    _seccomp()
    return abi
