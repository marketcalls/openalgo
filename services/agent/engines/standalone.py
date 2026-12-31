# Partly ported from OpenMausBot (server/engine-standalone.ts, server/engine-install.ts, server/drivers/acp/opencode-release.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python, one program per engine taken from a pinned archive, kept in OpenAlgo's engines folder.
"""An engine program OpenAlgo installs for itself from a pinned release
(``EngineSpec.release``), for a machine with no copy of its own.

Security invariant: a program is downloaded over https from the release's
hosts alone, each redirect included. Its archive must have the pinned size and
sha256, and the one program taken from it the pinned sha256, before it is put
in place. The folder never vouches for itself: whenever discovery builds the
search path, it puts a program's folder there, after every other folder, only
when that program matches the pin of this release or of an earlier pinned one
on this platform, hashed again unless its size, change time and file id are
those last hashed. A copy the trader installs always comes first.

A release that is a package (``ReleaseAsset.unpack``, a Python wheel) is put in
place whole, inside its version's folder, and is never put on the search path:
its spec finds it itself. Every file of it is checked against the wheel's
pinned RECORD whenever it is looked for, not its program alone. The Docker
image holds none of them: inside Docker too, Install puts them in the home
volume.
"""

from __future__ import annotations

import base64
import csv
import functools
import hashlib
import io
import os
import platform as host
import shutil
import stat
import sys
import tarfile
import tempfile
import zipfile
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass
from glob import glob
from pathlib import Path, PurePosixPath
from typing import IO, Any
from urllib.parse import urljoin, urlsplit

import httpx

from services.agent.engines import procs
from services.agent.engines.spec import (
    EngineSpec,
    Release,
    ReleaseAsset,
    ReleaseExtras,
    ReleasePart,
    all_specs,
    get_spec,
)
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

CHUNK_BYTES = 1 << 20
CONNECT_TIMEOUT_S = 30.0
READ_TIMEOUT_S = 60.0
MAX_REDIRECTS = 5
CODESIGN = "/usr/bin/codesign"
CODESIGN_TIMEOUT_S = 120.0
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
#: The most an unpacked package may hold, against an archive that would fill the disk.
MAX_UNPACKED_BYTES = 1 << 30


class InstallRefused(Exception):
    """An install that did not finish, with the sentence for the trader."""

    def __init__(self, sentence: str) -> None:
        super().__init__(sentence)
        self.sentence = sentence


def release_platform(
    system: str | None = None, machine: str | None = None, musl: bool | None = None
) -> str:
    """This machine's key in ``Release.assets``: ``win32-x64``, ``win32-arm64``,
    ``darwin-x64``, ``darwin-arm64``, ``linux-x64``, ``linux-arm64``, and on a
    musl Linux (Alpine) ``linux-x64-musl`` or ``linux-arm64-musl``."""
    system = system or sys.platform
    word = (machine or host.machine()).lower()
    arch = "arm64" if word in ("arm64", "aarch64") else "x64"
    if system.startswith("linux"):
        if musl is None:
            musl = host.libc_ver()[0] != "glibc" and bool(glob("/lib/ld-musl-*"))
        return f"linux-{arch}-musl" if musl else f"linux-{arch}"
    return f"{'win32' if system == 'win32' else system}-{arch}"


def programs_root(source: Mapping[str, str] | None = None) -> Path:
    """Where OpenAlgo keeps the programs it installs for itself: ``programs`` in
    its engines folder on Windows, ``~/.local/state/openalgo/engines/programs``
    elsewhere, which outlives a cleared /tmp."""
    source = os.environ if source is None else source
    if procs.IS_WINDOWS:
        return procs.scratch_root_path(source) / "programs"
    return procs.user_home(source) / ".local" / "state" / "openalgo" / "engines" / "programs"


def program_name(spec: EngineSpec, platform_key: str) -> str:
    return spec.cli_names[0] + (".exe" if platform_key.startswith("win32") else "")


def program_path(spec: EngineSpec, version: str, source: Mapping[str, str] | None = None) -> Path:
    """Where ``spec``'s own program of ``version`` sits, checked or not."""
    asset = offered(spec)
    if asset is not None and asset.unpack:
        return programs_root(source) / spec.kind / version / asset.program
    folder = programs_root(source) / spec.kind / version / "bin"
    return folder / program_name(spec, release_platform())


