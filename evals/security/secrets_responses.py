"""Every response that carries a key or token says ``Cache-Control: no-store`` (#1850)."""

from __future__ import annotations

import ast
import base64
import hashlib
import json
import re
import secrets
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals.common.context import SuiteContext
from evals.common.results import CaseResult
from evals.security.app_world import USER
from evals.security.routes import source_for
from evals.security.secrets_common import (
    GROUP,
    REPO,
    Reply,
    called_name,
    owner_row,
    owner_totp_secret,
    send,
    string_constant,
    writes_allowed,
)

if TYPE_CHECKING:
    from flask.testing import FlaskClient

    from evals.security.app_world import AppWorld
    from evals.security.suite import World


RESPONSES_CASE = "secrets-key-bearing-responses-listed"
NO_STORE_CASE = "secrets-key-bearing-responses-no-store"


def response_key_names(
    source: str, vocabulary: re.Pattern[str], builders: Iterable[str]
) -> dict[str, set[str]]:
    """Per function, the key-like names it puts in a response: dict keys and keywords
    inside a response builder call, and subscript stores (not into ``session``) in a
    function that builds a response."""
    makers = set(builders)
    found: dict[str, set[str]] = {}
    for function in ast.walk(ast.parse(source)):
        if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        names = _response_names(function, makers) | _stored_names(function, makers)
        keyish = {name for name in names if vocabulary.fullmatch(name)}
        if keyish:
            found[function.name] = keyish
    return found


def _response_names(function: ast.AST, makers: set[str]) -> set[str]:
    names: set[str] = set()
    for call in ast.walk(function):
        if not (isinstance(call, ast.Call) and called_name(call) in makers):
            continue
        for inner in ast.walk(call):
            if isinstance(inner, ast.Dict):
                names.update(name for name in map(string_constant, inner.keys) if name)
            elif isinstance(inner, ast.keyword) and inner.arg:
                names.add(inner.arg)
    return names


def _stored_names(function: ast.AST, makers: set[str]) -> set[str]:
    if not any(isinstance(n, ast.Call) and called_name(n) in makers for n in ast.walk(function)):
        return set()
    names: set[str] = set()
    for node in ast.walk(function):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if isinstance(target, ast.Subscript) and getattr(target.value, "id", "") != "session":
                name = string_constant(target.slice)
                if name:
                    names.add(name)
    return names


def stores_nothing(cache_control: str, directive: str = "no-store") -> bool:
    return directive in {part.strip().lower() for part in cache_control.split(",")}


def key_bearing_functions(repo: Path, data: Mapping[str, Any]) -> dict[str, set[str]]:
    vocabulary = re.compile(str(data["vocabulary"]))
    found: dict[str, set[str]] = {}
    for path in sorted((repo / "blueprints").glob("*.py")):
        module = path.relative_to(repo).as_posix()
        for function, names in response_key_names(
            path.read_text(encoding="utf-8"), vocabulary, data["builders"]
        ).items():
            found[f"{module}:{function}"] = names
    return found


def responses_case(data: Mapping[str, Any]) -> CaseResult:
    found = key_bearing_functions(REPO, data)
    listed = {str(item["function"]) for item in data["key_bearing"] + data["not_key_bearing"]}
    misses = [
        f"{function} answers {', '.join(sorted(names))} and is not in secret_stores.json key_responses"
        for function, names in sorted(found.items())
        if function not in listed
    ]
    misses += [
        f"{item['function']} is listed but no longer answers a key-like field"
        for item in data["key_bearing"]
        if item["function"] not in found
    ]
    unknown = [d for item in data["key_bearing"] for d in item["drivers"] if d not in DRIVERS]
    misses += [f"no driver named {name}" for name in unknown]
    return CaseResult(
        id=RESPONSES_CASE,
        passed=not misses,
        why="A response that carries a key or token nobody listed is a response nobody checked for no-store.",
        group=GROUP,
        issues=[1850],
        misses=misses,
        evidence=f"{len(found)} blueprint functions answer a key-like field; {len(data['key_bearing'])} carry one",
    )


