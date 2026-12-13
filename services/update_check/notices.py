"""Tell the trader about a newer release: a log line, and one alert per version.

The log line is written the first time this process sees the release. The
alert goes through the alerts router as the "OpenAlgo updates" group, so it
reaches Telegram, WhatsApp, Slack and Discord as the trader routes that group
on /alerts. It is sent once per version, ever: the version announced is kept
in ``db/update_check.json`` (on the database volume in Docker), so a restart
does not send it again, and the next version is announced in its turn. Only
that same version is held back: GitHub's latest release is the newest, so a
stored version that differs is an earlier one, or one that was taken down.

When that file cannot be written, the alert is still sent once per process.
"""

from __future__ import annotations

import json
import os
import threading
import uuid

from sqlalchemy.exc import SQLAlchemyError

from events.update_events import ReleaseAvailableEvent
from services.update_check.release import Release, Version, format_version, parse_version
from services.update_check.steps import INSTALL_LABELS, UPGRADE_GUIDE, step_lines, steps_for
from utils.db_sessions import session_cleanup
from utils.event_bus import bus
from utils.install_kind import REPO_ROOT, install_kind
from utils.logging import get_logger

logger = get_logger(__name__)

STATE_FILE = REPO_ROOT / "db" / "update_check.json"

#: Guards the two sets below, for in-memory bookkeeping only.
_lock = threading.Lock()
_logged: set[Version] = set()
_announced: set[Version] = set()


def log_once(release: Release, current: str) -> None:
    """Log a newer release the first time this process sees it."""
    with _lock:
        if release.version in _logged:
            return
        _logged.add(release.version)
    logger.info(
        "OpenAlgo %s is available; this install runs %s. How to update: %s",
        release.label,
        current,
        UPGRADE_GUIDE,
    )


def announce(release: Release, current: str) -> bool:
    """Send the alert for ``release`` unless it was announced before.

    Nothing is sent, and nothing recorded, while the install has no admin
    account: the next check tries again.

    Returns:
        Whether the alert was published.
    """
    stored = _stored_version()
    if stored is not None and format_version(stored) == release.label:
        return False
    with _lock:
        if release.version in _announced:
            return False
        _announced.add(release.version)
    username = None
    try:
        username = _admin_username()
    finally:
        if username is None:
            with _lock:
                _announced.discard(release.version)
    if username is None:
        return False
    _store(release)
    kind = install_kind()
    bus.publish(
        ReleaseAvailableEvent(
            username=username,
            version=release.label,
            current_version=current,
            url=release.url,
            highlights=release.highlights,
            install=INSTALL_LABELS[kind],
            steps=step_lines(steps_for(kind)),
            guide=UPGRADE_GUIDE,
        )
    )
    return True


def _admin_username() -> str | None:
    from database.user_db import find_user_by_username

    try:
        with session_cleanup():
            user = find_user_by_username()
            return user.username if user is not None else None
    except SQLAlchemyError:
        logger.exception("Could not read the admin account to announce a new OpenAlgo release")
        return None


def _stored_version() -> Version | None:
    try:
        stored = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    announced = stored.get("announced") if isinstance(stored, dict) else None
    return parse_version(announced) if isinstance(announced, str) else None


def _store(release: Release) -> None:
    """Through a temporary file and a rename, so a kill cannot leave half of it."""
    temporary = STATE_FILE.with_name(f"{STATE_FILE.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps({"announced": release.label}), encoding="utf-8")
        os.replace(temporary, STATE_FILE)
    except OSError:
        logger.warning(
            "Could not record that OpenAlgo %s was announced in %s; a restart announces it again",
            release.label,
            STATE_FILE,
        )
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            logger.debug("Could not remove the partial file %s", temporary)


def _reset_for_tests() -> None:
    """Forget what this process logged and announced. For tests."""
    with _lock:
        _logged.clear()
        _announced.clear()