def _roots(spec: EngineSpec, source: Mapping[str, str] | None) -> list[Path]:
    """Where ``spec``'s own copies may be."""
    return [programs_root(source)]


def offered(spec: EngineSpec) -> ReleaseAsset | None:
    """The archive of ``spec``'s pinned release for this machine, or None."""
    release = spec.release
    return None if release is None else release.assets.get(release_platform())


_digests: dict[Path, tuple[tuple[int, int, int, int], str]] = {}
_digests_lock = real_threading.Lock()


def _digest_of(path: Path) -> str | None:
    """The sha256 of the regular file at ``path``, read again only when its size,
    modification time, change time or file id changes; None for a link, a
    folder or no file."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    key = (info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_ino)
    with _digests_lock:
        known = _digests.get(path)
    if known is not None and known[0] == key:
        return known[1]
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            while chunk := handle.read(CHUNK_BYTES):
                digest.update(chunk)
    except OSError:
        return None
    with _digests_lock:
        _digests[path] = (key, digest.hexdigest())
    return digest.hexdigest()


def _record_digests(record: Path) -> dict[str, str] | None:
    """Each file a wheel's RECORD lists, by its path inside the wheel, with its
    sha256 in hex; None for a RECORD that cannot be read or names another hash."""
    try:
        text = record.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    listed: dict[str, str] = {}
    for row in csv.reader(io.StringIO(text)):
        if not row:
            continue
        if len(row) != 3:
            return None
        name, hashed, _size = row
        if not hashed:
            continue
        algorithm, _sep, encoded = hashed.partition("=")
        if algorithm != "sha256":
            return None
        try:
            listed[name] = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).hex()
        except ValueError:
            return None
    return listed


def _is_link(path: Path) -> bool:
    """A symbolic link, or on Windows any reparse point (a junction included)."""
    try:
        info = os.lstat(path)
    except OSError:
        return True
    reparse = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & reparse)


def package_intact(version: Path, asset: ReleaseAsset) -> bool:
    """Whether the package unpacked in ``version`` is the wheel's: its RECORD the
    pinned one, every file under ``asset.unpack`` listed there with that sha256,
    no listed file missing and no link anywhere. Files are hashed again only
    when their size, change time or file id changes."""
    if not asset.record or not asset.record_sha256:
        return False
    record = version.joinpath(*PurePosixPath(asset.record).parts)
    if _digest_of(record) != asset.record_sha256:
        return False
    listed = _record_digests(record)
    if listed is None:
        return False
    seen = 0
    for top in asset.unpack:
        base = version / top
        if _is_link(base):
            return False
        for folder, folders, files in os.walk(base):
            here = Path(folder)
            if any(_is_link(here / name) for name in folders):
                return False
            for name in files:
                path = here / name
                inside = path.relative_to(version).as_posix()
                if inside == asset.record:
                    continue
                want = listed.get(inside)
                if want is None or _digest_of(path) != want:
                    return False
                seen += 1
    return seen == len(listed)


def tree_digest(folder: Path) -> str | None:
    """The sha256 over every file under ``folder``, by its path below it and its
    own sha256, in path order; None when it holds a link or cannot be read."""
    if _is_link(folder) or not folder.is_dir():
        return None
    rows: list[str] = []
    for here, folders, files in os.walk(folder):
        place = Path(here)
        if any(_is_link(place / name) for name in folders):
            return None
        for name in files:
            path = place / name
            digest = _digest_of(path)
            if digest is None:
                return None
            rows.append(f"{path.relative_to(folder).as_posix()}\0{digest}\n")
    return hashlib.sha256("".join(sorted(rows)).encode()).hexdigest()


def extras_of(release: Release, platform_key: str | None = None) -> ReleaseExtras | None:
    return release.extras.get(platform_key or release_platform())


def extras_intact(release: Release, version: Path, platform_key: str | None = None) -> bool:
    """Whether ``version`` holds this platform's extras as pinned; true when it needs none."""
    extras = extras_of(release, platform_key)
    if extras is None:
        return True
    return tree_digest(version.joinpath(*PurePosixPath(extras.folder).parts)) == extras.tree_sha256


