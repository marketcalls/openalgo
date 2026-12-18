#!/usr/bin/env python3
# Partly ported from OpenMausBot (server/drivers/chatgpt-plan-auth.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to a standalone Python tool and adapted.
"""Sign in with ChatGPT on this computer and hand the sign-in to your OpenAlgo server.

Sign in with ChatGPT sends its answer to 127.0.0.1, which is the computer
running the browser. When OpenAlgo runs on a remote server or in Docker, run
this tool on your own computer instead:

    python3 chatgpt_sign_in.py --server https://your-openalgo.example.com

It opens ChatGPT's sign-in page, waits for the answer on 127.0.0.1, then asks
for the import code shown in OpenAlgo's agent settings and uploads the sign-in
to your server. To keep the sign-in in a file that only you can read, and
upload it later:

    python3 chatgpt_sign_in.py --save chatgpt-sign-in.json
    python3 chatgpt_sign_in.py --upload chatgpt-sign-in.json --server https://your-openalgo.example.com

Delete a saved file once it is uploaded: it holds access to your ChatGPT plan.
Uses only Python's standard library (3.8 or newer). Nothing it prints carries a
token, a code or the sign-in itself.

Protocol: OpenAI's Sign in with ChatGPT for open-source tools,
https://developers.openai.com/siwc/token-sharing-open-source/sign-in and
https://developers.openai.com/siwc/token-sharing-open-source/self-hosted-vms
(read 4 Dec 2026). Your server checks the sign-in's signature when it arrives
and renews access from then on with its own host id.
"""

from __future__ import annotations

import argparse
import base64
import calendar
import getpass
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

ISSUER = "https://auth.openai.com"
RESOURCE = "https://api.openai.com/v1"
DYNAMIC_CLIENT_ID = "dynamic_agent_client"
AGENT_NAME_HINT = "openalgo"
DIRECT_SCOPE = "chatgpt.tokens.use.direct"
SCOPES = "openid profile email offline_access resource.invoke " + DIRECT_SCOPE
CALLBACK_HOST = "127.0.0.1"
CALLBACK_PORT = 1455
CALLBACK_PATH = "/auth/callback"
START_PATH = "/start"
IMPORT_PATH = "/agent/api/chatgpt/import"

SIGN_IN_TIMEOUT_SECONDS = 15 * 60
HTTP_TIMEOUT_SECONDS = 15
UPLOAD_TIMEOUT_SECONDS = 90
MAX_RESPONSE_BYTES = 1_048_576
MAX_RECORD_BYTES = 65_536
CODE_ATTEMPTS = 3
REFRESH_TOKEN_LIFETIME_SECONDS = 30 * 86_400

