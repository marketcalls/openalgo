"""The event raised when a newer OpenAlgo release is published."""

from dataclasses import dataclass

from utils.event_bus import Event

#: The topic a newer release is announced on.
RELEASE_TOPIC = "openalgo.release"


@dataclass
class ReleaseAvailableEvent(Event):
    """A newer OpenAlgo release than this install runs, announced once per version.

    Published by ``services.update_check`` for the alert channels the trader
    ticked "OpenAlgo updates" for.

    Attributes:
        username: The trader the alert is for: the install's admin.
        version: The new release's version, such as ``2.0.4.3``.
        current_version: The version this install runs.
        url: The release's page on GitHub.
        highlights: The first few points of its release notes, as plain text.
        install: How this copy was installed, in the trader's words.
        steps: How to update it, one line per step with its commands.
        guide: The upgrade guide on the documentation site.
    """

    topic: str = RELEASE_TOPIC
    username: str = ""
    version: str = ""
    current_version: str = ""
    url: str = ""
    highlights: tuple[str, ...] = ()
    install: str = ""
    steps: tuple[str, ...] = ()
    guide: str = ""