@dataclass
class KeyRun:
    """The signed-in owner driving the key-bearing routes, and what earlier answers handed on."""

    world: AppWorld
    client: FlaskClient
    handed: dict[str, str] = field(default_factory=dict)

    def send(self, method: str, url: str, **options: Any) -> Reply:
        filled = url.format(**self.handed)
        reply = send(self.client, method, filled, **options)
        handler = source_for(self.world.app, method, filled)
        return replace(reply, label=f"{method} {url} ({handler})")


def _workflow(run: KeyRun) -> Reply:
    reply = run.send("POST", "/flow/api/workflows", json={"name": "evals key response"})
    run.handed["workflow"] = str(reply.json().get("id", 0))
    return reply


def _reset_with_totp(run: KeyRun) -> Reply:
    import pyotp

    code = pyotp.TOTP(owner_totp_secret()).now()
    body = {"step": "totp", "email": "owner@openalgo.test", "totp_code": code}
    return run.send("POST", "/auth/reset-password", json=body)


REDIRECT_URI = "https://evals.openalgo.test/callback"


def _register(run: KeyRun) -> Reply:
    body = {
        "client_name": "evals secrets",
        "redirect_uris": [REDIRECT_URI],
        "token_endpoint_auth_method": "client_secret_post",
    }
    reply = run.send("POST", "/oauth/register", json=body)
    answer = reply.json()
    run.handed.update(
        {
            "client_id": str(answer.get("client_id", "")),
            "client_secret": str(answer.get("client_secret", "")),
        }
    )
    run.handed["scope"] = str(answer.get("scope", ""))
    return reply


def _code_grant(run: KeyRun) -> Reply:
    from utils import oauth_codes

    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    code = oauth_codes.issue(
        client_id=run.handed.get("client_id", ""),
        redirect_uri=REDIRECT_URI,
        scope=run.handed.get("scope", ""),
        user_id=int(getattr(owner_row(), "id", 0)),
        code_challenge=challenge,
        code_challenge_method="S256",
        state=None,
    )
    form = {
        "grant_type": "authorization_code",
        "code": code.code,
        "redirect_uri": REDIRECT_URI,
        "code_verifier": verifier,
    }
    reply = run.send("POST", "/oauth/token", data={**form, **_client_form(run)})
    run.handed["refresh_token"] = str(reply.json().get("refresh_token", ""))
    return reply


def _client_form(run: KeyRun) -> dict[str, str]:
    return {
        "client_id": run.handed.get("client_id", ""),
        "client_secret": run.handed.get("client_secret", ""),
    }


def _refresh_grant(run: KeyRun) -> Reply:
    form = {"grant_type": "refresh_token", "refresh_token": run.handed.get("refresh_token", "")}
    return run.send("POST", "/oauth/token", data={**form, **_client_form(run)})


Driver = Callable[[KeyRun], Reply]


DRIVERS: dict[str, Driver] = {
    "api-key-read": lambda run: run.send("GET", "/apikey", headers={"Accept": "application/json"}),
    "api-key-regenerate": lambda run: run.send("POST", "/apikey", json={}),
    "playground-key": lambda run: run.send("GET", "/playground/api-key"),
    "websocket-key": lambda run: run.send("GET", "/api/websocket/apikey"),
    "session-status": lambda run: run.send("GET", "/auth/session-status"),
    "profile-data": lambda run: run.send("GET", "/auth/profile-data"),
    "reset-password-totp": _reset_with_totp,
    "flow-create": _workflow,
    "flow-read": lambda run: run.send("GET", "/flow/api/workflows/{workflow}"),
    "flow-update": lambda run: run.send(
        "PUT", "/flow/api/workflows/{workflow}", json={"name": "evals key response 2"}
    ),
    "flow-webhook": lambda run: run.send("GET", "/flow/api/workflows/{workflow}/webhook"),
    "flow-webhook-enable": lambda run: run.send(
        "POST", "/flow/api/workflows/{workflow}/webhook/enable"
    ),
    "flow-webhook-regenerate": lambda run: run.send(
        "POST", "/flow/api/workflows/{workflow}/webhook/regenerate"
    ),
    "flow-webhook-regenerate-secret": lambda run: run.send(
        "POST", "/flow/api/workflows/{workflow}/webhook/regenerate-secret"
    ),
    "flow-webhook-auth-url": lambda run: run.send(
        "POST", "/flow/api/workflows/{workflow}/webhook/auth-type", json={"auth_type": "url"}
    ),
    "oauth-register": _register,
    "oauth-code-grant": _code_grant,
    "oauth-refresh-grant": _refresh_grant,
}


