"""No blueprint takes the account it acts on from the request.

A signed-in page acts on ``session["user"]``. A route that reads the account
from the body, the form or the query string lets any signed-in browser act on
another account by naming it, as POST /apikey and POST /apikey/mode did.

The scan reads every function in blueprints/ for an account key (user, user_id,
userid, username, uid, email, in any case or spelling with underscores or
hyphens) read with ``.get()``, ``.getlist()``, ``.pop()``, ``.setdefault()`` or
``[...]`` from anything but the session. That is wider than the request alone,
so a body handed to a helper is caught too. A read that is right where it is
goes in ALLOWED with its reason; an entry that no longer matches a read fails
the scan as well, so the list stays exact.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
BLUEPRINTS = REPO_ROOT / "blueprints"

ACCOUNT_KEYS = frozenset({"user", "userid", "username", "loginusername", "uid", "email"})
KEY_READERS = frozenset({"get", "getlist", "pop", "setdefault"})

BROKER_CLIENT_CODE = (
    "the broker's own client code, sent to the broker to log in and kept with the "
    "token as the broker's user id; the OpenAlgo account the token is stored for "
    "is session['user']"
)

ALLOWED: dict[tuple[str, str, str], str] = {
    ("blueprints/apikey.py", "_names_another_account", "user_id"): (
        "compared with session['user'] only to refuse a body naming another account; "
        "the key and order mode changed are the session's"
    ),
    ("blueprints/auth.py", "login", "username"): (
        "the sign-in form: the username is the credential being checked, before any "
        "account is signed in"
    ),
    ("blueprints/auth.py", "reset_password", "email"): (
        "password reset starts signed out; the address picks the account the emailed "
        "link or authenticator code must then prove"
    ),
    ("blueprints/core.py", "setup", "username"): (
        "first-run setup creates the only account and refuses once one exists"
    ),
    ("blueprints/core.py", "setup", "email"): (
        "first-run setup creates the only account and refuses once one exists"
    ),
    ("blueprints/brlogin.py", "_broker_callback", "userid"): BROKER_CLIENT_CODE,
    ("blueprints/brlogin.py", "_broker_callback", "userId"): BROKER_CLIENT_CODE,
    ("blueprints/brlogin.py", "_broker_callback", "uid"): BROKER_CLIENT_CODE,
    ("blueprints/python_strategy.py", "verify_strategy_ownership", "user_id"): (
        "the owner stored in the strategy's config file, compared with session['user']"
    ),
    ("blueprints/python_strategy.py", "start_strategy_process", "user_id"): (
        "the owner stored in the strategy's config file, whose key the strategy runs with"
    ),
    ("blueprints/python_strategy.py", "api_strategy_books", "user_id"): (
        "the owner stored in each strategy's config file, compared with session['user'] "
        "to leave out another account's strategies"
    ),
}


@dataclass(frozen=True, order=True)
class AccountRead:
    """One account key read from something other than the session."""

    path: str
    function: str
    key: str
    line: int

    @property
    def entry(self) -> tuple[str, str, str]:
        return (self.path, self.function, self.key)


def _is_session(node: ast.expr) -> bool:
    if isinstance(node, ast.Name):
        return node.id == "session"
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "session"
        and isinstance(node.value, ast.Name)
        and node.value.id == "flask"
    )


def _is_account_key(key: str) -> bool:
    return key.lower().replace("_", "").replace("-", "") in ACCOUNT_KEYS


class _AccountReads(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self.path = path
        self.scope: list[str] = []
        self.found: list[AccountRead] = []

    def _enter(self, node: ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) -> None:
        self.scope.append(node.name)
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = _enter
    visit_AsyncFunctionDef = _enter
    visit_ClassDef = _enter

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Attribute) and func.attr in KEY_READERS and node.args:
            self._check(func.value, node.args[0], node.lineno)
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript) -> None:
        if isinstance(node.ctx, ast.Load):
            self._check(node.value, node.slice, node.lineno)
        self.generic_visit(node)

    def _check(self, receiver: ast.expr, key: ast.expr, line: int) -> None:
        if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
            return
        if _is_account_key(key.value) and not _is_session(receiver):
            function = ".".join(self.scope) or "<module>"
            self.found.append(AccountRead(self.path, function, key.value, line))


def account_reads(source: str, path: str) -> list[AccountRead]:
    reads = _AccountReads(path)
    reads.visit(ast.parse(source, filename=path))
    return reads.found


def _scan_blueprints() -> list[AccountRead]:
    found: list[AccountRead] = []
    for file in sorted(BLUEPRINTS.rglob("*.py")):
        path = file.relative_to(REPO_ROOT).as_posix()
        found += account_reads(file.read_text(encoding="utf-8"), path)
    return found


def test_no_blueprint_takes_the_account_from_the_request():
    unexpected = sorted(read for read in _scan_blueprints() if read.entry not in ALLOWED)

    assert unexpected == [], (
        "These read an account from the request instead of session['user']:\n"
        + "\n".join(f"  {r.path}:{r.line} {r.function} reads {r.key!r}" for r in unexpected)
        + "\nTake the account from session['user']. A route that must read it from the "
        "request (a sign-in or setup form) goes in ALLOWED with its reason."
    )


def test_every_allowed_read_still_exists():
    present = {read.entry for read in _scan_blueprints()}

    assert sorted(set(ALLOWED) - present) == [], "Remove these entries from ALLOWED"


def test_the_scan_finds_an_account_read_however_it_is_written():
    source = """
def straight():
    return request.json.get("user_id")

def from_the_form():
    return request.form["username"]

def from_the_query():
    return request.args.getlist("userId")

def through_a_name():
    body = request.get_json(silent=True) or {}
    return body["User-Name"]

def through_a_helper(payload):
    return payload.pop("uid", None)

class Page:
    def post(self):
        return request.values.get("email")

def from_the_session():
    return session.get("user"), session["user"], flask.session.pop("user", None)

def not_an_account():
    return request.json.get("mode"), request.form["name"], body.get(key)
"""
    found = [(read.function, read.key) for read in account_reads(source, "example.py")]

    assert found == [
        ("straight", "user_id"),
        ("from_the_form", "username"),
        ("from_the_query", "userId"),
        ("through_a_name", "User-Name"),
        ("through_a_helper", "uid"),
        ("Page.post", "email"),
    ]