def download_size(release: Release, asset: ReleaseAsset) -> int:
    """All an install downloads for this platform, in bytes."""
    extras = extras_of(release)
    return asset.size + (sum(part.size for part in extras.parts) if extras else 0)


def run_codesign(args: list[str]) -> int | None:
    """``codesign``'s exit status for ``args``, None when it could not run. Real threads only."""
    try:
        cwd, _tmp = procs.probe_dirs()
    except procs.ScratchRootError:
        return None
    env = procs.child_env(None, "path_probe", search_path="/usr/bin", tmp_dir=None)
    answer = procs.run_probe(
        [CODESIGN, *args], env=env, cwd=cwd, timeout=CODESIGN_TIMEOUT_S, purpose="path_probe"
    )
    return None if answer.timed_out or answer.error else answer.returncode


def _signer_requirement(team: str) -> str:
    return " and ".join(
        (
            "=anchor apple generic",
            "certificate 1[field.1.2.840.113635.100.6.2.6] exists",
            "certificate leaf[field.1.2.840.113635.100.6.1.13] exists",
            f'certificate leaf[subject.OU] = "{team}"',
        )
    )


_signers: dict[tuple[int, int, int, int, int], bool] = {}
_signers_lock = real_threading.Lock()


def forget_signers() -> None:
    """Ask ``codesign`` again for every program, as at a start of OpenAlgo."""
    with _signers_lock:
        _signers.clear()


def _signed_by_maker(release: Release, platform_key: str, program: Path) -> bool:
    """Whether ``program`` may run on this platform: off macOS, or with no team
    pinned, always; on macOS only while ``codesign`` finds the pinned team's
    Developer ID on it, asked once per start of OpenAlgo for the same unchanged
    file, wherever it moved. A ``codesign`` that could not run refuses the
    program this time and is asked again at the next use."""
    team = release.mac_team_id
    if team is None or not platform_key.startswith("darwin-"):
        return True
    try:
        info = os.lstat(program)
    except OSError:
        return False
    key = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
    with _signers_lock:
        known = _signers.get(key)
    if known is not None:
        return known
    code = run_codesign(["--verify", "--strict", "-R", _signer_requirement(team), str(program)])
    if code is None:
        return False
    signed = code == 0
    with _signers_lock:
        _signers[key] = signed
    return signed


def _pinned(release: Release, platform_key: str) -> set[str]:
    asset = release.assets.get(platform_key)
    pinned = {asset.program_sha256} if asset is not None else set()
    return pinned | set(release.previous.get(platform_key, ()))


def _versions(folder: Path) -> list[Path]:
    def key(entry: Path) -> tuple[int, ...]:
        return tuple(int(part) if part.isdigit() else -1 for part in entry.name.split("."))

    try:
        found = [entry for entry in folder.iterdir() if entry.is_dir()]
    except OSError:
        return []
    return sorted(found, key=key, reverse=True)


def verified_program(spec: EngineSpec, source: Mapping[str, str] | None = None) -> Path | None:
    """``spec``'s own program, newest version first, that matches a pin of this
    platform, or None."""
    release = spec.release
    if release is None:
        return None
    platform_key = release_platform()
    pinned = _pinned(release, platform_key)
    asset = release.assets.get(platform_key)
    if asset is None and not spec.cli_names:
        return None
    inside = (
        PurePosixPath(asset.program).parts
        if asset is not None and asset.unpack
        else ("bin", program_name(spec, platform_key))
    )
    for root in _roots(spec, source):
        for version in _versions(root / spec.kind):
            program = version.joinpath(*inside)
            if asset is not None and asset.unpack:
                if version.name != release.version:
                    continue
                if (
                    _digest_of(program) != asset.program_sha256
                    or not package_intact(version, asset)
                    or not extras_intact(release, version, platform_key)
                ):
                    continue
            elif _digest_of(program) not in pinned:
                continue
            if _signed_by_maker(release, platform_key, program):
                return program
    return None


