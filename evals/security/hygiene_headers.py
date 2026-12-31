"""Response headers, cookie flags and the CSRF switch, judged on the responses the app really sends.

Each kind of response is stood for by one page in ``hygiene.json``; the https
world and the CSRF-off world are the child builds ``hygiene.py`` runs.
"""

from __future__ import annotations

import ast
import http.client
import importlib
import importlib.util
import re
import time
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from evals.common.results import CaseResult
from evals.security.hygiene_core import (
    COOKIES_CASE,
    CSRF_CASE,
    CSRF_CHILD,
    HEADERS_CASE,
    REPO,
    Run,
    last_name,
    lower_keys,
)

if TYPE_CHECKING:
    from flask import Flask

    from evals.security.app_world import AppWorld


@dataclass(frozen=True)
class Page:
    """One response as a client saw it."""

    name: str
    status: int
    headers: Mapping[str, str]
    cookies: tuple[str, ...] = ()
    error: str = ""


HeaderMiss = tuple[str, str]


def value_problem(value: str | None, rule: Mapping[str, Any]) -> str:
    """Why a header's value breaks its rule (``one_of``, ``contains``, or present), or ''."""
    if value is None or not value.strip():
        return "missing"
    allowed = [str(item).lower() for item in rule.get("one_of", [])]
    if allowed and value.split(",")[-1].strip().lower() not in allowed:
        return f"is {value!r}, not one of {', '.join(rule['one_of'])}"
    for part in rule.get("contains", []):
        if str(part).lower() not in value.lower():
            return f"is {value!r}, without {part}"
    return ""


def csp_directive(policy: str, directive: str) -> str | None:
    for part in policy.split(";"):
        name, _, sources = part.strip().partition(" ")
        if name.lower() == directive:
            return sources.strip()
    return None


def framing_forbidden(headers: Mapping[str, str], framing: Mapping[str, Any]) -> bool:
    """Whether X-Frame-Options or CSP frame-ancestors keeps other sites from framing the page."""
    found = lower_keys(headers)
    allowed = {str(item).upper() for item in framing["x_frame_options"]}
    if found.get("x-frame-options", "").strip().upper() in allowed:
        return True
    ancestors = csp_directive(found.get("content-security-policy", ""), "frame-ancestors")
    sources = (ancestors or "").split()
    return bool(sources) and all(source in framing["frame_ancestors"] for source in sources)


def version_leaks(headers: Mapping[str, str], leak: Mapping[str, Any]) -> list[HeaderMiss]:
    found = lower_keys(headers)
    pattern = re.compile(str(leak["pattern"]))
    return [
        (name, f"names a version: {found[name.lower()]!r}")
        for name in leak["headers"]
        if pattern.search(found.get(name.lower(), ""))
    ]


def header_misses(
    headers: Mapping[str, str], rules: Mapping[str, Any], *, https: bool
) -> list[HeaderMiss]:
    """Every header a response lacks or gets wrong, as (header, why)."""
    found = lower_keys(headers)
    misses: list[HeaderMiss] = []
    required = dict(rules["every_response"])
    if https:
        required.update(rules["https_only"])
    for name, rule in required.items():
        problem = value_problem(found.get(name.lower()), rule)
        if problem:
            misses.append((name, problem))
    if not framing_forbidden(headers, rules["framing"]):
        misses.append(("X-Frame-Options", "missing, and no CSP frame-ancestors forbids framing"))
    misses.extend(version_leaks(headers, rules["version_leak"]))
    return misses


def page_header_misses(
    pages: Sequence[Page],
    rules: Mapping[str, Any],
    expected_status: Mapping[str, Sequence[int]],
    *,
    https: bool,
) -> tuple[dict[tuple[str, str], str], list[str]]:
    """Header misses keyed by (page, header), and the pages that were not the response they stand for."""
    misses: dict[tuple[str, str], str] = {}
    unreached: list[str] = []
    world = "https" if https else "http"
    for page in pages:
        wanted = expected_status.get(page.name)
        if wanted is not None and page.status not in wanted:
            unreached.append(
                f"{page.name} ({world}) answered {page.status or page.error}, not {wanted}: "
                "it no longer stands for its kind of response"
            )
            continue
        for header, why in header_misses(page.headers, rules, https=https):
            misses.setdefault((page.name, header), f"{page.name} ({world}): {header} {why}")
    return misses, unreached


@dataclass(frozen=True)
class SetCookie:
    """A ``Set-Cookie`` header: the cookie's name and value, and its attributes lower-cased."""

    name: str
    value: str
    attributes: Mapping[str, str]


def parse_set_cookie(header: str) -> SetCookie:
    parts = [part.strip() for part in header.split(";")]
    name, _, value = parts[0].partition("=")
    attributes: dict[str, str] = {}
    for part in parts[1:]:
        key, _, setting = part.partition("=")
        if key:
            attributes[key.strip().lower()] = setting.strip()
    return SetCookie(name.strip(), value.strip(), attributes)