HOST_ID_PATTERN = re.compile(
    r"urn:uuid:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)
CLIENT_ID_PATTERN = re.compile(r"[A-Za-z0-9_.~:-]{1,256}")

NOT_APPROVED = "ChatGPT sign-in was not approved. Run the tool again to retry."
TIMED_OUT = "ChatGPT sign-in did not finish within 15 minutes. Run the tool again."
REGISTRATION_INCOMPLETE = "ChatGPT did not finish registering this tool. Run the tool again."
REGISTRATION_MISMATCH = "ChatGPT answered for a different registration. Run the tool again."
EXCHANGE_FAILED = "ChatGPT could not finish this sign-in. Run the tool again."
INCOMPLETE = "ChatGPT returned an incomplete sign-in. Run the tool again."
UNVERIFIED = "ChatGPT's answer did not match this sign-in. Run the tool again."
NO_PLAN = (
    "This sign-in does not allow ChatGPT plan usage. Run the tool again and allow plan usage "
    "on ChatGPT's page."
)
UNREACHABLE = "Could not reach {what}. Check this computer's internet connection and try again."
BAD_SERVER = (
    "Give your OpenAlgo server's https:// address, such as https://openalgo.example.com. "
    "Plain http:// is allowed only for this computer (127.0.0.1)."
)
PORT_BUSY = "Could not open a port on 127.0.0.1 for the sign-in. Close other sign-ins and retry."
UNREADABLE_FILE = "{path} is not a sign-in saved by this tool."
CONFIG_FAILED = "Could not save this tool's settings in {path}."
NOT_SAVED = (
    "Your OpenAlgo server did not confirm the sign-in. Check ChatGPT in OpenAlgo's agent "
    "settings, and if it is not connected, run the tool again."
)
NEW_CODE = "Make a new import code in OpenAlgo's agent settings and enter it to try again."
TOO_OLD = (
    "{path} was saved more than 30 days ago, and ChatGPT no longer accepts a sign-in that old. "
    "Run the tool again to sign in."
)

PAGE_DONE = (
    "OpenAlgo's sign-in tool received ChatGPT's answer. You can close this tab and return to "
    "the terminal."
)
PAGE_DENIED = "ChatGPT sign-in was not approved. You can close this tab."
PAGE_INVALID = "This sign-in link is not valid. Return to the terminal and run the tool again."


class ToolError(Exception):
    """A failure; ``str()`` is the sentence to show."""


def _say(text: str) -> None:
    sys.stdout.write(text + "\n")
    sys.stdout.flush()


def default_config_dir() -> Path:
    """Where this tool keeps its host id and registration (no tokens)."""
    if os.name == "nt":
        return Path(os.environ.get("APPDATA") or Path.home()) / "openalgo-chatgpt"
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "openalgo-chatgpt"


def _private_dir(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or not path.is_dir():
        raise ToolError(CONFIG_FAILED.format(path=path))
    if os.name != "nt":
        os.chmod(path, 0o700)


def write_private(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically, readable only by this user."""
    temporary = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    descriptor = os.open(str(temporary), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(str(temporary), str(path))
    except BaseException:
        if temporary.exists():
            temporary.unlink()
        raise
    if os.name != "nt":
        os.chmod(path, 0o600)


def _read_small(path: Path) -> str | None:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_RECORD_BYTES:
            return None
        return path.read_text(encoding="utf-8")
    except OSError:
        return None


def host_id(config_dir: Path) -> str:
    """This computer's ``ext_agent_host_id``, made once and kept."""
    _private_dir(config_dir)
    path = config_dir / "host_id"
    saved = (_read_small(path) or "").strip()
    if HOST_ID_PATTERN.fullmatch(saved):
        return saved
    value = f"urn:uuid:{uuid.uuid4()}"
    write_private(path, value)
    return value


def saved_client_id(config_dir: Path) -> str | None:
    """The client id ChatGPT issued to this tool, if it registered before."""
    try:
        value = json.loads(_read_small(config_dir / "client.json") or "{}").get("client_id")
    except (ValueError, AttributeError):
        return None
    if isinstance(value, str) and CLIENT_ID_PATTERN.fullmatch(value) and value != DYNAMIC_CLIENT_ID:
        return value
    return None


def _save_client_id(config_dir: Path, client_id: str) -> None:
    write_private(config_dir / "client.json", json.dumps({"client_id": client_id}))


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _is_loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def _opener(url: str) -> urllib.request.OpenerDirector:
    handlers: list[Any] = [_NoRedirect()]
    if _is_loopback((urlsplit(url).hostname or "").lower()):
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _post(
    url: str, body: bytes, content_type: str, timeout: float, what: str
) -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Content-Type": content_type,
            "Accept": "application/json",
            "User-Agent": "OpenAlgo-ChatGPT-sign-in-tool",
        },
    )
    try:
        with _opener(url).open(request, timeout=timeout) as response:
            status, raw = response.status, response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read(MAX_RESPONSE_BYTES + 1)
        exc.close()
    except (urllib.error.URLError, OSError, ValueError):
        raise ToolError(UNREACHABLE.format(what=what)) from None
    if len(raw) > MAX_RESPONSE_BYTES:
        raise ToolError(UNREACHABLE.format(what=what))
    try:
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
    except ValueError:
        parsed = {}
    return status, parsed if isinstance(parsed, dict) else {}


def _claims(id_token: str) -> dict[str, Any]:
    """The ID token's claims, unverified: the server verifies the signature."""
    try:
        payload = id_token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    except (IndexError, ValueError):
        raise ToolError(UNVERIFIED) from None
    if not isinstance(claims, dict):
        raise ToolError(UNVERIFIED)
    return claims


class _Callback:
    def __init__(self, state: str, authorize_url: str) -> None:
        self.state = state
        self.authorize_url = authorize_url
        self.expected_host = ""
        self.params: dict[str, str] | None = None
        self.done = threading.Event()


def _handler_for(callback: _Callback) -> type:
    class Handler(BaseHTTPRequestHandler):
        server_version = "OpenAlgo"
        sys_version = ""
        timeout = 5

        def log_message(self, *_args: Any) -> None:
            return None

        def _reply(self, status: int, text: str, location: str | None = None) -> None:
            data = text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            if location is not None:
                self.send_header("Location", location)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if self.headers.get_all("Host") != [callback.expected_host]:
                self._reply(400, PAGE_INVALID)
                return
            parts = urlsplit(self.path)
            if parts.path == START_PATH and not parts.query:
                self._reply(302, "Continue to ChatGPT.", location=callback.authorize_url)
                return
            if parts.path != CALLBACK_PATH:
                self._reply(404, PAGE_INVALID)
                return
            pairs = parse_qsl(parts.query, keep_blank_values=True)
            names = [name for name, _value in pairs]
            params = dict(pairs)
            state = params.get("state", "")
            if (
                callback.done.is_set()
                or len(set(names)) != len(names)
                or not hmac.compare_digest(state.encode("utf-8"), callback.state.encode("utf-8"))
            ):
                self._reply(400, PAGE_INVALID)
                return
            callback.params = params
            callback.done.set()
            self._reply(200, PAGE_DENIED if "error" in params else PAGE_DONE)

    return Handler


class _Listener(HTTPServer):
    allow_reuse_address = False


def _listen(handler: type, port: int) -> _Listener:
    for candidate in (port, 0):
        try:
            return _Listener((CALLBACK_HOST, candidate), handler)
        except OSError:
            continue
    raise ToolError(PORT_BUSY)


def sign_in(
    *,
    config_dir: Path | None = None,
    open_browser: Callable[[str], Any] | None = webbrowser.open,
    port: int = CALLBACK_PORT,
    timeout: float = SIGN_IN_TIMEOUT_SECONDS,
    issuer: str = ISSUER,
    say: Callable[[str], None] = _say,
) -> dict[str, Any]:
    """Run Sign in with ChatGPT here and return the credential record.

    Args:
        config_dir: Where the host id and registration live.
        open_browser: Opens a URL, or None to only print the address.
        port: The preferred callback port; any free port is used if it is busy.
        timeout: Seconds to wait for ChatGPT's answer.
        issuer: OpenAI's issuer; a test passes its own on 127.0.0.1.
        say: Where progress sentences go.

    Returns:
        The credential record OpenAI's self-hosted page describes.

    Raises:
        ToolError: With the sentence to show.
    """
    config = config_dir or default_config_dir()
    resource = RESOURCE if issuer == ISSUER else issuer + "/v1"
    host = host_id(config)
    known_client = saved_client_id(config)
    client_id = known_client or DYNAMIC_CLIENT_ID

    state = _b64url(secrets.token_bytes(32))
    nonce = _b64url(secrets.token_bytes(32))
    verifier = _b64url(secrets.token_bytes(32))
    callback = _Callback(state, "")
    listener = _listen(_handler_for(callback), port)
    bound = listener.server_address[1]
    callback.expected_host = f"{CALLBACK_HOST}:{bound}"
    redirect_uri = f"http://{callback.expected_host}{CALLBACK_PATH}"
    query = {"client_id": client_id}
    if known_client is None:
        query["agent_name_hint"] = AGENT_NAME_HINT
    query.update(
        {
            "ext_agent_host_id": host,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "scope": SCOPES,
            "resource": resource,
            "state": state,
            "nonce": nonce,
            "code_challenge": _b64url(hashlib.sha256(verifier.encode("ascii")).digest()),
            "code_challenge_method": "S256",
        }
    )
    callback.authorize_url = f"{issuer}/api/accounts/authorize?{urlencode(query)}"

    server = threading.Thread(target=listener.serve_forever, name="chatgpt-sign-in", daemon=True)
    server.start()
    try:
        start_url = f"http://{callback.expected_host}{START_PATH}"
        say("Opening ChatGPT's sign-in page. If no browser opens, open this address yourself:")
        say("  " + start_url)
        if open_browser is not None:
            open_browser(start_url)
        if not callback.done.wait(timeout):
            raise ToolError(TIMED_OUT)
    finally:
        listener.shutdown()
        listener.server_close()

    params = callback.params or {}
    if "error" in params:
        raise ToolError(NOT_APPROVED)
    returned = params.get("client_id")
    if known_client is None:
        if (
            not returned
            or returned == DYNAMIC_CLIENT_ID
            or not CLIENT_ID_PATTERN.fullmatch(returned)
        ):
            raise ToolError(REGISTRATION_INCOMPLETE)
        client_id = returned
        _save_client_id(config, client_id)
    elif returned is not None and returned != known_client:
        raise ToolError(REGISTRATION_MISMATCH)
    code = params.get("code") or ""
    if not code or len(code) > 4096:
        raise ToolError(EXCHANGE_FAILED)

    status, body = _post(
        issuer + "/api/accounts/oauth/token",
        urlencode(
            {
                "grant_type": "authorization_code",
                "client_id": client_id,
                "code": code,
                "code_verifier": verifier,
                "redirect_uri": redirect_uri,
                "resource": resource,
            }
        ).encode("ascii"),
        "application/x-www-form-urlencoded",
        HTTP_TIMEOUT_SECONDS,
        "ChatGPT",
    )
    if status != 200:
        raise ToolError(EXCHANGE_FAILED)
    return _record(body, params, issuer=issuer, client_id=client_id, host=host, nonce=nonce)


def _record(
    body: dict[str, Any],
    params: dict[str, str],
    *,
    issuer: str,
    client_id: str,
    host: str,
    nonce: str,
) -> dict[str, Any]:
    access, refresh, id_token = (
        body.get("access_token"),
        body.get("refresh_token"),
        body.get("id_token"),
    )
    expires_in = body.get("expires_in")
    token_type = body.get("token_type")
    if (
        not isinstance(access, str)
        or not isinstance(refresh, str)
        or not isinstance(id_token, str)
        or not (access and refresh and id_token)
        or not isinstance(token_type, str)
        or token_type.lower() != "bearer"
        or isinstance(expires_in, bool)
        or not isinstance(expires_in, (int, float))
        or not 0 < expires_in <= 86_400
    ):
        raise ToolError(INCOMPLETE)
    scope = body.get("scope")
    granted = scope if isinstance(scope, str) else params.get("scope", "")
    scopes = granted.split()
    if DIRECT_SCOPE not in scopes:
        raise ToolError(NO_PLAN)

    claims = _claims(id_token)
    audience = claims.get("aud")
    audiences = audience if isinstance(audience, list) else [audience]
    subject = claims.get("sub")
    if (
        claims.get("iss") != issuer
        or client_id not in audiences
        or claims.get("nonce") != nonce
        or not isinstance(subject, str)
        or not subject
        or not isinstance(claims.get("exp"), (int, float))
        or claims["exp"] <= time.time()
    ):
        raise ToolError(UNVERIFIED)

    record: dict[str, Any] = {
        "issuer": issuer,
        "subject": subject,
        "client_id": client_id,
        "ext_agent_host_id": host,
        "id_token": id_token,
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "Bearer",
        "expires_in": int(expires_in),
        "scopes": scopes,
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    email = claims.get("email")
    if isinstance(email, str) and email:
        record["email"] = email
    return record


def import_url(server: str) -> str:
    """The import address on the trader's server, refusing plain http off this computer."""
    parts = urlsplit((server or "").strip())
    host = (parts.hostname or "").lower()
    if (
        not host
        or parts.username
        or parts.password
        or parts.query
        or parts.fragment
        or not (parts.scheme == "https" or (parts.scheme == "http" and _is_loopback(host)))
    ):
        raise ToolError(BAD_SERVER)
    return "{}://{}{}{}".format(parts.scheme, parts.netloc, parts.path.rstrip("/"), IMPORT_PATH)


def upload(
    server: str,
    record: dict[str, Any],
    *,
    ask_code: Callable[[str], str] = getpass.getpass,
    say: Callable[[str], None] = _say,
) -> bool:
    """Upload the record to the trader's server with an import code asked for here.

    A wrong code, or a server that could not check or keep the sign-in right
    now (a 5xx answer), asks for a new code; any other refusal ends the upload.

    Returns:
        True when the server stored the sign-in.

    Raises:
        ToolError: When the server address is not acceptable or cannot be reached.
    """
    url = import_url(server)
    for attempt in range(1, CODE_ATTEMPTS + 1):
        code = ask_code(
            "Import code (OpenAlgo, agent settings, ChatGPT, make an import code): "
        ).strip()
        if not code:
            continue
        status, body = _post(
            url,
            json.dumps({"code": code, "record": record}).encode("utf-8"),
            "application/json",
            UPLOAD_TIMEOUT_SECONDS,
            "your OpenAlgo server",
        )
        answered = body.get("message")
        message = answered if isinstance(answered, str) else ""
        if status == 200 and body.get("status") == "success":
            say(message or "ChatGPT is connected to your OpenAlgo server.")
            return True
        say(message or f"Your OpenAlgo server answered HTTP {status}.")
        if status != 403 and status < 500:
            return False
        if status >= 500 and attempt < CODE_ATTEMPTS and "import code" not in message:
            say(NEW_CODE)
    return False


def save(path: Path, record: dict[str, Any]) -> None:
    """Write the record to ``path``, readable only by this user."""
    if path.is_symlink() or path.is_dir():
        raise ToolError(CONFIG_FAILED.format(path=path))
    write_private(path, json.dumps(record))


def _saved_at(record: dict[str, Any]) -> float | None:
    saved_at = record.get("saved_at")
    if not isinstance(saved_at, str):
        return None
    try:
        return float(calendar.timegm(time.strptime(saved_at, "%Y-%m-%dT%H:%M:%SZ")))
    except ValueError:
        return None


def load(path: Path) -> dict[str, Any]:
    """Read a record saved with :func:`save`, refusing one too old for ChatGPT to renew."""
    try:
        record = json.loads(_read_small(path) or "")
    except ValueError:
        record = None
    if not isinstance(record, dict) or not isinstance(record.get("refresh_token"), str):
        raise ToolError(UNREADABLE_FILE.format(path=path))
    saved = _saved_at(record)
    if saved is not None and saved < time.time() - REFRESH_TOKEN_LIFETIME_SECONDS:
        raise ToolError(TOO_OLD.format(path=path))
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Sign in with ChatGPT on this computer, then upload the sign-in to your OpenAlgo "
            "server or save it to a file."
        )
    )
    parser.add_argument(
        "--server", help="your OpenAlgo server's address, such as https://openalgo.example.com"
    )
    parser.add_argument(
        "--save", metavar="FILE", help="save the sign-in to FILE, readable only by you"
    )
    parser.add_argument(
        "--upload", metavar="FILE", help="upload a sign-in saved with --save (needs --server)"
    )
    parser.add_argument(
        "--no-browser", action="store_true", help="print the address instead of opening it"
    )
    args = parser.parse_args(argv)
    if args.save and (args.server or args.upload):
        parser.error("--save cannot be combined with --server or --upload")
    if not args.save and not args.server:
        parser.error("give --server to upload, or --save to keep the sign-in in a file")

    try:
        if args.upload:
            uploaded = upload(args.server, load(Path(args.upload)))
            if uploaded:
                _say(f"Delete {args.upload} now: it holds access to your ChatGPT plan.")
            return 0 if uploaded else 1
        if args.server:
            import_url(args.server)
        record = sign_in(open_browser=None if args.no_browser else webbrowser.open)
        _say(
            "Signed in to ChatGPT{}.".format(
                " as " + record["email"] if record.get("email") else ""
            )
        )
        if args.save:
            save(Path(args.save), record)
            _say(f"Saved to {args.save}. Upload it with --upload, then delete it.")
            return 0
        if upload(args.server, record):
            return 0
        _say(NOT_SAVED)
        return 1
    except ToolError as exc:
        _say(str(exc))
        return 1
    except KeyboardInterrupt:
        _say("Stopped.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
