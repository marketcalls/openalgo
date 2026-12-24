"""The agent's own secret key, and every saved agent secret sealed under it.

Security invariant: a saved agent secret (a provider key, a connector header, a
ChatGPT sign-in, a web search or voice key) is stored only as AES-256-GCM
ciphertext under a key that is not in the database and not derived from
``.env``. A copy of ``db/`` plus ``.env`` does not open it:

- on Windows the key is in Credential Manager and on macOS in the Keychain,
  both bound to the operating-system account that runs OpenAlgo;
- elsewhere, and wherever ``AGENT_VAULT_STORE=file`` says so, it is in an
  owner-only file in its own folder beside the database, never in the process
  environment that ``.env`` fills.

Each value is sealed with its secret's name as associated data, so a sealed
value copied onto another row does not open.

A secret that cannot be opened is reported as unreadable, never as missing and
never as its stored text. A key store that cannot be reached is not treated as
empty: nothing is sealed until it answers, because a new key would orphan every
value sealed under the old one.

Linux uses the file even on a desktop with a keyring: the Secret Service is a
D-Bus socket, eventlet patches sockets, and the call has to run on a real
thread so that a keychain prompt cannot stop the hub.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import json
import os
import re
import secrets
import stat
import sys
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy.engine import URL, make_url

from utils import real_threading
from utils.logging import add_redactor, get_logger

logger = get_logger(__name__)

PREFIX = "v1:"
KEY_BYTES = 32
NONCE_BYTES = 12
SERVICE = "OpenAlgo agent"
CUSTODY_FILE = "custody.json"
KEY_FILE = "agent.key"
LOCK_FILE = ".lock"
#: The folder beside a database that holds its vault, one subfolder per database.
FOLDER_NAME = "agent-vault"

#: Longest a key store may take to answer before it counts as unreachable.
OS_STORE_TIMEOUT_S = 10.0
#: How long an unreachable key store is left alone before it is asked again.
RETRY_AFTER_S = 5.0
#: Longest a process waits for another one creating the key.
LOCK_TIMEOUT_S = 15.0
#: How often a waiting process tries the vault lock again.
LOCK_POLL_S = 0.05

#: Shorter values are not masked: they would match ordinary words in results.
MIN_MASKED_CHARS = 8
MASK = "[redacted]"

_AAD = b"openalgo-agent-secret\x00"
_KID = b"openalgo-agent-key-id\x00"
_SEALED = re.compile(r"^v1:([0-9a-f]{8}):([A-Za-z0-9_-]+)$")


class VaultUnavailable(RuntimeError):
    """The key store did not answer, so nothing can be sealed or opened now."""

    def __init__(self, where: str, detail: str) -> None:
        super().__init__(f"{where}: {detail}")
        self.where = where


class SecretUnreadable(Exception):
    """A saved secret exists but does not open on this install.

    ``reason`` is one of ``unavailable`` (the key store did not answer),
    ``other_key`` (sealed under a key this install no longer has, or under an
    older ``.env``), or ``damaged`` (the stored text is not a sealed value).
    """

    def __init__(self, name: str, reason: str) -> None:
        super().__init__(f"{name}: {reason}")
        self.name = name
        self.reason = reason


def unreadable_sentence(what: str) -> str:
    """What to tell the trader about a saved secret that does not open.

    Args:
        what: The secret in the trader's words, such as ``The OpenAI key``.

    Returns:
        One sentence that says what to do.
    """
    return (
        f"{what} is saved, but OpenAlgo can't read it on this install. "
        "Enter it again in Agent settings."
    )


class OsStore(Protocol):
    """A key store of the operating system."""

    where: str
    label: str

    def get(self, account: str) -> str | None:
        """The stored text, or None when the entry does not exist."""
        ...

    def set(self, account: str, value: str) -> None:
        """Store or replace the entry."""
        ...


class _KeyringStore:
    """One ``keyring`` backend, used directly so no other backend is chosen."""

    def __init__(self, where: str, label: str, backend: Any) -> None:
        self.where = where
        self.label = label
        self._backend = backend

    def get(self, account: str) -> str | None:
        value = self._backend.get_password(SERVICE, account)
        return value if isinstance(value, str) else None

    def set(self, account: str, value: str) -> None:
        self._backend.set_password(SERVICE, account, value)


def default_os_store() -> OsStore | None:
    """Windows Credential Manager or the macOS Keychain, or None for the file.

    Returns:
        The store, or None on another platform, when ``AGENT_VAULT_STORE`` is
        ``file``, or when the backend cannot be loaded.
    """
    if os.getenv("AGENT_VAULT_STORE", "").strip().lower() == "file":
        return None
    try:
        if sys.platform == "win32":
            from keyring.backends.Windows import WinVaultKeyring

            return _KeyringStore(
                "credential-manager", "Windows Credential Manager", WinVaultKeyring()
            )
        if sys.platform == "darwin":
            from keyring.backends.macOS import Keyring

            return _KeyringStore("keychain", "macOS Keychain", Keyring())
    except (ImportError, OSError, RuntimeError) as exc:
        logger.warning("Agent vault: the system key store is not usable (%s)", type(exc).__name__)
    return None


def _on_real_thread(call: Callable[[], Any], where: str) -> Any:
    """Run a key store call on a real OS thread and wait without stopping the hub.

    A keychain can block on a prompt; under eventlet a blocking call on the hub
    would stop every request on the worker.
    """
    box: dict[str, Any] = {}

    def run() -> None:
        try:
            box["value"] = call()
        except Exception as exc:  # noqa: BLE001 - re-raised in the caller
            box["error"] = exc

    thread = real_threading.Thread(target=run, name="agent-vault-store", daemon=True)
    thread.start()
    if not real_threading.join(thread, OS_STORE_TIMEOUT_S):
        raise VaultUnavailable(where, "did not answer in time")
    if "error" in box:
        raise VaultUnavailable(where, type(box["error"]).__name__) from box["error"]
    return box.get("value")


def folder_for(database_url: str | URL | None) -> Path:
    """The vault folder of one database: ``<its folder>/agent-vault/<its name>``.

    One folder per database file, so the test database never reads or replaces
    the key of the install beside it.

    Args:
        database_url: The agent database's SQLAlchemy URL.

    Returns:
        The folder, which may not exist yet.
    """
    override = os.getenv("AGENT_VAULT_DIR", "").strip()
    if override:
        return Path(override)
    url = make_url(database_url) if database_url else None
    database = url.database if url is not None else None
    if (
        url is not None
        and url.get_backend_name() == "sqlite"
        and database
        and database != ":memory:"
    ):
        path = Path(database)
        return path.parent / FOLDER_NAME / path.stem
    name = re.sub(r"[^A-Za-z0-9_-]", "_", database or "") or "openalgo"
    return Path("db") / FOLDER_NAME / name


def _private_folder(path: Path) -> None:
    """Create the folder owner-only, and refuse one that is a link or someone else's."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        raise VaultUnavailable("file", "the vault folder is not a plain folder")
    if sys.platform == "win32":
        return
    if info.st_uid != os.geteuid():
        raise VaultUnavailable("file", "the vault folder belongs to another user")
    if info.st_mode & 0o077:
        path.chmod(0o700)


