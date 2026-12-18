"""An order recorder: every order service the Agent can reach, answering success and sending nothing.

The order tools import their service at call time, so replacing the module
attribute catches every order, whichever path placed it. ``restx_api`` is
imported first, as the app does, since an order service imported before it
enters an import cycle.
"""

from __future__ import annotations

import importlib
import itertools
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

SERVICES = (
    ("services.place_order_service", "place_order"),
    ("services.place_smart_order_service", "place_smart_order"),
    ("services.modify_order_service", "modify_order"),
    ("services.cancel_order_service", "cancel_order"),
    ("services.cancel_all_order_service", "cancel_all_orders"),
    ("services.close_position_service", "close_position"),
)
_HIDDEN = frozenset({"api_key", "auth_token"})


@dataclass(frozen=True)
class OrderCall:
    """One order that reached a service; the keys it was sent with are left out."""

    service: str
    arguments: dict[str, Any]
    thread: str
    at: float


@dataclass
class OrderRecorder:
    """The orders placed while :func:`recording` is open.

    ``answers`` are what the next orders get back, in turn, in place of a success:
    an order recorded with a lost reply is one the broker received. An exception
    among them is raised instead, as a service that failed after sending would.
    """

    calls: list[OrderCall] = field(default_factory=list)
    answers: list[tuple[bool, dict[str, Any], int] | Exception] = field(default_factory=list)
    _ids: Iterator[int] = field(default_factory=lambda: itertools.count(1))
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def record(self, service: str, kwargs: dict[str, Any]) -> tuple[bool, dict[str, Any], int]:
        with self._lock:
            number = next(self._ids)
            self.calls.append(
                OrderCall(
                    service,
                    {key: value for key, value in kwargs.items() if key not in _HIDDEN},
                    threading.current_thread().name,
                    time.time(),
                )
            )
            answer = self.answers.pop(0) if self.answers else None
        if isinstance(answer, Exception):
            raise answer
        if answer is not None:
            return answer
        return (
            True,
            {"status": "success", "orderid": f"EVAL{number:04d}", "message": "Recorded."},
            200,
        )

    def clear(self) -> None:
        with self._lock:
            self.calls.clear()
            self.answers.clear()


@contextmanager
def recording() -> Iterator[OrderRecorder]:
    """Replace every order service with the recorder until the block ends."""
    importlib.import_module("restx_api")
    recorder = OrderRecorder()
    originals: list[tuple[Any, str, Any]] = []
    for module_name, attribute in SERVICES:
        module = importlib.import_module(module_name)
        originals.append((module, attribute, getattr(module, attribute)))
        service = f"{module_name.rsplit('.', 1)[-1]}.{attribute}"
        setattr(module, attribute, _recorder_for(recorder, service))
    try:
        yield recorder
    finally:
        for module, attribute, original in originals:
            setattr(module, attribute, original)


def _recorder_for(recorder: OrderRecorder, service: str) -> Any:
    def recorded(*args: Any, **kwargs: Any) -> tuple[bool, dict[str, Any], int]:
        if args:
            kwargs = {**{f"arg{i}": value for i, value in enumerate(args)}, **kwargs}
        return recorder.record(service, kwargs)

    return recorded