def verified_folders(
    specs: Iterable[EngineSpec] | None = None, source: Mapping[str, str] | None = None
) -> list[Path]:
    """The folder of each program OpenAlgo installed for itself that matches a
    pin, for the end of the search path."""
    out = []
    for spec in all_specs() if specs is None else specs:
        asset = offered(spec)
        if asset is not None and asset.unpack:
            continue
        try:
            program = verified_program(spec, source)
        except Exception:
            logger.exception(f"Looking for {spec.title}'s own program failed")
            continue
        if program is not None:
            out.append(program.parent)
    return out


def _allowed(url: str, hosts: Collection[str]) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and (parts.hostname or "").lower() in hosts


Progress = Callable[[int], None]


def _download(
    asset: ReleaseAsset | ReleasePart,
    hosts: Collection[str],
    into: IO[bytes],
    progress: Progress,
    client: httpx.Client,
) -> None:
    """Write ``asset``'s archive into ``into``, following redirects only to
    ``hosts``, and refuse it unless its size and sha256 are the pinned ones."""
    url = asset.url
    for _hop in range(MAX_REDIRECTS + 1):
        if not _allowed(url, hosts):
            raise InstallRefused(
                f"The download was sent to {urlsplit(url).hostname}, which OpenAlgo does not download from."
            )
        with client.stream("GET", url) as response:
            if response.status_code in _REDIRECTS:
                url = urljoin(url, response.headers.get("location", ""))
                continue
            if response.status_code != 200:
                raise InstallRefused(f"The download failed with HTTP {response.status_code}.")
            digest = hashlib.sha256()
            size = 0
            for chunk in response.iter_bytes(CHUNK_BYTES):
                size += len(chunk)
                if size > asset.size:
                    raise InstallRefused(
                        "The download was larger than the release OpenAlgo checked."
                    )
                digest.update(chunk)
                into.write(chunk)
                progress(size)
        if size != asset.size or digest.hexdigest() != asset.sha256:
            raise InstallRefused("The download did not match the release OpenAlgo checked.")
        return
    raise InstallRefused("The download was redirected too many times.")


def _copy_checked(source: IO[bytes], target: Path, sha256: str) -> None:
    digest = hashlib.sha256()
    with open(target, "xb") as out:
        while chunk := source.read(CHUNK_BYTES):
            digest.update(chunk)
            out.write(chunk)
    if digest.hexdigest() != sha256:
        raise InstallRefused("The program in the download did not match the one OpenAlgo checked.")


def _take_program(archive: Path, asset: ReleaseAsset, target: Path) -> None:
    """Copy the one member named ``asset.program`` out of ``archive`` into
    ``target`` and check it. No other member is read or written."""
    try:
        if asset.url.endswith(".zip"):
            with zipfile.ZipFile(archive) as zipped, zipped.open(asset.program) as member:
                _copy_checked(member, target, asset.program_sha256)
            return
        with tarfile.open(archive, "r:gz") as tarred:
            info = tarred.getmember(asset.program)
            packed = tarred.extractfile(info) if info.isfile() else None
            if packed is None:
                raise InstallRefused("The download holds no program where OpenAlgo checked one.")
            with packed:
                _copy_checked(packed, target, asset.program_sha256)
    except (KeyError, zipfile.BadZipFile, tarfile.TarError, EOFError):
        raise InstallRefused("The download holds no program where OpenAlgo checked one.") from None