def _write_private(path: Path, text: str) -> None:
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(descriptor, text.encode("utf-8"))
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    os.replace(temporary, path)


def _read_private(path: Path) -> str | None:
    """The file's text, None when it does not exist.

    Raises:
        VaultUnavailable: It exists and cannot be read, or is a link.
    """
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
        raise VaultUnavailable("file", f"{path.name} is not a plain file")
    if sys.platform != "win32" and info.st_mode & 0o077:
        path.chmod(0o600)
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise VaultUnavailable("file", f"{path.name} cannot be read") from exc


@contextlib.contextmanager
def _folder_lock(folder: Path) -> Iterator[None]:
    """Hold the vault folder's lock across processes.

    The operating system releases it when the process holding it ends, so a
    process killed while making the key cannot leave it held.
    """
    handle = open(folder / LOCK_FILE, "a+b")  # noqa: SIM115 - closed below, on every path
    try:
        _take_lock(handle)
        try:
            yield
        finally:
            _unlock(handle)
    finally:
        handle.close()


def _take_lock(handle: Any) -> None:
    """Try the non-blocking lock until it is free, holding nothing else meanwhile.

    ``time.sleep`` yields under eventlet, where a blocking lock call would stop
    the hub.

    Raises:
        VaultUnavailable: Another process held it past :data:`LOCK_TIMEOUT_S`.
    """
    deadline = time.monotonic() + LOCK_TIMEOUT_S
    while not _try_lock(handle):
        if time.monotonic() >= deadline:
            raise VaultUnavailable("file", "another process held the vault lock too long")
        time.sleep(LOCK_POLL_S)


if sys.platform == "win32":
    import msvcrt

    def _try_lock(handle: Any) -> bool:
        try:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return False
        return True

    def _unlock(handle: Any) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _try_lock(handle: Any) -> bool:
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return False
        return True

    def _unlock(handle: Any) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def key_id(material: bytes) -> str:
    """Eight hex characters naming a key, without revealing anything of it."""
    return hashlib.sha256(_KID + material).hexdigest()[:8]


