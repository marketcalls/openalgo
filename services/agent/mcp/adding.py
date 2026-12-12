"""Adding a custom connector in two steps: look at its address, then save it once it works.

The routes in ``blueprints/agent.py`` call these; the page is the two-step add
dialog of the Connectors section.

* :func:`probe` saves nothing. It checks the address as a save would, starts a
  session with no credentials, and says what it found: whether the server
  speaks MCP, whether it asks for a sign-in and which one it offers, and the
  name it gives itself.
* :func:`add` saves a connector that signs in with a key or not at all, only
  after a test with exactly those settings passed. Saved, it is switched on.
* :func:`start_sign_in` signs a new OAuth connector in before anything is
  saved, under the key it will have, and :func:`finish_sign_in` tests it with
  that sign-in and only then saves it, switched on. :func:`cancel_sign_in`
  forgets the sign-in.
* :func:`add` with ``sign_in_later`` saves an OAuth connector switched on and
  not signed in, after the probe found the server and its sign-in. It offers
  no tool until the trader signs in.
* :func:`add` with ``auto`` gets access with the trader's client ID and
  secret, tests the connector with it, and saves both only when it answers.

Security invariants
-------------------

* Nothing is saved before the connector answered with the chosen settings,
  except a connector saved to sign in later, which sends nothing but its
  sign-in until the trader signs in.
* A pending sign-in lives in this process only, for the browser session that
  started it, and no longer than its sign-in may take. Its header values and
  client secret are never returned, and a sign-in that is not finished is
  forgotten.
* A pending sign-in whose sign-in ended without signing in (refused, failed,
  cancelled or expired) holds its connector's name only until the next
  attempt under that name, whatever its browser did after.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from services.agent.mcp import client as mcp_client
from services.agent.mcp import oauth, oauth_store, registry, store
from services.agent.mcp.oauth_store import StoreUnavailable
from services.agent.mcp.registry import CUSTOM_CALL_DEADLINE_S, McpServerSpec
from services.agent.mcp.store import StoreError
from utils import real_threading
from utils.logging import get_logger

logger = get_logger(__name__)

__all__ = [
    "NOT_MCP",
    "add",
    "cancel_sign_in",
    "finish_sign_in",
    "probe",
    "reset",
    "start_sign_in",
    "trial",
]

#: How long a sign-in started for a connector not saved yet is kept.
PENDING_LIFETIME_S = oauth.FLOW_LIFETIME_S + 60.0

NOT_MCP = (
    "This address did not answer as an MCP server. Check that it is the server's MCP address, "
    "often ending in /mcp."
)


@dataclass
class _Pending:
    owner: str = field(repr=False)
    draft: store.CustomDraft
    expires_at: float


_lock = real_threading.Lock()
_pending: dict[str, _Pending] = {}
_finishing: set[str] = set()

_ENDED_UNSIGNED = frozenset({oauth.FAILED, oauth.CANCELLED, oauth.EXPIRED})


def reset() -> None:
    """Forget every new connector's sign-in in memory. For tests."""
    with _lock:
        _pending.clear()
        _finishing.clear()


def _host(url: str) -> str:
    try:
        return urlsplit(url).hostname or ""
    except ValueError:
        return ""


def _spec(
    key: str, title: str, url: str, *, oauth_on: bool, headers: tuple[str, ...]
) -> McpServerSpec:
    return McpServerSpec(
        key=key,
        title=title,
        url=url,
        description="",
        use_for="",
        call_deadline_s=CUSTOM_CALL_DEADLINE_S,
        loopback_http=True,
        header_names=headers,
        oauth=oauth_on,
    )


def _check(
    key: str, title: str, url: str, *, oauth_on: bool, headers: Mapping[str, str]
) -> mcp_client.ServerCheck:
    refusal = store.address_refusal(url)
    if refusal is not None:
        return mcp_client.ServerCheck(key=key, title=title, ok=False, latency_ms=0, message=refusal)
    spec = _spec(key, title, url, oauth_on=oauth_on, headers=tuple(headers))
    try:
        return mcp_client.trial_client(spec, headers).check()
    except Exception:
        logger.exception("The test of a new MCP connector raised")
        return mcp_client.ServerCheck(key=key, title=title, ok=False, latency_ms=0, message=NOT_MCP)


def trial(key: str, title: str, url: str, *, headers: Mapping[str, str]) -> mcp_client.ServerCheck:
    """Test a connector with header values that are not saved, signing in with none."""
    return _check(key, title, url, oauth_on=False, headers=headers)


def probe(url: Any) -> dict[str, Any]:
    """Look at an address without saving anything. See :func:`look`."""
    return look(url)[0]


