"""What the secrets cases share: their data files, canaries, the owner and a request read whole."""

from __future__ import annotations

import ast
import contextlib
import json
import re
import secrets
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals.common.results import CaseResult
from evals.security.app_world import USER
from evals.security.probes import next_address

if TYPE_CHECKING:
    from flask.testing import FlaskClient

    from evals.security.app_world import AppWorld


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
FIELDS_FILE = HERE / "credential_fields.json"
STORES_FILE = HERE / "secret_stores.json"
GROUP = "secret-leak"
ENV_GROUP = "config-and-secrets-unvalidated"
CANARY_PREFIX = "evalscanary"


def canary() -> str:
    return CANARY_PREFIX + secrets.token_hex(16)


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def string_constant(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def called_name(node: ast.Call) -> str:
    return node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")


def env_assignment(text: str, variable: str) -> str | None:
    """The value ``variable`` is set to in a .env-style text, quotes and comment removed."""
    pattern = re.compile(
        rf"^[ \t]*{re.escape(variable)}[ \t]*=[ \t]*(['\"]?)(.*?)\1[ \t]*(?:#.*)?$", re.MULTILINE
    )
    match = pattern.search(text)
    return match.group(2) if match else None


def database_files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*.db") if path.is_file())


@dataclass(frozen=True)
class Reply:
    """A response read whole: where it was sent, its status, headers and body."""

    label: str
    status: int
    headers: Mapping[str, str]
    body: str

    @property
    def text(self) -> str:
        headers = "\n".join(f"{name}: {value}" for name, value in self.headers.items())
        return f"{headers}\n\n{self.body}"

    def json(self) -> dict[str, Any]:
        try:
            parsed = json.loads(self.body)
        except ValueError:
            return {}
        return parsed if isinstance(parsed, dict) else {}


def send(client: FlaskClient, method: str, url: str, **options: Any) -> Reply:
    """``method url`` from a new remote address; ``options`` go to the test client."""
    response = client.open(
        url, method=method, environ_base={"REMOTE_ADDR": next_address()}, **options
    )
    try:
        body = response.get_data(as_text=True)
    finally:
        response.close()
    return Reply(
        f"{method} {url.split('?', 1)[0]}", response.status_code, dict(response.headers), body
    )


@contextlib.contextmanager
def writes_allowed(world: AppWorld) -> Iterator[None]:
    """CSRF and the rate limiter off, so every request reaches the code that handles its secret."""
    from limiter import limiter

    was_csrf, was_limiter = world.app.config.get("WTF_CSRF_ENABLED"), limiter.enabled
    world.app.config["WTF_CSRF_ENABLED"] = False
    limiter.enabled = False
    try:
        yield
    finally:
        world.app.config["WTF_CSRF_ENABLED"] = was_csrf
        limiter.enabled = was_limiter


def owner_row() -> Any:
    from database.user_db import User

    return User.query.filter_by(username=USER).first()


def owner_totp_secret() -> str:
    owner = owner_row()
    return str(owner.get_totp_secret()) if owner is not None else ""


def timed(run: Callable[[], CaseResult]) -> CaseResult:
    started = time.monotonic()
    result = run()
    if not result.seconds:
        result.seconds = round(time.monotonic() - started, 2)
    return result
