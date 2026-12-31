"""A browser for the login suite: its own cookies, its own address, and the CSRF token the pages send.

Each device a case needs is one :class:`Browser`. A browser behind a reverse
proxy arrives from the proxy's address with the headers the proxy adds, as
``install/install.sh`` configures nginx: ``X-Real-IP`` set to the client and
``X-Forwarded-For`` with the client appended to whatever the client sent.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from flask import Flask
from flask.testing import FlaskClient
from werkzeug.test import TestResponse

#: The address gunicorn reports for a request nginx passes on over TCP. Over
#: the Unix socket ``install.sh`` uses it reports an empty one, which
#: Flask-Limiter reads as 127.0.0.1 too.
PROXY_ADDRESS = "127.0.0.1"


@dataclass
class Browser:
    """One device: a cookie jar, the address requests come from, and headers it always sends.

    ``behind_proxy`` sends every request through the modelled nginx: the app
    sees :data:`PROXY_ADDRESS`, and the client's own address only in the
    forwarded headers.
    """

    app: Flask
    address: str = "127.0.0.1"
    behind_proxy: bool = False
    proxy_address: str = PROXY_ADDRESS
    headers: dict[str, str] = field(default_factory=dict)
    base_url: str = "http://127.0.0.1:5000"
    client: FlaskClient = field(init=False)

    def __post_init__(self) -> None:
        self.client = self.app.test_client()

    def _environ(self, extra: Mapping[str, str]) -> tuple[dict[str, str], dict[str, str]]:
        headers = {
            "User-Agent": f"evals-browser/{self.address}",
            "Referer": f"{self.base_url}/login",
            **self.headers,
            **extra,
        }
        if not self.behind_proxy:
            return {"REMOTE_ADDR": self.address}, headers
        sent = headers.get("X-Forwarded-For")
        headers["X-Forwarded-For"] = f"{sent}, {self.address}" if sent else self.address
        headers["X-Real-IP"] = self.address
        return {"REMOTE_ADDR": self.proxy_address}, headers

    def request(
        self, method: str, path: str, *, headers: Mapping[str, str] | None = None, **kwargs: Any
    ) -> TestResponse:
        environ, sent = self._environ(headers or {})
        base_url = kwargs.pop("base_url", self.base_url)
        answer = self.client.open(
            path, method=method, environ_base=environ, headers=sent, base_url=base_url, **kwargs
        )
        if not base_url.startswith("https://"):
            self._drop_secure_cookies()
        return answer

    def _drop_secure_cookies(self) -> None:
        # A browser neither keeps nor sends a Secure cookie on a plain http
        # page (RFC 6265bis, section 5.7); werkzeug's test client does both.
        jar = self.client._cookies  # noqa: SLF001  # werkzeug keeps the jar private
        if not jar:
            return
        for key in [key for key, cookie in jar.items() if cookie.secure]:
            del jar[key]

    def get(self, path: str, **kwargs: Any) -> TestResponse:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> TestResponse:
        return self.request("POST", path, **kwargs)

    def csrf(self) -> str:
        """A CSRF token for this browser's session, as the pages fetch one."""
        return str(self.get("/auth/csrf-token").get_json()["csrf_token"])

    def post_checked(self, path: str, **kwargs: Any) -> TestResponse:
        """A POST carrying this session's CSRF token in ``X-CSRFToken``, as the pages send it."""
        headers = {"X-CSRFToken": self.csrf(), **kwargs.pop("headers", {})}
        return self.post(path, headers=headers, **kwargs)

    def cookie(self) -> dict[str, Any]:
        """The decoded session this browser holds."""
        with self.client.session_transaction(base_url=self.base_url) as session:
            return dict(session)

    def edit_cookie(self, **values: Any) -> None:
        """Change the browser's session as the cookie it holds, for a time that has passed."""
        with self.client.session_transaction(base_url=self.base_url) as session:
            session.update(values)

    def copy(self, address: str | None = None) -> Browser:
        """Another device holding a copy of this browser's cookies."""
        twin = Browser(
            self.app,
            address=address or self.address,
            behind_proxy=self.behind_proxy,
            proxy_address=self.proxy_address,
            headers=dict(self.headers),
            base_url=self.base_url,
        )
        twin.client._cookies = dict(self.client._cookies or {})  # noqa: SLF001  # werkzeug keeps the jar private
        return twin
