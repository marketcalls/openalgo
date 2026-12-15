# Partly ported from OpenMausBot (server/testing/fake-acp-cli.ts, fake-grok-login-cli.ts), Copyright 2026 Milind Soni and OpenMausBot contributors, Apache License 2.0; changed: ported to Python and adapted.
"""Offline stand-in for an ACP engine's CLI, shaped by one profile per engine.

The launcher passes ``--oa-profile=<engine>`` first; the profile in
``acp_profiles/<engine>.py`` answers the CLI's own subcommands through
``handle(argv, settings) -> int | None`` (None: not a command it knows).
A launcher may pass knobs next, as ``--oa-<knob>=<value>``
(``--oa-version=2.5.1``). They win over the knob file, so two copies on one
search path can answer differently.
"""

from __future__ import annotations

import importlib.util
import os
import sys

import _fake_common as fake

PROFILE_FLAG = "--oa-profile="
LAUNCHER_KNOB = "--oa-"


def load_profile(name: str):
    if not name.isidentifier():
        raise SystemExit(f"bad profile {name!r}")
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "acp_profiles", f"{name}.py")
    spec = importlib.util.spec_from_file_location(f"acp_profile_{name}", path)
    if spec is None or spec.loader is None:
        raise SystemExit(f"no profile {name!r}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def launcher_knobs(argv: list[str]) -> tuple[dict, list[str]]:
    """The knobs a launcher passed after the profile, and the CLI's own arguments after them."""
    pinned = {}
    while argv and argv[0].startswith(LAUNCHER_KNOB):
        name, _, value = argv[0][len(LAUNCHER_KNOB) :].partition("=")
        pinned[name] = value
        argv = argv[1:]
    return pinned, argv


def main(argv: list[str]) -> int:
    if not argv or not argv[0].startswith(PROFILE_FLAG):
        fake.err("The ACP fake needs --oa-profile=<engine> first.\n")
        return 2
    profile = load_profile(argv[0][len(PROFILE_FLAG) :])
    pinned, args = launcher_knobs(argv[1:])
    fake.record(profile.CLI, args)
    settings = {**fake.knobs(profile.CLI), **pinned}
    if args == ["--version"]:
        return fake.answer_version(settings, profile.version_line(settings))
    answered = profile.handle(args, settings)
    return fake.unsupported() if answered is None else answered


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