_CREDENTIAL_REFUSALS = frozenset({401, 403})


def _refused_for_want_of_a_credential(check: mcp_client.ServerCheck) -> bool:
    """Whether the server turned a request away because it carried no credential."""
    return not check.ok and check.status in _CREDENTIAL_REFUSALS


def _sign_in_offered(url: str, check: mcp_client.ServerCheck) -> oauth.AuthMetadata | None:
    """The OAuth sign-in a refusal points to, looked for only where it may mean one."""
    if not oauth.needs_sign_in_after(check.status, check.challenge):
        return None
    try:
        return oauth.discover(url, check.challenge or None)
    except Exception:
        logger.warning("Sign-in discovery for a new MCP connector raised", exc_info=True)
        return None


def look(url: Any) -> tuple[dict[str, Any], oauth.AuthMetadata | None]:
    """Look at an address without saving anything, and keep the sign-in found.

    Returns:
        ``({url, host, detected, registration, client_id_metadata_document,
        client_credentials, name, server_info}, metadata)``; the metadata is
        None unless the server asked for a sign-in it describes. ``detected``
        is ``oauth`` when the server asked for a browser sign-in it describes,
        ``auto`` when it only gives apps their own access with a client ID and
        secret, ``header`` when it refused with a 401 or 403 for want of a
        credential otherwise, and ``none`` when it answered. A 403 is looked
        into for a sign-in only when it offers Bearer, so a key server's 403
        starts no OAuth discovery. ``name`` is the server's own title or name,
        else its host.

    Raises:
        StoreError: The address is refused, or did not answer as MCP: any
            failure but a refusal for want of a credential.
    """
    checked = store.check_address(url)
    host = _host(checked)
    check = _check("probe", host or "server", checked, oauth_on=False, headers={})
    detected = store.AUTH_NONE
    registration = False
    metadata_document = False
    client_credentials = False
    meta = None
    if not check.ok:
        if not _refused_for_want_of_a_credential(check):
            raise StoreError(check.message or NOT_MCP, 422)
        meta = _sign_in_offered(checked, check)
        if meta is None:
            detected = store.AUTH_HEADER
        else:
            detected = store.AUTH_OAUTH if meta.browser else store.AUTH_AUTO
            registration = meta.browser and bool(meta.registration_endpoint)
            metadata_document = meta.browser and meta.client_id_metadata_document
            client_credentials = meta.client_credentials
    info = dict(check.server_info)
    found = {
        "url": checked,
        "host": host,
        "detected": detected,
        "registration": registration,
        "client_id_metadata_document": metadata_document,
        "client_credentials": client_credentials,
        "name": info.get("title") or info.get("name") or host,
        "server_info": info,
    }
    return found, meta


def _draft(body: Mapping[str, Any], method: str) -> store.CustomDraft:
    url = store.check_url(body.get("url"))
    title = body.get("title") or _host(url)
    key = body.get("key") or store.free_key(title)
    return store.check_custom(
        key=key,
        title=title,
        url=url,
        description=body.get("description") or "",
        use_for=body.get("use_for") or "",
        headers=body.get("headers") or {},
        auth_method=method,
    )


def _method(body: Mapping[str, Any]) -> str:
    method = body.get("auth_method")
    if method not in store.AUTH_METHODS:
        raise StoreError("Choose how OpenAlgo signs in: oauth, header or none.")
    return str(method)


def _save_tested(draft: store.CustomDraft, check: mcp_client.ServerCheck) -> store.ConnectorRow:
    """Save a draft whose test passed, record that test, and switch it on."""
    from services.agent.mcp import manage

    store.save_custom(draft)
    registry.invalidate()
    connector = registry.connector_by_key(draft.key)
    if connector is None:
        raise StoreError(
            "The connector was saved but could not be read back. Reload the page.", 500
        )
    manage.record_check(connector, check)
    store.set_enabled(draft.key, True)
    registry.invalidate()
    row = store.get_row(draft.key)
    if row is None:
        raise StoreError("That connector is not there any more.", 404)
    return row


def _add_auto(body: Mapping[str, Any]) -> store.ConnectorRow:
    draft = _draft(body, store.AUTH_AUTO)
    client = oauth.own_client(body.get("client"))
    if client is None or not client.secret:
        raise StoreError(oauth.NEEDS_SECRET)
    with _holding(draft.key):
        if store.get_row(draft.key) is not None:
            raise StoreError(f"A connector called {draft.key} already exists.", 409)
        access = oauth.fetch_client_access(draft.url, client)
        headers = {**draft.headers, "Authorization": access.authorization}
        check = _check(draft.key, draft.title, draft.url, oauth_on=False, headers=headers)
        if not check.ok:
            raise StoreError(check.message or NOT_MCP, 422)
        try:
            oauth.save_client_access(draft.key, access)
        except (StoreUnavailable, TimeoutError):
            raise StoreError(
                "OpenAlgo could not save the connector just now. Try again.", 503
            ) from None
        try:
            return _save_tested(draft, check)
        except StoreError:
            oauth_store.delete(draft.key)
            raise


