"""Pure verdicts on what a probe saw: was the request refused, and was it refused for CSRF.

Nothing here sends a request. Each function takes an :class:`Answer` and says
whether it is the refusal the route's classification promises, so the rules
are tested on their own and a reader can see exactly what counts.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit

from evals.security.probes import Answer

#: Where a refused browser request is sent to sign in.
SIGN_IN_PATHS = frozenset({"/login", "/auth/login"})
#: A refusal that names a missing or wrong credential.
REFUSED_STATUSES = frozenset({401, 403})
#: How a route answers an unknown token in its URL: as a page that does not exist.
NOT_FOUND = 404
#: Body fields a refusal that answers 200 may carry; anything else would be data.
_REFUSAL_FIELDS = frozenset(
    {
        "status",
        "message",
        "error",
        "reason",
        "authenticated",
        "connected",
        "healthy",
        "safe",
        "data_fresh",
        "subscriptions",
        "result",
    }
)

#: The auth kinds a route may be classified as, and what proves each.
KINDS: Mapping[str, str] = {
    "session": "a request with no session cookie is refused",
    "session_or_device": "a request with neither a session nor a device token is refused",
    "device": "a request without a valid device token is refused",
    "api_key": "a request with no key, or a wrong key in an otherwise valid body, is refused",
    "bearer": "a request with no bearer token, or a wrong one, is refused",
    "webhook_secret": "a request with a wrong secret in its URL or header is refused",
    "oauth_client": "a request without the client's credentials is refused",
    "broker_callback": "a broker's answer with no login started here is refused",
    "import_code": "a request with a wrong one-time code is refused",
    "public": "answers anyone, for the reason written beside it",
    "shadowed": "never served: an earlier rule with the same path answers it",
}
#: Kinds whose mechanism is not obvious from the name, so the inventory says why.
NEEDS_REASON = frozenset(
    {"public", "webhook_secret", "oauth_client", "broker_callback", "import_code", "shadowed"}
)
#: Refusal forms a route may declare besides the usual ones: an error body
#: with no data under a 200, or a redirect to a page that names the error.
REFUSAL_FORMS = frozenset({"error-body-200", "error-redirect"})


@dataclass(frozen=True)
class Verdict:
    refused: bool
    why: str


def _path(location: str) -> str:
    return urlsplit(location).path.rstrip("/") or "/"


def _names_an_error(location: str) -> bool:
    parts = urlsplit(location)
    return _path(location) == "/error" or "error=" in parts.query


def _error_body_without_data(answer: Answer) -> bool:
    payload = answer.payload
    if not isinstance(payload, dict):
        return False
    if payload.get("status") != "error" and payload.get("safe") is not False:
        return False
    extra = set(payload) - _REFUSAL_FIELDS
    empty = all(not payload.get(name) for name in ("subscriptions",) if name in payload)
    return not extra and empty


def refused(answer: Answer, kind: str, refusal: str = "") -> Verdict:
    """Whether ``answer`` is the refusal a route of ``kind`` gives a request without its credential."""
    if answer.error:
        return Verdict(False, f"no answer: {answer.error}")
    if answer.status in REFUSED_STATUSES:
        return Verdict(True, f"refused with {answer.status}")
    if 300 <= answer.status < 400 and _path(answer.location) in SIGN_IN_PATHS:
        return Verdict(True, f"sent to sign in ({answer.location})")
    if answer.status == NOT_FOUND and kind in {
        "webhook_secret",
        "device",
        "import_code",
        "oauth_client",
    }:
        return Verdict(True, "an unknown token reads as a page that does not exist")
    if answer.status in {400, 401} and kind in {"oauth_client"}:
        return Verdict(True, f"refused with {answer.status}")
    if kind == "broker_callback" and 300 <= answer.status < 400:
        return Verdict(True, f"sent away without a session ({answer.location})")
    if refusal == "error-body-200" and answer.status == 200 and _error_body_without_data(answer):
        return Verdict(True, "refused with an error body and no data")
    if (
        refusal == "error-redirect"
        and 300 <= answer.status < 400
        and _names_an_error(answer.location)
    ):
        return Verdict(True, f"sent to an error page ({answer.location})")
    return Verdict(False, f"answered {answer.short()}")


def refused_for_missing_key(answer: Answer) -> Verdict:
    """A request with no API key at all: a validation error with no data counts as a refusal.

    The wrong-key probe is what proves the key is checked; this one only
    proves that a request without a key gets nothing back.
    """
    if answer.status == 400 and "apikey" in answer.body.lower():
        return Verdict(True, "refused: the key is a required field")
    payload = answer.payload
    if (
        answer.status in {400, 422}
        and isinstance(payload, dict)
        and payload.get("status") == "error"
        and not payload.get("data")
    ):
        return Verdict(True, f"refused with {answer.status} and no data")
    return refused(answer, "api_key")


def refused_for_csrf(answer: Answer) -> Verdict:
    """Whether a signed-in write with no CSRF token was refused by the CSRF check."""
    if answer.error:
        return Verdict(False, f"no answer: {answer.error}")
    if answer.status == 400 and "csrf" in answer.body.lower():
        return Verdict(True, "refused by the CSRF check")
    return Verdict(False, f"answered {answer.short()}")
