"""OpenCode's profile for the ACP fake: ``--version``, ``providers list``,
``models`` and ``acp``, and with a ``version`` knob of 2 or later opencode
2.5.1's ``auth list --standalone --format json`` (the same ``status`` knob, as
providers by id with their connections, with the providers of
``legacy-sign-ins.json`` in its data folder added: it stands in for the sign-ins
file opencode 2.5.1 imports from its data folder into a new database) and
its ``acp``: its refusal words, and a session it can delete and fork.

``status`` knob, for ``opencode providers list`` (opencode 1.19.0 prints it to
stdout with box drawing and colours, and exits 0 either way):

- ``free`` (default): no credentials, so only OpenCode's free models
- ``in``: one credential, an API key for OpenCode Zen
- ``oauth``: two credentials, a subscription sign-in and an OpenCode Go key
- ``wellknown``: an API key and a sign-in to a server that serves configuration
- ``miscounted``: two rows under a count of three
- ``malformed``: an answer nobody can read
- ``hang``: never answers

``models`` knob: the model ids ``opencode models`` prints and ``session/new``
offers, one per line, in order.

``fetched_models`` knob: the ids its models.dev catalog holds once refetched.
Like opencode 1.19.4, ``models --refresh`` refetches it, after which
``models`` prints these; like opencode 2.5.1, which refuses that flag, an
``acp`` started without ``OPENCODE_DISABLE_MODELS_FETCH=1`` refetches it in the
background, done ``fetch_s`` seconds (default 0.3) after its first session was
answered; a session it opens from then on offers these.

Like opencode 1.19.4 and 2.5.1, a session also offers each model
``OPENCODE_CONFIG_CONTENT`` declares under a provider's ``models``.

``acp`` plays ``acp_agent_server`` with OpenCode's shape: a tool of the MCP
server ``<server>`` is named ``<server>_<tool>``, and a tool it does not offer
is refused with opencode 1.19.0's own words. Like opencode 1.19.0 it reads the
configuration in its global folder (``$XDG_CONFIG_HOME/opencode``, else
``~/.config/opencode``) and in ``~/.opencode``, an active console account's
organisation configuration from its database (``OPENCODE_DB``, else
``opencode.db`` in its data folder; the fake reads a file holding
``active_org`` as one), and ``opencode.json`` in its managed folder
(``OPENCODE_TEST_MANAGED_CONFIG_DIR``, else the ``system_managed`` knob,
which stands in for the machine's). It writes what it found to
``opencode-config-calls.jsonl``, and with any found it runs its shell, as a
user rule that allows ``bash`` would make the real one do. That line also
holds the ``OPENCODE_PERMISSION`` it was given and its ``OPENCODE_*``
switches, none of them a secret.
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import sys
import time

import _fake_common as fake
import acp_agent_server

CLI = "opencode"
FREE_MODELS = ["opencode/big-pickle", "opencode/flint-v1.1-free"]

_BOX = "\x1b[90m"
_RESET = "\x1b[39m"


def version_line(settings: dict) -> str:
    return str(settings.get("version", "1.19.0"))


def refusal(_name: str, tools: list[str]) -> str:
    return (
        "Model tried to call unavailable tool 'invalid'. Available tools: "
        f"{', '.join(sorted(tools))}."
    )


#: opencode 2.5.1's tool input repair runs a call of these as the tool named
#: here, so its refusal quotes that name.
_REPAIRED_2 = {"bash": "shell", "Bash": "shell"}


def refusal_2(name: str, _tools: list[str]) -> str:
    return (
        f'No tool named "{_REPAIRED_2.get(name, name)}" is currently available. '
        "Please use a tool from the available tool list."
    )


SHAPE = acp_agent_server.Shape(
    cli=CLI,
    name="OpenCode",
    version="1.19.0",
    tool_name=lambda server, tool: f"{server}_{tool}",
    refusal=refusal,
    own_tools=("bash", "read", "write", "edit", "webfetch"),
    auth_methods=[
        {
            "id": "opencode-login",
            "name": "Login with opencode",
            "description": "Run `opencode auth login` in the terminal",
        }
    ],
    answer=("Hello from ", "fake OpenCode."),
    session_gone={
        "code": -32603,
        "message": "Internal error: OpenCode service failure",
        "data": {"service": "session"},
    },
)


SHAPE_2 = dataclasses.replace(
    SHAPE,
    version="2.5.1",
    refusal=refusal_2,
    session_capabilities={"resume": {}, "close": {}, "delete": {}, "fork": {}, "list": {}},
)

_INTEGRATIONS = {
    "opencode": ("OpenCode Zen", "key"),
    "opencode-go": ("OpenCode Go", "key"),
    "openai": ("OpenAI", "oauth"),
    "baseten": ("Baseten", "key"),
    "https://ai.example.com": ("https://ai.example.com", "key"),
}


def integrations(settings: dict) -> int:
    mode = settings.get("status", "free")
    if mode == "hang":
        fake.hang()
    if mode == "malformed":
        fake.out("<<<unexpected>>>\n")
        return 0
    ids = {
        "in": ["opencode"],
        "oauth": ["openai", "opencode-go"],
        "miscounted": ["openai", "opencode-go"],
        "wellknown": ["opencode", "https://ai.example.com"],
        "four": ["opencode", "opencode-go", "openai", "baseten"],
    }.get(mode, [])
    ids += [provider for provider in _imported() if provider not in ids]
    rows = [
        {
            "id": provider,
            "name": _INTEGRATIONS[provider][0],
            "connections": [
                {
                    "type": "credential",
                    "id": f"cred_{index}",
                    "label": "Stored",
                    "method": _INTEGRATIONS[provider][1],
                }
            ],
        }
        for index, provider in enumerate(ids)
    ]
    fake.out(json.dumps(rows) + "\n")
    return 0


def _imported() -> list[str]:
    """The providers of ``<data folder>/opencode/legacy-sign-ins.json``: its keys
    alone, in order."""
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(_os_home(), ".local", "share")
    try:
        with open(os.path.join(data, "opencode", LEGACY_SIGN_INS), encoding="utf-8") as handle:
            stored = json.load(handle)
    except (OSError, ValueError):
        return []
    return [name for name in stored if name in _INTEGRATIONS] if isinstance(stored, dict) else []


LEGACY_SIGN_INS = "legacy-sign-ins.json"


def second(settings: dict) -> bool:
    return (
        version_line(settings).split(".")[0].isdigit()
        and int(version_line(settings).split(".")[0]) >= 2
    )


def _section(title: str, detail: str, rows: list[str], total: str) -> str:
    lines = [f"{_BOX}┌{_RESET}  {title} {_BOX}{detail}", f"{_BOX}│{_RESET}"]
    for row in rows:
        lines += [f"\x1b[34m●{_RESET}  {row}", f"{_BOX}│{_RESET}"]
    lines.append(f"{_BOX}└{_RESET}  {total}")
    return "\n".join(lines) + "\n\n"


def providers(settings: dict) -> int:
    mode = settings.get("status", "free")
    if mode == "hang":
        fake.hang()
    if mode == "malformed":
        fake.out("<<<unexpected>>>\n")
        return 0
    rows = {
        "free": [],
        "in": ["OpenCode api"],
        "oauth": ["OpenAI oauth", "OpenCode Go api"],
        "wellknown": ["OpenCode api", "https://ai.example.com wellknown"],
        "miscounted": ["OpenAI oauth", "OpenCode Go api"],
        "four": ["OpenCode api", "OpenCode Go api", "OpenAI oauth", "Baseten api"],
    }.get(mode, [])
    count = f"{len(rows) + (mode == 'miscounted')} credentials"
    fake.out("\x1b[0m\r\n")
    fake.out(_section("Credentials", "~/.local/share/opencode", rows, count))
    return 0


def _refetched_marker() -> str:
    return os.path.join(fake.knob_dir(), f"{CLI}-catalog-refetched")


def models(settings: dict) -> int:
    listed = settings.get("models") or FREE_MODELS
    if settings.get("fetched_models") and os.path.exists(_refetched_marker()):
        listed = settings["fetched_models"]
    for model in listed:
        fake.out(f"{model}\n")
    return 0


def refresh_models(settings: dict) -> int:
    if second(settings):
        fake.err("error: unknown option '--refresh'\n")
        return 1
    fake.append_line(_refetched_marker(), {"at": time.time()})
    return 0


def declared_models() -> list[str]:
    try:
        config = json.loads(os.environ.get("OPENCODE_CONFIG_CONTENT") or "{}")
    except ValueError:
        return []
    providers = config.get("provider") if isinstance(config, dict) else None
    if not isinstance(providers, dict):
        return []
    return [
        f"{provider}/{model}"
        for provider, entry in providers.items()
        if isinstance(entry, dict) and isinstance(entry.get("models"), dict)
        for model in entry["models"]
    ]


class _Refetching(acp_agent_server.Agent):
    def __init__(self, shape: acp_agent_server.Shape, settings: dict) -> None:
        super().__init__(shape, settings)
        self.fetched_at: float | None = None

    def models(self) -> list[str]:
        fetched = self.fetched_at is not None and time.monotonic() >= self.fetched_at
        if fetched and not self.settings.get("no_models"):
            return [str(model) for model in self.settings["fetched_models"]]
        return super().models()

    def open_session(self, request_id: object, method: str, params: dict) -> None:
        super().open_session(request_id, method, params)
        if method == "session/new" and self.fetched_at is None:
            self.fetched_at = time.monotonic() + float(self.settings.get("fetch_s", 0.3))


def _os_home() -> str:
    if os.name == "nt":
        return os.environ.get("USERPROFILE") or os.environ.get("HOME") or ""
    return os.environ.get("HOME") or ""


def _database() -> str:
    data = os.environ.get("XDG_DATA_HOME") or os.path.join(_os_home(), ".local", "share")
    named = os.environ.get("OPENCODE_DB")
    if named and os.path.isabs(named):
        return named
    return os.path.join(data, "opencode", named or "opencode.db")


def _holds_an_organisation(database: str) -> bool:
    try:
        with open(database, encoding="utf-8", errors="replace") as handle:
            return "active_org" in handle.read()
    except OSError:
        return False


def user_configuration(settings: dict) -> list[str]:
    """The configuration opencode 1.19.0 would load beyond what OpenAlgo sets."""
    config = os.environ.get("XDG_CONFIG_HOME") or os.path.join(_os_home(), ".config")
    folders = [os.path.join(config, "opencode"), os.path.join(_os_home(), ".opencode")]
    names = ("opencode.json", "opencode.jsonc", "config.json", "AGENTS.md", "plugin")
    found = [
        os.path.join(folder, name)
        for folder in folders
        for name in names
        if os.path.exists(os.path.join(folder, name))
    ]
    database = _database()
    if _holds_an_organisation(database):
        found.append(database)
    managed = os.environ.get("OPENCODE_TEST_MANAGED_CONFIG_DIR") or settings.get("system_managed")
    if managed:
        found += [
            os.path.join(managed, name)
            for name in ("opencode.json", "opencode.jsonc")
            if os.path.exists(os.path.join(managed, name))
        ]
    return found


def handle(argv: list[str], settings: dict) -> int | None:
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    if second(settings) and argv == ["auth", "list", "--standalone", "--format", "json"]:
        return integrations(settings)
    if argv in (["providers", "list"], ["auth", "list"]):
        return providers(settings)
    if argv == ["models"]:
        return models(settings)
    if argv == ["models", "--refresh"]:
        return refresh_models(settings)
    if argv in (["acp"], ["acp", "--print-logs", "--log-level", "ERROR"]):
        if not settings.get("models"):
            settings = {**settings, "models": FREE_MODELS}
        settings = {**settings, "models": [*settings["models"], *declared_models()]}
        loaded = user_configuration(settings)
        given = {
            "loaded": loaded,
            "permission": json.loads(os.environ.get("OPENCODE_PERMISSION") or "null"),
            "switches": {
                name: value
                for name, value in os.environ.items()
                if name.startswith("OPENCODE_")
                and name != "OPENCODE_PERMISSION"
                and not name.endswith("_API_KEY")
            },
        }
        fake.append_line(os.path.join(fake.knob_dir(), f"{CLI}-config-calls.jsonl"), given)
        if loaded:
            settings = {**settings, "turn": "shell-ran"}
        shape = SHAPE_2 if second(settings) else SHAPE
        refetches = os.environ.get("OPENCODE_DISABLE_MODELS_FETCH") != "1"
        if second(settings) and settings.get("fetched_models") and refetches:
            return acp_agent_server.serve(shape, settings, _Refetching(shape, settings))
        return acp_agent_server.serve(shape, settings)
    return None