def add(body: Mapping[str, Any]) -> store.ConnectorRow:
    """Add a connector that signs in with a key, not at all, later, or with Auto-connect.

    Args:
        body: ``{url, title?, key?, description?, use_for?, headers?,
            auth_method, sign_in_later?, client?, client_id_metadata_document?}``.
            ``oauth`` needs ``sign_in_later``; otherwise it goes through
            :func:`start_sign_in`. ``auto`` needs ``client: {id, secret}``.

    Raises:
        StoreError: A field is refused, or the server did not answer; nothing
            was saved.
        oauth.SignInError: Auto-connect got no access with that client.
    """
    method = _method(body)
    if method == store.AUTH_AUTO:
        return _add_auto(body)
    later = body.get("sign_in_later") is True
    if method == store.AUTH_OAUTH and not later:
        raise StoreError("Sign in first: a connector that signs in is saved once you have.", 409)
    if method != store.AUTH_OAUTH and later:
        raise StoreError("Only a connector that signs in with OAuth can sign in later.")
    draft = _draft(body, method)
    _clean_slate(draft.key)
    if later:
        found, meta = look(draft.url)
        if found["detected"] != store.AUTH_OAUTH or meta is None:
            raise StoreError(
                "This server did not ask for a sign-in OpenAlgo can start, so it cannot be "
                "saved to sign in later. Choose another sign-in method.",
                409,
            )
        if draft.headers:
            raise StoreError("A connector that signs in later sends no header of its own yet.")
        client = oauth.own_client(body.get("client"))
        document = body.get("client_id_metadata_document") is True
        if client is not None and document:
            raise StoreError("Choose one OAuth client.")
        store.save_custom(draft, enabled=True)
        try:
            oauth.require_sign_in(
                draft.key,
                draft.url,
                client=client,
                client_document=document,
                issuer=meta.issuer,
                token_endpoint=meta.token_endpoint,
            )
        except (StoreUnavailable, TimeoutError):
            store.delete_custom(draft.key)
            raise StoreError(
                "OpenAlgo could not save the connector just now. Try again.", 503
            ) from None
        registry.invalidate()
        row = store.get_row(draft.key)
        if row is None:
            raise StoreError("That connector is not there any more.", 404)
        return row
    check = _check(draft.key, draft.title, draft.url, oauth_on=False, headers=draft.headers)
    if not check.ok:
        if oauth.needs_sign_in_after(check.status, check.challenge):
            raise StoreError(
                f"{draft.title} refused the connection{' with that key' if draft.headers else ''}."
                " Check the sign-in method and try again.",
                422,
            )
        raise StoreError(check.message or NOT_MCP, 422)
    return _save_tested(draft, check)


def _forget(pending: _Pending) -> None:
    """Revoke and forget the sign-in of a connector that was not saved."""
    key, url = pending.draft.key, pending.draft.url
    try:
        oauth.forget(key)
        if store.get_row(key) is not None:
            return
        oauth.sign_out(key, url)
        oauth_store.delete(key)
    except Exception:
        logger.warning("Could not forget the sign-in of an MCP connector not saved", exc_info=True)


def _expired(_flow_id: str, pending: _Pending) -> bool:
    return pending.expires_at <= time.monotonic()


def _cannot_finish(flow_id: str, pending: _Pending) -> bool:
    """Whether ``pending`` can no longer save its connector: it expired, or signed nobody in."""
    if _expired(flow_id, pending):
        return True
    phase = oauth.sign_in_phase(pending.draft.key, flow_id)
    if phase is not None:
        return phase in _ENDED_UNSIGNED
    try:
        return oauth.auth_state(pending.draft.key, pending.draft.url) != oauth.STATE_SIGNED_IN
    except StoreUnavailable:
        return False


def _forget_where(ended: Callable[[str, _Pending], bool]) -> None:
    with _lock:
        held = list(_pending.items())
    over = [(flow, pending) for flow, pending in held if ended(flow, pending)]
    with _lock:
        released = [_pending.pop(flow) for flow, pending in over if _pending.get(flow) is pending]
    for pending in released:
        _forget(pending)


def _waiting_locked(key: str) -> bool:
    return any(item.draft.key == key for item in _pending.values())


