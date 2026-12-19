"""Validate the non-secret, card-specific overrides used by the Python host."""

import re

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")
# Protect the launcher, interpreter, connection settings and injected credentials.
# Match case-insensitively because Windows environment names are case-insensitive.
_RESERVED = frozenset(
    """
    STRATEGY_ID STRATEGY_NAME STRATEGY_MEMORY_LIMIT_MB HOST_SERVER REDIRECT_URL
    APP_KEY API_KEY API_KEY_PEPPER SECRET_KEY DATABASE_URL PATH HOME SHELL
    SYSTEMROOT WINDIR COMSPEC PATHEXT USERPROFILE TEMP TMP TMPDIR BASH_ENV ENV
    HTTP_PROXY HTTPS_PROXY ALL_PROXY NO_PROXY REQUESTS_CA_BUNDLE CURL_CA_BUNDLE
    SSL_CERT_FILE SSL_CERT_DIR VIRTUAL_ENV __PROTO__ CONSTRUCTOR
    """.split()
)
_RESERVED_PREFIXES = (
    "OPENALGO_",
    "WEBSOCKET_",
    "BROKER_",
    "FLASK_",
    "PYTHON",
    "LD_",
    "DYLD_",
)


def validate_parameters(raw: object) -> dict[str, str]:
    """Return a fresh map, without expanding, stripping or logging any values."""
    if not isinstance(raw, dict):
        raise ValueError("Parameters must be an object of names and string values.")
    if len(raw) > 64:
        raise ValueError("Use at most 64 parameters per strategy.")

    result: dict[str, str] = {}
    seen: set[str] = set()
    size = 0
    for key, value in raw.items():
        if not isinstance(key, str) or not _NAME.fullmatch(key):
            raise ValueError(
                "Use 1-64 letters, digits or underscores per name. Start with a letter or underscore."
            )
        name = key.upper()
        if name in _RESERVED or name.startswith(_RESERVED_PREFIXES):
            raise ValueError(f"{key} is reserved by the host. Choose another parameter name.")
        if name in seen:
            raise ValueError(f"Duplicate parameter name: {key}.")
        seen.add(name)
        if not isinstance(value, str) or any(c in value for c in "\x00\r\n"):
            raise ValueError(f"Use a single line of text for {key}.")
        try:
            size += len(key) + len(value.encode("utf-8")) + 2
        except UnicodeEncodeError as exc:
            raise ValueError(f"Invalid text for {key}.") from exc
        if size > 16 * 1024:
            raise ValueError("Keep the combined parameters within 16 KiB.")
        result[key] = value
    return result
