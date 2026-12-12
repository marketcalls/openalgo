"""Broker credentials: a compound key is checked at entry, and no plugin splits one itself."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from evals.login.checks import Seen, check
from evals.login.world import REPO, LoginWorld

SPLITS_COMPOUND = re.compile(r"""\.split\(\s*["']:::["']""")
READS_CREDENTIAL = re.compile(r"BROKER_API_(KEY|SECRET)")


def plugins_splitting_credentials(sources: Iterable[tuple[str, str]]) -> list[str]:
    """Plugins with a file that reads a broker credential and splits a value on ``:::`` itself.

    ``sources`` holds (plugin, file text) pairs.
    """
    return sorted(
        {
            plugin
            for plugin, text in sources
            if SPLITS_COMPOUND.search(text) and READS_CREDENTIAL.search(text)
        }
    )


def plugin_sources(root: Path = REPO / "broker") -> list[tuple[str, str]]:
    return [
        (path.relative_to(root).parts[0], path.read_text(encoding="utf-8", errors="replace"))
        for path in sorted(root.glob("*/**/*.py"))
    ]


@check("credential-schema")
def layouts_checked_at_entry(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    browser = world.browser("198.51.100.130")
    world.sign_in(browser)
    for broker, layout in case["given"]["layouts"].items():
        for label, value in case["given"]["malformed"].items():
            answer = browser.request(
                "PUT",
                f"/api/broker/credentials/{broker}",
                json={"api_key": value, "api_secret": "evals-secret-value"},
                headers={"X-CSRFToken": browser.csrf()},
            )
            message = str((answer.get_json(silent=True) or {}).get("message", ""))
            refused = answer.status_code == 400 and layout in message
            seen.expect(
                refused,
                f"{broker}: an API key with {label} was answered {answer.status_code} "
                f"{message[:80]!r}, not refused naming the layout {layout}",
            )


@check("credential-split-by-plugins")
def plugins_split_credentials(world: LoginWorld, case: Mapping[str, Any], seen: Seen) -> None:
    found = plugins_splitting_credentials(plugin_sources())
    seen.measure("plugins_splitting_credentials", len(found), "plugins")
    seen.note(f"plugins that split a broker credential themselves: {', '.join(found)}")