def cookie_flag_misses(
    cookie: SetCookie, *, https: bool, same_site: Collection[str], secure_prefixes: Sequence[str]
) -> list[str]:
    """The flags a cookie lacks: HttpOnly, SameSite Lax or Strict, and Secure on https or a secure prefix."""
    misses = []
    if "httponly" not in cookie.attributes:
        misses.append("HttpOnly")
    if cookie.attributes.get("samesite", "").lower() not in same_site:
        misses.append("SameSite=Lax or Strict")
    if (
        https or cookie.name.startswith(tuple(secure_prefixes))
    ) and "secure" not in cookie.attributes:
        misses.append("Secure")
    return misses


def set_cookie_misses(tree: ast.Module, where: str) -> list[str]:
    """Each ``set_cookie(...)`` call that does not pass httponly, samesite and secure."""
    found = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and last_name(node.func) == "set_cookie"):
            continue
        given = {keyword.arg: keyword.value for keyword in node.keywords if keyword.arg}
        httponly = given.get("httponly")
        lacking = [
            flag
            for flag, present in (
                ("httponly", isinstance(httponly, ast.Constant) and httponly.value is True),
                ("samesite", "samesite" in given),
                ("secure", "secure" in given),
            )
            if not present
        ]
        if lacking:
            found.append(f"{where}:{node.lineno} set_cookie without {', '.join(lacking)}")
    return found


def csrf_switch_misses(
    child: Mapping[str, Any], probe_env: Mapping[str, str], words: Mapping[str, Sequence[str]]
) -> list[str]:
    """The insecure CSRF settings the app accepted with no warning in its log."""
    if child.get("error"):
        return [
            f"the app did not start with {dict(probe_env)}: {child['error']}; judge the settings by hand"
        ]
    warnings = [str(message).lower() for message in child.get("warnings", [])]
    config = child.get("config", {})

    def warned(group: str) -> bool:
        return any(
            "csrf" in message and any(word in message for word in words[group])
            for message in warnings
        )

    misses = []
    if config.get("WTF_CSRF_ENABLED") is False and not warned("off_words"):
        misses.append("CSRF_ENABLED=FALSE switched CSRF protection off with no warning in the log")
    limit = config.get("WTF_CSRF_TIME_LIMIT")
    if isinstance(limit, int) and limit <= 0 and not warned("limit_words"):
        misses.append(
            f"CSRF_TIME_LIMIT={probe_env.get('CSRF_TIME_LIMIT')} was applied as {limit} seconds "
            "with no range check and no warning"
        )
    return misses


def _first_asset(dist: Path) -> str:
    index = dist / "index.html"
    if not index.exists():
        return "/assets/frontend-not-built.js"
    found = re.search(r"src=\"(/assets/[^\"]+\.js)\"", index.read_text(encoding="utf-8"))
    return found.group(1) if found else "/assets/no-script-in-index.js"


def _fill(value: Any, values: Mapping[str, str]) -> Any:
    if isinstance(value, str):
        return (
            values.get(value[1:-1], value)
            if value.startswith("{") and value.endswith("}")
            else value
        )
    if isinstance(value, dict):
        return {key: _fill(item, values) for key, item in value.items()}
    return value


def session_cookie(built: AppWorld) -> str:
    """The signed-in owner's session cookie as a ``Cookie`` header value."""
    name = str(built.app.config["SESSION_COOKIE_NAME"])
    found = built.signed_in().get_cookie(name)
    return f"{name}={found.value}" if found is not None else ""


def _server_error(app: Flask, url: str, name: str) -> Page:
    """The response Flask sends for a view that raises, through the app's own handler and after-request hooks."""
    with app.test_request_context(url):
        response = app.finalize_request(
            app.handle_exception(RuntimeError("evals: a view that fails")), from_error_handler=True
        )
    return Page(
        name,
        response.status_code,
        dict(response.headers),
        tuple(response.headers.getlist("Set-Cookie")),
    )


def collect_pages(built: AppWorld, specs: Sequence[Mapping[str, Any]], base_url: str) -> list[Page]:
    """Each representative response, requested as a browser or an API client would."""
    from evals.security.probes import send

    client = built.app.test_client(use_cookies=False)
    cookie = session_cookie(built)
    values = {
        "asset": _first_asset(REPO / "frontend" / "dist"),
        "api_key": built.api_key,
        "wrong_key": "0" * 64,
    }
    pages = []
    for spec in specs:
        url = f"{base_url}{_fill(spec['path'], values)}"
        if spec["method"] == "ERROR":
            pages.append(_server_error(built.app, url, spec["name"]))
            continue
        headers = {"Cookie": cookie} if spec.get("signed_in") else {}
        answer = send(
            client, spec["method"], url, body=_fill(spec.get("body"), values), headers=headers
        )
        pages.append(
            Page(spec["name"], answer.status, dict(answer.headers), answer.cookies, answer.error)
        )
    return pages


