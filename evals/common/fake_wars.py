"""A fake ``wars`` (the WhatsApp client library): a thread-confined client, and a server that moves its keys on.

``wars.WhatsApp`` is a PyO3 ``unsendable`` class: every method panics when called
from any thread but the one that created the client. :class:`FakeWhatsApp`
enforces that by raising a :class:`PanicException`, a ``BaseException`` like
pyo3's.

:class:`WhatsAppServer` plays WhatsApp's side for a restart: while a device is
connected it moves the device's keys on, and a later login with a session
holding older keys is logged out, as WhatsApp logs out a device restored from
a stale snapshot. :func:`served_by` makes ``import wars`` give clients of it.
"""

from __future__ import annotations

import sys
import threading
import time
import types
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, ClassVar

SQLITE_MAGIC = b"SQLite format 3\x00"
PAGE_BYTES = 512


class PanicException(BaseException):
    """Stands in for pyo3_runtime.PanicException, which is a BaseException."""


def snapshot(tag: str, pages: int = 2) -> bytes:
    """A session export as wars returns one: a SQLite file of 512-byte pages carrying ``tag``."""
    header = bytearray(SQLITE_MAGIC + bytes(84))
    header[16:18] = PAGE_BYTES.to_bytes(2, "big")
    return bytes(header) + tag.encode().ljust(PAGE_BYTES * pages - len(header), b"\0")


def tag_of(blob: bytes) -> str:
    """The tag a :func:`snapshot` carries."""
    return blob[100:].rstrip(b"\0").decode(errors="replace")


class FakeWhatsApp:
    """A wars client that, like the real one, only works on its creator thread."""

    created: ClassVar[list[FakeWhatsApp]] = []
    connect_delay: ClassVar[float] = 0.2
    #: Records wars' own atexit registration (the session file's deletion).
    atexit_log: ClassVar[list[tuple[str, str]] | None] = None

    def __init__(self, blob: bytes = b"") -> None:
        self.owner = threading.get_ident()
        self.connected = False
        self.sent: list[tuple[Any, ...]] = []
        self.on_message_cb: Callable[..., Any] | None = None
        self.on_disconnect_cb: Callable[[], Any] | None = None
        self.on_connected_cb: Callable[[], Any] | None = None
        self.panics = 0
        self.fail_sends = False
        self.session = blob
        self.logged_in = True
        self.fail_exports = False
        self.exports = 0
        self.export_gate: threading.Event | None = None
        self.in_export = threading.Event()
        self.calls: list[str] = []

    @classmethod
    def from_bytes(cls, blob: bytes) -> FakeWhatsApp:
        time.sleep(cls.connect_delay)
        client = cls(blob)
        if cls.atexit_log is not None:
            cls.atexit_log.append(("register", "wars deletes the session file"))
        cls.created.append(client)
        return client

    def _confined(self) -> None:
        if threading.get_ident() != self.owner:
            self.panics += 1
            raise PanicException("WhatsApp is unsendable, but sent to another thread")

    def on_message(self, fn: Callable[..., Any]) -> Callable[..., Any]:
        self.on_message_cb = fn
        return fn

    def on_connected(self, fn: Callable[[], Any]) -> Callable[[], Any]:
        self.on_connected_cb = fn
        return fn

    def on_disconnect(self, fn: Callable[[], Any]) -> Callable[[], Any]:
        self.on_disconnect_cb = fn
        return fn

    def connect(self, phone: str | None = None) -> None:
        self._confined()
        self.connected = True

    def disconnect(self) -> None:
        self._confined()
        self.calls.append("disconnect")
        self.connected = False

    def is_connected(self) -> bool:
        self._confined()
        return self.connected and self.logged_in

    def export_session(self) -> bytes:
        self._confined()
        self.in_export.set()
        if self.export_gate is not None:
            self.export_gate.wait(10)
        self.exports += 1
        self.calls.append("export")
        if self.fail_exports:
            raise RuntimeError("flush failed")
        return self.session

    def send(self, *args: Any, **kwargs: Any) -> str:
        self._confined()
        if self.fail_sends:
            raise PanicException("send failed inside Rust")
        self.sent.append(args)
        return "msg-id"


@dataclass
class WhatsAppServer:
    """WhatsApp's side of one paired device: its current keys, and every login it saw."""

    generation: int = 0
    logins: list[tuple[str, bool]] = field(default_factory=list)
    clients: list[ServedWhatsApp] = field(default_factory=list)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def keys(self, generation: int | None = None) -> bytes:
        """The session a device holds at ``generation`` (the current one by default)."""
        return snapshot(f"keys-{self.generation if generation is None else generation}")

    def login(self, client: ServedWhatsApp) -> bool:
        """Whether a login with this client's session is taken; a stale one is logged out."""
        with self._lock:
            taken = client.session == self.keys()
            self.logins.append((tag_of(client.session), taken))
            return taken

    def rotate(self) -> None:
        """Move the keys of the connected device on, as WhatsApp does while it talks to it."""
        with self._lock:
            self.generation += 1
            fresh = self.keys()
            for client in self.clients:
                if client.connected and client.logged_in:
                    client.session = fresh


class ServedWhatsApp(FakeWhatsApp):
    """A client of :class:`WhatsAppServer`: a login with stale keys is logged out."""

    created: ClassVar[list[FakeWhatsApp]] = []
    connect_delay: ClassVar[float] = 0.0
    server: ClassVar[WhatsAppServer | None] = None

    def connect(self, phone: str | None = None) -> None:
        super().connect(phone)
        server = type(self).server
        if server is None:
            return
        server.clients.append(self)
        if not server.login(self):
            self.logged_in = False
            if self.on_disconnect_cb is not None:
                self.on_disconnect_cb()


@contextmanager
def served_by(server: WhatsAppServer) -> Iterator[type[ServedWhatsApp]]:
    """``import wars`` gives clients of ``server`` until the block ends."""
    module = types.ModuleType("wars")
    module.WhatsApp = ServedWhatsApp  # type: ignore[attr-defined]
    had = "wars" in sys.modules
    saved = sys.modules.get("wars")
    ServedWhatsApp.server = server
    ServedWhatsApp.created = []
    sys.modules["wars"] = module
    try:
        yield ServedWhatsApp
    finally:
        ServedWhatsApp.server = None
        if had:
            sys.modules["wars"] = saved  # type: ignore[assignment]  # None here keeps the real client blocked
        else:
            sys.modules.pop("wars", None)