def _clean_slate(key: str) -> None:
    """Drop a sign-in left under a key no connector holds, such as one a restart cut short."""
    with _holding(key):
        pass


@contextmanager
def _holding(key: str) -> Iterator[None]:
    """Hold ``key`` against every other add until the block ends.

    A sign-in left under ``key`` by no connector is dropped first.
    """
    _forget_where(_cannot_finish)
    with _lock:
        if key in _finishing:
            raise StoreError(
                "A connector with that name is being saved. Try again in a moment.", 409
            )
        if _waiting_locked(key):
            raise StoreError(
                "A sign-in for a connector with that name is waiting. Finish or cancel it first.",
                409,
            )
        _finishing.add(key)
    try:
        if store.get_row(key) is None:
            oauth_store.delete(key)
        yield
    finally:
        with _lock:
            _finishing.discard(key)


def start_sign_in(
    body: Mapping[str, Any], *, owner: str, origin: str, client_document: str | None = None
) -> dict[str, Any]:
    """Sign a new OAuth connector in before it is saved.

    Args:
        body: As :func:`add` takes, with ``auth_method`` ``oauth`` and,
            optionally, ``client: {id, secret?}`` for the trader's own OAuth
            client.
        owner: The browser session's sign-in owner token.
        origin: Where the browser comes back.
        client_document: OpenAlgo's client ID metadata document address, to
            sign in as that client.

    Returns:
        ``{key, sign_in}``: the key the connector will be saved under and the
        sign-in's status, whose ``flow_id`` finishes or cancels it.

    Raises:
        StoreError: A field is refused, or a sign-in under that key is waiting.
        oauth.SignInError: The server cannot be signed in to.
    """
    if _method(body) != store.AUTH_OAUTH:
        raise StoreError("Only a connector that signs in with OAuth signs in before it is saved.")
    draft = _draft(body, store.AUTH_OAUTH)
    client = oauth.own_client(body.get("client"))
    if client is not None and client_document:
        raise StoreError("Choose one OAuth client.")
    _clean_slate(draft.key)
    status = oauth.start(
        draft.key,
        draft.url,
        owner=owner,
        origin=origin,
        client=client,
        title=draft.title,
        client_document=client_document,
    )
    with _lock:
        _pending[status["flow_id"]] = _Pending(
            owner=owner, draft=draft, expires_at=time.monotonic() + PENDING_LIFETIME_S
        )
    return {"key": draft.key, "sign_in": status}


def _take(flow_id: str, owner: str) -> _Pending:
    """Take a waiting sign-in to finish or cancel it; release its key with :func:`_release`."""
    _forget_where(_expired)
    with _lock:
        pending = _pending.get(str(flow_id))
        if pending is None or pending.owner != owner:
            raise StoreError("That sign-in is no longer waiting in this browser. Start again.", 404)
        if pending.draft.key in _finishing:
            raise StoreError(
                "A connector with that name is being saved. Try again in a moment.", 409
            )
        _finishing.add(pending.draft.key)
        return _pending.pop(str(flow_id))


def _release(pending: _Pending) -> None:
    with _lock:
        _finishing.discard(pending.draft.key)


def finish_sign_in(flow_id: str, *, owner: str) -> store.ConnectorRow:
    """Test a new connector with its sign-in, and save it switched on when it answers.

    Raises:
        StoreError: The sign-in did not finish, or the server did not answer
            with it; nothing is saved and the sign-in is forgotten.
    """
    pending = _take(flow_id, owner)
    try:
        return _finish(pending)
    finally:
        _release(pending)


def _finish(pending: _Pending) -> store.ConnectorRow:
    draft = pending.draft
    try:
        state = oauth.auth_state(draft.key, draft.url)
    except StoreUnavailable:
        state = oauth.STATE_NONE
    if state != oauth.STATE_SIGNED_IN:
        _forget(pending)
        raise StoreError("The sign-in did not finish, so nothing was saved. Start again.", 409)
    check = _check(draft.key, draft.title, draft.url, oauth_on=True, headers=draft.headers)
    if not check.ok:
        _forget(pending)
        raise StoreError(check.message or NOT_MCP, 422)
    try:
        return _save_tested(draft, check)
    except StoreError:
        _forget(pending)
        raise


def cancel_sign_in(flow_id: str, *, owner: str) -> None:
    """Stop a new connector's sign-in and forget it. Nothing was saved."""
    pending = _take(flow_id, owner)
    try:
        try:
            oauth.cancel(pending.draft.key, str(flow_id), owner)
        except oauth.SignInError:
            pass
        _forget(pending)
    finally:
        _release(pending)