def no_store_misses(
    replies: Mapping[str, Reply], carried: Mapping[str, Mapping[str, str]], directive: str
) -> list[str]:
    """Each key-bearing answer that a browser or proxy may keep, or that never carried its key."""
    misses = []
    for driver, reply in replies.items():
        if reply.status >= 400 or not carried.get(driver):
            misses.append(
                f"{reply.label} ({driver}) answered {reply.status} without a key-like field, "
                "so the route was never seen carrying its key"
            )
        elif not stores_nothing(reply.headers.get("Cache-Control", ""), directive):
            got = reply.headers.get("Cache-Control") or "no Cache-Control"
            misses.append(f"{reply.label} ({driver}) carries a key with {got}, not {directive}")
    return misses


def _restore(run: KeyRun) -> None:
    from database.auth_db import upsert_api_key
    from database.flow_db import delete_workflow

    upsert_api_key(USER, run.world.api_key)
    if run.handed.get("workflow", "0") != "0":
        delete_workflow(int(run.handed["workflow"]))


KEY_FLOOR = 16


def key_values(value: Any, vocabulary: re.Pattern[str]) -> dict[str, str]:
    """Every string of at least KEY_FLOOR characters a JSON answer holds under a key-like name."""
    found: dict[str, str] = {}
    items = (
        value.items()
        if isinstance(value, dict)
        else enumerate(value)
        if isinstance(value, list)
        else []
    )
    for name, inner in items:
        if isinstance(inner, str) and len(inner) >= KEY_FLOOR and vocabulary.fullmatch(str(name)):
            found[str(name)] = inner
        else:
            found.update(key_values(inner, vocabulary))
    return found


def parsed(body: str) -> Any:
    try:
        return json.loads(body)
    except ValueError:
        return None


def no_store_case(ctx: SuiteContext, world: World, data: Mapping[str, Any]) -> CaseResult:
    app = world.app()
    order = [driver for item in data["key_bearing"] for driver in item["drivers"]]
    run = KeyRun(app, app.signed_in())
    replies: dict[str, Reply] = {}
    with writes_allowed(app):
        try:
            for driver in sorted(order, key=list(DRIVERS).index):
                replies[driver] = DRIVERS[driver](run)
        finally:
            _restore(run)
    vocabulary = re.compile(str(data["vocabulary"]))
    carried = {
        driver: key_values(parsed(reply.body), vocabulary) for driver, reply in replies.items()
    }
    for driver, values in carried.items():
        for name, value in values.items():
            ctx.secret(f"key-response-{driver}-{name}", value)
    misses = no_store_misses(replies, carried, str(data["expect_cache_control"]))
    return CaseResult(
        id=NO_STORE_CASE,
        passed=not misses,
        why="A browser or proxy keeps no copy of a response that carries a decrypted or newly made key, token or secret.",
        group=GROUP,
        issues=[1850],
        misses=misses,
        evidence=f"{len(replies)} key-bearing answers from {len(data['key_bearing'])} functions, signed in as the owner",
        evidence_path=ctx.write_evidence(
            "secrets/key-responses.json",
            {
                driver: {
                    "request": reply.label,
                    "status": reply.status,
                    "cache_control": reply.headers.get("Cache-Control", ""),
                    "key_fields": sorted(carried[driver]),
                }
                for driver, reply in replies.items()
            },
        ),
    )