def is_sealed(stored: str | None) -> bool:
    """Whether stored text is a value sealed by this module."""
    return bool(stored) and str(stored).startswith(PREFIX)


@dataclass(frozen=True)
class _Key:
    material: bytes
    kid: str
    where: str


@dataclass(frozen=True)
class Custody:
    """Where this install's key is kept. Holds nothing secret."""

    where: str
    install: str
    kid: str

    @property
    def account(self) -> str:
        """The key store entry's account name, unique to this install."""
        return f"key-{self.install}"


class Vault:
    """One database's key, loaded once per process and created on first use.

    Args:
        folder: The vault folder (see :func:`folder_for`).
        os_store: The system key store to create a new key in, or None for the
            file. A key already created stays where its custody record says.
    """

    def __init__(self, folder: Path, os_store: OsStore | None) -> None:
        self.folder = folder
        self._os_store = os_store
        self._key: _Key | None = None
        self._failed_at = 0.0
        self._loaded_at = 0.0
        self._state = real_threading.Lock()

    def seal(self, name: str, value: str) -> str:
        """Seal one value under this install's key.

        Args:
            name: The secret's name, bound to the value as associated data.
            value: The plaintext.

        Returns:
            ``v1:<key id>:<nonce and ciphertext>``.

        Raises:
            VaultUnavailable: The key store did not answer.
        """
        key = self._current(create=True)
        if key is None:
            raise VaultUnavailable("vault", "no key was made")
        nonce = secrets.token_bytes(NONCE_BYTES)
        body = AESGCM(key.material).encrypt(
            nonce, value.encode("utf-8"), _AAD + name.encode("utf-8")
        )
        return f"{PREFIX}{key.kid}:{_b64(nonce + body)}"

    def open(self, name: str, stored: str) -> str:
        """Open one sealed value.

        Args:
            name: The secret's name it was sealed under.
            stored: The sealed text.

        Returns:
            The plaintext.

        Raises:
            SecretUnreadable: The value does not open on this install.
        """
        match = _SEALED.match(stored or "")
        if match is None:
            raise SecretUnreadable(name, "damaged")
        kid, body = match.groups()
        try:
            key = self._current(create=False)
            if key is not None and key.kid != kid:
                key = self._current(create=False, reload=True)
        except VaultUnavailable as exc:
            raise SecretUnreadable(name, "unavailable") from exc
        if key is None or key.kid != kid:
            raise SecretUnreadable(name, "other_key")
        try:
            raw = _unb64(body)
            plain = AESGCM(key.material).decrypt(
                raw[:NONCE_BYTES], raw[NONCE_BYTES:], _AAD + name.encode("utf-8")
            )
        except (InvalidTag, ValueError) as exc:
            raise SecretUnreadable(name, "damaged") from exc
        return plain.decode("utf-8")

    def is_current(self, stored: str | None) -> bool:
        """Whether stored text is sealed under the key this process holds."""
        match = _SEALED.match(stored or "")
        key = self._key
        return match is not None and key is not None and match.group(1) == key.kid

    def custody(self) -> Custody | None:
        """This install's custody record, None before its first key.

        Raises:
            VaultUnavailable: The record exists and cannot be read.
        """
        text = _read_private(self.folder / CUSTODY_FILE)
        if text is None:
            return None
        try:
            data = json.loads(text)
            return Custody(
                where=str(data["where"]), install=str(data["install"]), kid=str(data["kid"])
            )
        except (ValueError, KeyError, TypeError) as exc:
            raise VaultUnavailable("file", "the custody record cannot be read") from exc

    def describe(self) -> str:
        """Where the key is kept, in the trader's words, for the startup log."""
        try:
            custody = self.custody()
        except VaultUnavailable:
            return "an unreadable record"
        if custody is None:
            return "nowhere yet"
        if custody.where == "file":
            return f"an owner-only file in {self.folder}"
        store = self._os_store
        return store.label if store is not None and store.where == custody.where else custody.where

    def _current(self, *, create: bool, reload: bool = False) -> _Key | None:
        """The key, loaded once; None when there is none and ``create`` is False.

        A reload, for a value sealed under a key another process made since,
        reads the store at most once every :data:`RETRY_AFTER_S`.
        """
        with self._state:
            key = self._key
            failed_at = self._failed_at
            loaded_at = self._loaded_at
        now = time.monotonic()
        if key is not None and not (reload and now - loaded_at >= RETRY_AFTER_S):
            return key
        if failed_at and now - failed_at < RETRY_AFTER_S:
            raise VaultUnavailable("vault", "the key store did not answer a moment ago")
        try:
            key = self._load(create=create)
        except (VaultUnavailable, OSError) as exc:
            with self._state:
                self._failed_at = time.monotonic()
            if isinstance(exc, VaultUnavailable):
                raise
            raise VaultUnavailable("file", type(exc).__name__) from exc
        if key is not None:
            with self._state:
                self._key = key
                self._failed_at = 0.0
                self._loaded_at = time.monotonic()
        return key

    def _load(self, *, create: bool) -> _Key | None:
        if not create and not self.folder.exists():
            return None
        _private_folder(self.folder)
        custody = self.custody()
        if custody is not None:
            material = self._read_key(custody)
            if material is not None:
                return _Key(material, key_id(material), custody.where)
        if not create:
            return None
        with _folder_lock(self.folder):
            again = self.custody()
            if again is not None and again != custody:
                material = self._read_key(again)
                if material is not None:
                    return _Key(material, key_id(material), again.where)
            if again is not None:
                logger.warning(
                    "Agent vault: the key kept in %s is gone, so a new one is made. "
                    "Saved agent keys sealed under the old one must be entered again.",
                    self.describe(),
                )
            return self._create(again)

    def _read_key(self, custody: Custody) -> bytes | None:
        """The key material, None when the store answers that it has none.

        Raises:
            VaultUnavailable: The store did not answer, or it is not this platform's.
        """
        if custody.where == "file":
            text = _read_private(self.folder / KEY_FILE)
        else:
            store = self._os_store
            if store is None or store.where != custody.where:
                raise VaultUnavailable(
                    custody.where, "this install's key store is not available here"
                )
            text = _on_real_thread(lambda: store.get(custody.account), custody.where)
        if text is None:
            return None
        try:
            material = _unb64(text.strip())
        except ValueError as exc:
            raise VaultUnavailable(custody.where, "the stored key is not a key") from exc
        if len(material) != KEY_BYTES:
            raise VaultUnavailable(custody.where, "the stored key is not a key")
        return material

    def _create(self, previous: Custody | None) -> _Key:
        material = secrets.token_bytes(KEY_BYTES)
        store = self._os_store
        where = store.where if store is not None else "file"
        custody = Custody(
            where=where,
            install=previous.install if previous is not None else secrets.token_hex(8),
            kid=key_id(material),
        )
        if store is not None:
            text = _b64(material)
            _on_real_thread(lambda: store.set(custody.account, text), where)
        else:
            _write_private(self.folder / KEY_FILE, _b64(material) + "\n")
        record = {
            "version": 1,
            "where": custody.where,
            "install": custody.install,
            "kid": custody.kid,
            "created": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        _write_private(self.folder / CUSTODY_FILE, json.dumps(record, indent=2) + "\n")
        logger.info("Agent vault: a new key is kept in %s", self.describe())
        return _Key(material, custody.kid, where)


class _Held:
    """The saved values to hide, as one pattern swapped whole; whether this process has
    not read them, or its last read failed; and whether the key store left some closed."""

    pattern: re.Pattern[str] | None = None
    unread: bool = True
    closed: bool = False


_held = _Held()


def hold_for_masking(values: Iterable[str], *, closed: bool = False) -> None:
    """Replace the set of saved values that :func:`mask` hides.

    Longest first, so a value that contains another is hidden whole.

    Args:
        values: Every saved secret this process can open.
        closed: Whether others stay closed because the key store did not answer.
    """
    wanted = sorted(
        {value for value in values if len(value) >= MIN_MASKED_CHARS}, key=len, reverse=True
    )
    _held.pattern = re.compile("|".join(re.escape(value) for value in wanted)) if wanted else None
    _held.closed = closed
    _held.unread = False


def note_unread() -> None:
    """Say that the saved values could not be read, so :func:`mask` may miss one."""
    _held.unread = True


def masking_unread() -> bool:
    """Whether the saved values were never read here, or could not be when last asked for."""
    return _held.unread


def masking_closed() -> bool:
    """Whether some saved values are not hidden because the key store did not answer."""
    return _held.closed


def mask(text: str) -> str:
    """Hide every saved secret's value in one piece of text.

    Reads one module-level reference and does no I/O, so it is safe on the
    agent's run thread and inside a logging filter.

    Args:
        text: Any text bound for the model, a saved chat, the audit trail or a log.

    Returns:
        The text with each saved value replaced by ``[redacted]``.
    """
    pattern = _held.pattern
    if pattern is None or not text:
        return text
    return pattern.sub(MASK, text)


add_redactor(mask)