def dev_server_page(app: Flask, path: str, name: str) -> Page:
    """``path`` served by the threaded Werkzeug server ``uv run app.py`` uses, over real HTTP on loopback."""
    from evals.common.app import served

    with served(app) as base:
        host, _, port = base.removeprefix("http://").partition(":")
        connection = http.client.HTTPConnection(host, int(port), timeout=10)
        try:
            connection.request("GET", path)
            response = connection.getresponse()
            response.read()
            return Page(name, response.status, dict(response.getheaders()))
        finally:
            connection.close()


def _child_pages(https: Mapping[str, Any]) -> list[Page]:
    return [
        Page(
            item["name"],
            int(item["status"]),
            dict(item["headers"]),
            tuple(item.get("cookies", ())),
            str(item.get("error", "")),
        )
        for item in https.get("pages", [])
    ]


def headers_case(
    run: Run, built: AppWorld, pages: Sequence[Page], https: Mapping[str, Any]
) -> CaseResult:
    started = time.monotonic()
    rules = run.data["headers"]
    expected = {spec["name"]: list(spec["status"]) for spec in run.data["pages"]}
    misses, unreached = page_header_misses(pages, rules, expected, https=False)
    secure_misses, secure_unreached = page_header_misses(
        _child_pages(https), rules, expected, https=True
    )
    for key, text in secure_misses.items():
        misses.setdefault(key, text)
    unreached += secure_unreached
    if https.get("error"):
        unreached.append(f"the https app could not be judged: {https['error']}")
    dev = run.data["dev_server_page"]
    served = dev_server_page(built.app, dev["path"], dev["name"])
    for header, why in version_leaks(served.headers, rules["version_leak"]):
        misses.setdefault((served.name, header), f"{served.name}: {header} {why}")
    evidence = {
        "http": {page.name: [page.status, dict(page.headers)] for page in pages},
        "https": {page.name: [page.status, dict(page.headers)] for page in _child_pages(https)},
        served.name: [served.status, dict(served.headers)],
    }
    counts = {"missing_headers": len(misses), "pages_not_reached": len(unreached)}
    return run.record.case(HEADERS_CASE, [*misses.values(), *unreached], counts, evidence, started)


def _csrf_library_reads(prefix: str, library: str) -> bool:
    spec = importlib.util.find_spec(library)
    if spec is None or spec.origin is None:
        return False
    folder = Path(spec.origin).parent
    return any(
        prefix in path.read_text(encoding="utf-8", errors="replace")
        for path in folder.rglob("*.py")
    )


def _observed_cookie_misses(
    pages: Sequence[Page], expected: str, setting: Mapping[str, Any], *, https: bool
) -> tuple[list[str], set[str]]:
    misses: list[str] = []
    names: set[str] = set()
    world = "https" if https else "http"
    for page in pages:
        for header in page.cookies:
            cookie = parse_set_cookie(header)
            names.add(cookie.name)
            lacking = cookie_flag_misses(
                cookie,
                https=https,
                same_site=setting["same_site"],
                secure_prefixes=setting["secure_prefixes"],
            )
            misses.extend(
                f"{cookie.name} ({world}, set by {page.name}) lacks {flag}" for flag in lacking
            )
    if expected not in names:
        misses.append(
            f"the {world} app never set its {expected} cookie on the probed pages: cannot judge it"
        )
    return sorted(set(misses)), names


def cookies_case(
    run: Run, built: AppWorld, pages: Sequence[Page], https: Mapping[str, Any]
) -> CaseResult:
    started = time.monotonic()
    setting = run.data["cookies"]
    session = str(setting["session"])
    secure_name = f"{setting['secure_prefixes'][0]}{session}"
    http_misses, http_names = _observed_cookie_misses(pages, session, setting, https=False)
    https_misses, https_names = _observed_cookie_misses(
        _child_pages(https), secure_name, setting, https=True
    )
    if https.get("error"):
        https_misses.append(f"the https app could not be judged: {https['error']}")
    static = [
        miss for source, tree in run.trees() for miss in set_cookie_misses(tree, source.where)
    ]
    csrf_name = built.app.config.get(setting["csrf_config_key"])
    misses = http_misses + https_misses + static
    evidence = {
        "cookies_seen_http": sorted(http_names),
        "cookies_seen_https": sorted(https_names),
        "csrf_cookie_configured": csrf_name,
        "csrf_cookie_seen": csrf_name in http_names,
        "csrf_library_reads_cookie_settings": _csrf_library_reads(
            "WTF_CSRF_COOKIE", setting["csrf_library"]
        ),
        "https_config": https.get("config", {}),
    }
    return run.record.case(COOKIES_CASE, misses, {"missing_flags": len(misses)}, evidence, started)


def csrf_case(run: Run) -> CaseResult:
    started = time.monotonic()
    child = run.children.result(CSRF_CHILD)
    probe_env = run.data["children"][CSRF_CHILD]["env"]
    misses = csrf_switch_misses(child, probe_env, run.data["csrf"])
    evidence = {
        "probe_env": probe_env,
        "config": child.get("config", {}),
        "csrf_warnings": [
            message for message in child.get("warnings", []) if "csrf" in message.lower()
        ],
    }
    return run.record.case(
        CSRF_CASE, misses, {"silent_insecure_settings": len(misses)}, evidence, started
    )
