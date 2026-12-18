"""The committed route inventory: every route of the app, classified, and how it is compared with the app.

``routes.json`` holds one entry per URL rule, keyed ``"<endpoint> <rule>"``:

- ``methods``: the methods it serves;
- ``auth``: one of :data:`evals.security.judge.KINDS`, with ``why`` when the
  kind needs a reason;
- ``csrf``: for a route with a write method, ``protected`` or ``exempt`` with
  ``csrf_why``;
- ``limits``: each method's rate limits, exactly as the limiter applies them;
- ``sensitive``: a route that takes a secret someone could guess (a password,
  a one-time code, a token in its address, an API key), which must be rate
  limited;
- ``refusal``: a refusal form other than the usual ones, when the route has one;
- ``probe``: what to send instead of the sample request when that would be
  refused before the credential check: a ``url``, a ``body``, ``form`` for a
  form-encoded body, or ``analyzer`` for a route that answers only in
  analyzer mode;
- ``issues``: the GitHub issues the route's cases guard against.

A ``why`` may name an entry of ``reasons`` instead of repeating a sentence.

Run ``python -m evals.security.inventory`` to add every route the app has and
the file lacks, with what the app shows of it and an empty ``why`` wherever a
person must write one; the suite fails until they do.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evals.security.judge import KINDS, NEEDS_REASON, REFUSAL_FORMS
from evals.security.routes import Route

HERE = Path(__file__).resolve().parent
INVENTORY = HERE / "routes.json"
CSRF_STATES = frozenset({"protected", "exempt"})


@dataclass(frozen=True)
class Inventory:
    reasons: Mapping[str, str]
    routes: Mapping[str, Mapping[str, Any]]
    sockets: Mapping[str, Mapping[str, Any]]

    def reason(self, text: str) -> str:
        """A ``why`` as a sentence: a named reason looked up, a sentence as written."""
        return self.reasons.get(text, text)


def load(path: Path = INVENTORY) -> Inventory:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return Inventory(
        reasons=dict(raw.get("reasons", {})),
        routes=dict(raw.get("routes", {})),
        sockets=dict(raw.get("socketio", {})),
    )


def _limits(route: Route) -> dict[str, list[str]]:
    return {method: list(found) for method, found in route.limits.items() if found}


def entry_problems(entry: Mapping[str, Any], route: Route, inventory: Inventory) -> list[str]:
    """Why an inventory entry does not describe ``route`` as the app serves it; empty when it does."""
    problems: list[str] = []
    if sorted(entry.get("methods", [])) != list(route.methods):
        problems.append(f"methods {entry.get('methods')} but the app serves {list(route.methods)}")
    kind = entry.get("auth")
    if kind not in KINDS:
        problems.append(f"auth {kind!r} is not one of {sorted(KINDS)}")
    if kind in NEEDS_REASON and not inventory.reason(str(entry.get("why", ""))).strip():
        problems.append(f"auth {kind} needs a written why")
    if route.unsafe_methods and kind != "shadowed":
        state = entry.get("csrf")
        if state not in CSRF_STATES:
            problems.append(f"serves {list(route.unsafe_methods)} but csrf is {state!r}")
        if state == "exempt" and not inventory.reason(str(entry.get("csrf_why", ""))).strip():
            problems.append("csrf is exempt with no csrf_why")
    if dict(entry.get("limits", {})) != _limits(route):
        problems.append(f"limits {entry.get('limits', {})} but the app applies {_limits(route)}")
    if entry.get("refusal") and entry["refusal"] not in REFUSAL_FORMS:
        problems.append(f"refusal {entry['refusal']!r} is not one of {sorted(REFUSAL_FORMS)}")
    if kind == "shadowed" and all(route.served_by.get(m) == route.endpoint for m in route.methods):
        problems.append("classified shadowed, but the app serves it")
    return problems


def stale(inventory: Inventory, routes: Iterable[Route]) -> list[str]:
    """Inventory entries for routes the app no longer has."""
    present = {route.key for route in routes}
    return sorted(key for key in inventory.routes if key not in present)


def unsafe_limit_missing(entry: Mapping[str, Any], route: Route) -> list[str]:
    """The methods of a sensitive route that carry no rate limit."""
    if not entry.get("sensitive"):
        return []
    methods = route.unsafe_methods or route.methods
    return [method for method in methods if not route.limits.get(method)]


def inferred_auth(route: Route, wrappers: Iterable[str]) -> str:
    """A first guess at a new route's kind from its decorators, for a person to confirm."""
    chain = " ".join(wrappers)
    if all(route.served_by.get(m) not in (route.endpoint, None) for m in route.methods):
        return "shadowed"
    if "session_or_device" in chain:
        return "session_or_device"
    if "device_only" in chain:
        return "device"
    if "check_session_validity" in chain or "check_signed_in" in chain:
        return "session"
    if route.rule.startswith("/api/v1/"):
        return "api_key"
    return "public"


def draft_entry(route: Route, kind: str, csrf_refused: Mapping[str, bool]) -> dict[str, Any]:
    entry: dict[str, Any] = {"methods": list(route.methods), "auth": kind}
    if kind in NEEDS_REASON:
        entry["why"] = ""
    if route.unsafe_methods and kind != "shadowed":
        protected = all(csrf_refused.get(m, False) for m in route.unsafe_methods)
        entry["csrf"] = "protected" if protected else "exempt"
        if not protected:
            entry["csrf_why"] = ""
    limits = _limits(route)
    if limits:
        entry["limits"] = limits
    return entry


def dumps(reasons: Mapping[str, str], routes: Mapping[str, Any], sockets: Mapping[str, Any]) -> str:
    """The inventory as text: one route a line, sorted, so a diff shows one line per change."""
    lines = ["{", '  "reasons": {']
    reason_lines = [
        f"    {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}"
        for k, v in sorted(reasons.items())
    ]
    lines.append(",\n".join(reason_lines))
    lines.append("  },")
    lines.append('  "socketio": {')
    socket_lines = [f"    {json.dumps(k)}: {json.dumps(v)}" for k, v in sorted(sockets.items())]
    lines.append(",\n".join(socket_lines))
    lines.append("  },")
    lines.append('  "routes": {')
    route_lines = [
        f"    {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}"
        for k, v in sorted(routes.items())
    ]
    lines.append(",\n".join(route_lines))
    lines.append("  }")
    lines.append("}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    """Add the routes the app has and the inventory lacks; report the stale ones."""
    import tempfile

    from evals.common.world import prepare

    args = sys.argv[1:] if argv is None else argv
    with tempfile.TemporaryDirectory(
        prefix="openalgo-eval-inventory-", ignore_cleanup_errors=True
    ) as scratch:
        prepare(Path(scratch))
        from evals.security.route_checks import draft

        added, gone = draft(INVENTORY, write="--check" not in args, root=Path(scratch))
    sys.stdout.write(f"{len(added)} routes added, {len(gone)} stale\n")
    for key in added:
        sys.stdout.write(f"  added {key}\n")
    for key in gone:
        sys.stdout.write(f"  stale {key}\n")
    return 1 if (added or gone) and "--check" in args else 0


if __name__ == "__main__":
    raise SystemExit(main())
