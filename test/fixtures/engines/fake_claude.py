# Partly ported from OpenMausBot (server/testing/fake-claude-cli.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Offline stand-in for the ``claude`` CLI: ``--version`` and ``auth status --json``.

``status`` knob, with the outputs Claude Code 2.1.296 prints:

- ``in`` (default): ``{"loggedIn": true, "authMethod": "claude.ai", ...}``, exit 0
- ``email``: signed in with an email and organization
- ``api-key``: signed in on the CLI's own API key (``authMethod: "api_key"``)
- ``out``: ``{"loggedIn": false, "authMethod": "none", ...}``, exit 1
- ``malformed``: ``not json``, exit 0
- ``unsupported``: an older CLI with no ``auth`` command, exit 1
- ``hang``: never answers
"""

from __future__ import annotations

import json
import sys

import _fake_common as fake

CLI = "claude"


def auth_status(settings: dict) -> int:
    mode = settings.get("status", "in")
    if mode == "hang":
        fake.hang()
    if mode == "malformed":
        fake.out("not json\n")
        return 0
    if mode == "unsupported":
        fake.err("error: unknown command 'auth'\n")
        return 1
    if mode == "out":
        fake.out(
            json.dumps({"loggedIn": False, "authMethod": "none", "apiProvider": "firstParty"})
            + "\n"
        )
        return 1
    payload = {"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"}
    if mode == "api-key":
        payload["authMethod"] = "api_key"
    if mode == "email":
        payload.update(email="alice@example.com", orgName="Example Trading")
    fake.out(json.dumps(payload) + "\n")
    return 0


def main(argv: list[str]) -> int:
    fake.record(CLI, argv)
    settings = fake.knobs(CLI)
    if argv == ["--version"]:
        return fake.answer_version(settings, f"{settings.get('version', '2.1.300')} (Claude Code)")
    if argv[:3] == ["auth", "status", "--json"]:
        return auth_status(settings)
    return fake.unsupported()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