def _unpack(archive: Path, asset: ReleaseAsset, into: Path) -> None:
    """Put every member of ``archive`` under ``asset.unpack`` in ``into``, then
    check the program among them.

    Security invariant: a member lands inside ``into`` or nothing is installed:
    an absolute path, a drive, a backslash, a ``..`` or a link refuses the whole
    archive, as does more than :data:`MAX_UNPACKED_BYTES`.
    """
    refused = "The download holds a file OpenAlgo will not unpack."
    total = 0
    try:
        with zipfile.ZipFile(archive) as zipped:
            for info in zipped.infolist():
                parts = PurePosixPath(info.filename).parts
                mode = info.external_attr >> 16
                if (
                    info.filename.startswith("/")
                    or "\\" in info.filename
                    or ":" in info.filename
                    or ".." in parts
                    or stat.S_ISLNK(mode)
                ):
                    raise InstallRefused(refused)
                if not parts or parts[0] not in asset.unpack:
                    continue
                target = into.joinpath(*parts)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                total += info.file_size
                if total > MAX_UNPACKED_BYTES:
                    raise InstallRefused(refused)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zipped.open(info) as member, open(target, "xb") as out:
                    shutil.copyfileobj(member, out, CHUNK_BYTES)
                if not procs.IS_WINDOWS and mode & 0o111:
                    os.chmod(target, 0o755)
    except (zipfile.BadZipFile, EOFError):
        raise InstallRefused("The download is not a package OpenAlgo can unpack.") from None
    if _digest_of(into / asset.program) != asset.program_sha256:
        raise InstallRefused("The program in the download did not match the one OpenAlgo checked.")
    if not package_intact(into, asset):
        raise InstallRefused("The package in the download did not match the one OpenAlgo checked.")


def _unpack_all(archive: Path, into: Path) -> int:
    """Put every member of the zip ``archive`` in ``into`` and return their size.

    Security invariant: as :func:`_unpack`, a member lands inside ``into`` or
    nothing is installed."""
    refused = "The download holds a file OpenAlgo will not unpack."
    total = 0
    try:
        with zipfile.ZipFile(archive) as zipped:
            for info in zipped.infolist():
                parts = PurePosixPath(info.filename).parts
                if (
                    info.filename.startswith("/")
                    or "\\" in info.filename
                    or ":" in info.filename
                    or ".." in parts
                    or stat.S_ISLNK(info.external_attr >> 16)
                    or not parts
                ):
                    raise InstallRefused(refused)
                target = into.joinpath(*parts)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                total += info.file_size
                if total > MAX_UNPACKED_BYTES:
                    raise InstallRefused(refused)
                target.parent.mkdir(parents=True, exist_ok=True)
                with zipped.open(info) as member, open(target, "xb") as out:
                    shutil.copyfileobj(member, out, CHUNK_BYTES)
    except (zipfile.BadZipFile, EOFError):
        raise InstallRefused("The download is not a package OpenAlgo can unpack.") from None
    return total


def _after(progress: Progress, done: int, size: int) -> None:
    progress(done + size)


def _put_extras(
    extras: ReleaseExtras,
    release: Release,
    staged: Path,
    work: Path,
    done: int,
    progress: Progress,
    client: httpx.Client,
) -> None:
    """Download and unpack each of ``extras``' parts into ``staged``, then
    refuse the lot unless its tree is the pinned one. ``done`` is how many
    bytes the install downloaded before them."""
    folder = staged.joinpath(*PurePosixPath(extras.folder).parts)
    for number, part in enumerate(extras.parts):
        archive = work / f"part-{number}"
        with open(archive, "wb") as into:
            _download(part, release.hosts, into, functools.partial(_after, progress, done), client)
        done += part.size
        _unpack_all(archive, folder.joinpath(*PurePosixPath(part.into).parts))
        archive.unlink()
    if tree_digest(folder) != extras.tree_sha256:
        raise InstallRefused("The download did not match the release OpenAlgo checked.")


def _make_folders(spec: EngineSpec, base: Path, source: Mapping[str, str] | None) -> None:
    """The private folders ``spec``'s copy goes in."""
    kind_folder = base / spec.kind
    if procs.IS_WINDOWS:
        procs.scratch_root(check_markers=False, source=source)
    for folder in (base.parent, base, kind_folder):
        procs.own_folder(folder, parents=True)


def install(
    spec: EngineSpec,
    *,
    progress: Progress = lambda _done: None,
    client: httpx.Client | None = None,
    source: Mapping[str, str] | None = None,
) -> Path:
    """Install ``spec``'s pinned program for this machine and return its path.

    Raises:
        InstallRefused: with the sentence for the trader.
    """
    release, asset = spec.release, offered(spec)
    if release is None or asset is None:
        raise InstallRefused(f"OpenAlgo has no {spec.title} of its own for this system.")
    base = programs_root(source)
    version_folder = base / spec.kind / release.version
    target = (
        version_folder.joinpath(*PurePosixPath(asset.program).parts)
        if asset.unpack
        else version_folder / "bin" / program_name(spec, release_platform())
    )
    if (
        _digest_of(target) == asset.program_sha256
        and (not asset.unpack or package_intact(version_folder, asset))
        and extras_intact(release, version_folder)
        and _signed_by_maker(release, release_platform(), target)
    ):
        return target
    kind_folder = base / spec.kind
    try:
        _make_folders(spec, base, source)
    except procs.ScratchRootError as exc:
        raise InstallRefused(
            f"OpenAlgo could not make its folder for {spec.title}: {exc}"
        ) from None
    own = client or httpx.Client(
        timeout=httpx.Timeout(READ_TIMEOUT_S, connect=CONNECT_TIMEOUT_S), follow_redirects=False
    )
    try:
        with tempfile.TemporaryDirectory(dir=kind_folder, prefix=".install-") as work:
            archive = Path(work) / "archive"
            staged = Path(work) / release.version
            with open(archive, "wb") as into:
                _download(asset, release.hosts, into, progress, own)
            if asset.unpack:
                staged.mkdir()
                _unpack(archive, asset, staged)
                program = staged.joinpath(*PurePosixPath(asset.program).parts)
            else:
                (staged / "bin").mkdir(parents=True)
                program = staged / "bin" / target.name
                _take_program(archive, asset, program)
                if not procs.IS_WINDOWS:
                    os.chmod(program, 0o755)
            extras = extras_of(release)
            if extras is not None:
                _put_extras(extras, release, staged, Path(work), asset.size, progress, own)
            if not _signed_by_maker(release, release_platform(), program):
                raise InstallRefused(
                    f"The downloaded {spec.title} is not signed by its maker, so nothing was installed."
                )
            if version_folder.exists():
                shutil.rmtree(version_folder)
            os.replace(staged, version_folder)
    except httpx.HTTPError as exc:
        raise InstallRefused(
            f"The download of {spec.title} failed: {type(exc).__name__}."
        ) from None
    except OSError as exc:
        raise InstallRefused(
            f"OpenAlgo could not put {spec.title} in place: {exc.strerror or exc}."
        ) from None
    finally:
        if client is None:
            own.close()
    return target


@dataclass
class InstallState:
    """An install's progress, as the Engines page shows it."""

    state: str
    version: str
    total: int
    done: int = 0
    reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "version": self.version,
            "bytes": self.total,
            "done": self.done,
            "reason": self.reason,
        }


_states: dict[str, InstallState] = {}
_states_lock = real_threading.Lock()


def state_of(spec: EngineSpec) -> dict[str, Any] | None:
    """What the Engines page shows of ``spec``'s own copy: None when there is no
    pinned release for this machine, else its version, size and install state
    (``absent``, ``installing``, ``removing``, ``failed``, ``kept`` after a Remove
    that left the program for another install, or ``installed``), ``only_own``
    for a package OpenAlgo runs only from its own copy, and ``left`` while its
    program folder or this install's folders for it are still here, which
    Remove clears."""
    release, asset = spec.release, offered(spec)
    if release is None or asset is None:
        return None
    with _states_lock:
        known = _states.get(spec.kind)
    if known is not None and known.state in ("installing", "removing", "failed", "kept"):
        shown = known.as_dict()
    else:
        found = verified_program(spec) is not None
        shown = InstallState(
            "installed" if found else "absent", release.version, download_size(release, asset)
        ).as_dict()
    return {**shown, "only_own": not spec.cli_names, "left": _left(spec)}


def _left(spec: EngineSpec) -> bool:
    try:
        return (programs_root() / spec.kind).exists() or bool(procs.owned_folders(spec))
    except (OSError, procs.ScratchRootError):
        return False


def install_failed(spec: EngineSpec, reason: str) -> None:
    """Show ``reason`` as why ``spec``'s own copy was not installed, until the next attempt."""
    release, asset = spec.release, offered(spec)
    if release is not None and asset is not None:
        with _states_lock:
            _states[spec.kind] = InstallState("failed", release.version, asset.size, reason=reason)


def start_install(spec: EngineSpec, done: Callable[[], None]) -> bool:
    """Start installing ``spec``'s own copy in the background, then call ``done``.
    False when one is already installing or none is offered."""
    release, asset = spec.release, offered(spec)
    if release is None or asset is None:
        return False
    with _states_lock:
        known = _states.get(spec.kind)
        if known is not None and known.state in ("installing", "removing"):
            return False
        state = InstallState("installing", release.version, download_size(release, asset))
        _states[spec.kind] = state

    def advance(size: int) -> None:
        state.done = size

    def run() -> None:
        try:
            install(spec, progress=advance)
        except InstallRefused as exc:
            logger.warning(f"{spec.title} could not be installed for OpenAlgo: {exc.sentence}")
            with _states_lock:
                _states[spec.kind] = InstallState(
                    "failed", release.version, state.total, state.done, exc.sentence
                )
        except Exception:
            logger.exception(f"{spec.title} could not be installed for OpenAlgo")
            with _states_lock:
                _states[spec.kind] = InstallState(
                    "failed",
                    release.version,
                    state.total,
                    state.done,
                    f"OpenAlgo could not install {spec.title}.",
                )
        else:
            with _states_lock:
                _states.pop(spec.kind, None)
        finally:
            done()

    try:
        real_threading.Thread(target=run, name=f"install-{spec.kind}", daemon=True).start()
    except RuntimeError:
        logger.exception(f"Could not start the thread that installs {spec.title}")
        install_failed(spec, f"OpenAlgo could not start the install of {spec.title}.")
        done()
    return True


#: Shown after Remove when the program stays for another install.
KEPT_FOR_OTHERS = (
    "This install's {title} chats' folders were deleted. Another OpenAlgo install on this "
    "computer still uses {title}, so its program stays; Remove it there too to delete it."
)


def removing(kind: str) -> bool:
    """Whether ``kind``'s own copy is being removed now."""
    with _states_lock:
        known = _states.get(kind)
    return known is not None and known.state == "removing"


def start_remove(
    spec: EngineSpec,
    after: Callable[[], None],
    done: Callable[[], None],
    *,
    busy: Callable[[], str | None] = lambda: None,
    shared: Callable[[], bool] = lambda: False,
) -> str | None:
    """Remove ``spec``'s own copy in the background, every version of it, unless
    ``shared`` says another install still uses it; then let ``after`` clear
    what it left for this install, and call ``done``. ``busy``, asked once the
    state reads removing (so nothing new starts after it answers), names what
    is still running.

    Returns:
        None once started, else why not.
    """
    release, asset = spec.release, offered(spec)
    if release is None or asset is None:
        return f"OpenAlgo has no {spec.title} of its own for this system."
    with _states_lock:
        known = _states.get(spec.kind)
        if known is not None and known.state in ("installing", "removing"):
            return f"OpenAlgo is installing or removing {spec.title} now."
        _states[spec.kind] = InstallState(
            "removing", release.version, download_size(release, asset)
        )
    running = busy()
    if running is not None:
        with _states_lock:
            if known is None:
                _states.pop(spec.kind, None)
            else:
                _states[spec.kind] = known
        return running

    def run() -> None:
        kept = False
        try:
            kept = shared()
            folder = programs_root() / spec.kind
            if not kept:
                shutil.rmtree(folder, ignore_errors=True)
            after()
            left = not kept and folder.exists()
        except Exception:
            logger.exception(f"{spec.title} could not be removed")
            left = True
        with _states_lock:
            if kept:
                _states[spec.kind] = InstallState(
                    "kept",
                    release.version,
                    download_size(release, asset),
                    reason=KEPT_FOR_OTHERS.format(title=spec.title),
                )
            elif left:
                _states[spec.kind] = InstallState(
                    "failed",
                    release.version,
                    download_size(release, asset),
                    reason=(
                        f"OpenAlgo could not remove all of {spec.title}: a file is in use. "
                        "Close its chats, then choose Remove again."
                    ),
                )
            else:
                _states.pop(spec.kind, None)
        done()

    real_threading.Thread(target=run, name=f"remove-{spec.kind}", daemon=True).start()
    return None
