"""A newer OpenAlgo release: the background check, what the header reads, and the alert.

GitHub is never reached: every request goes to an ``httpx.MockTransport``. The
announced version is kept in a file of each test's own, and the event bus is a
recorder, so nothing reaches a real channel.
"""

from __future__ import annotations

import re
import time
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest
import pytz

import database.auth_db as auth_db
import utils.install_kind as install_kind_module
import utils.session as session_utils
from events.update_events import RELEASE_TOPIC, ReleaseAvailableEvent
from services.alerts import router, settings
from services.alerts.categories import CATEGORIES, CATEGORY_BY_TOPIC, OPENALGO_UPDATES
from services.alerts.formatting import RELEASE_NOTICE, RELEASE_TITLE, build_message
from services.alerts.registry import get_channel
from services.update_check import checker, notices
from services.update_check.release import (
    LATEST_RELEASE_PAGE,
    Release,
    highlights,
    is_newer,
    parse_version,
    release_from_payload,
)
from services.update_check.steps import UPGRADE_GUIDE, step_lines, steps_for
from utils.install_kind import InstallKind

CURRENT = "2.0.4.2"
TAG_PAGE = "https://github.com/marketcalls/openalgo/releases/tag/openalgo-next-release"
BODY = """# Version 2.0.4.3 Released

**Date: 20th December 2026**

**A summary paragraph that is not a point.**

- **Update alerts:** the header says when a [newer release](https://example.com) is out.
  - an indented point stays out
- **Faster charts:** `/trading` draws <b>twice</b> as fast.
"""

pytestmark = pytest.mark.usefixtures("rollover_half_a_day_away")

#: The real lookup, before the fixture below stands in for it.
ADMIN_USERNAME = notices._admin_username


def _payload(**fields) -> dict:
    payload = {
        "name": "v2.0.4.3",
        "tag_name": "openalgo-next-release",
        "html_url": TAG_PAGE,
        "published_at": "2026-12-20T10:00:00Z",
        "body": BODY,
        "draft": False,
        "prerelease": False,
    }
    payload.update(fields)
    return payload


class Bus:
    def __init__(self):
        self.published: list = []

    def publish(self, event) -> None:
        self.published.append(event)


class GitHub:
    """Answers the releases API the way a test sets, and writes down every request."""

    def __init__(self):
        self.requests: list[httpx.Request] = []
        self.answer = lambda request: httpx.Response(200, json=_payload())

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.answer(request)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """The check on, this install at CURRENT, a recording bus and a state file of its own."""
    monkeypatch.setenv(checker.SWITCH, "True")
    monkeypatch.setattr(checker, "get_version", lambda: CURRENT)
    monkeypatch.setattr(notices, "STATE_FILE", tmp_path / "db" / "update_check.json")
    bus = Bus()
    monkeypatch.setattr(notices, "bus", bus)
    monkeypatch.setattr(notices, "_admin_username", lambda: "trader")
    monkeypatch.setattr(checker, "install_kind", lambda: "git")
    monkeypatch.setattr(notices, "install_kind", lambda: "git")
    checker._reset_for_tests()
    notices._reset_for_tests()
    yield bus
    checker._reset_for_tests()
    notices._reset_for_tests()


@pytest.fixture
def github(monkeypatch):
    fake = GitHub()
    client = httpx.Client(transport=httpx.MockTransport(fake.handle))
    monkeypatch.setattr(checker, "get_httpx_client", lambda: client)
    yield fake
    client.close()


def _no_wait(seconds: float) -> bool:
    return False


def _release(version: tuple[int, ...] = (2, 0, 4, 3)) -> Release:
    return Release(
        version=version,
        name="v" + ".".join(map(str, version)),
        published_at="2026-12-20T10:00:00Z",
        url=TAG_PAGE,
        highlights=("Update alerts: the header says when a newer release is out.",),
    )


# ---------------------------------------------------------------------------
# Reading a version
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "version"),
    [
        ("v2.0.4.2", (2, 0, 4, 2)),
        ("2.0.4.2", (2, 0, 4, 2)),
        ("V2.0.5", (2, 0, 5)),
        (" v2.0.4.3", (2, 0, 4, 3)),
        ("v2.0.4.3: routines and the Inbox", (2, 0, 4, 3)),
    ],
)
def test_a_version_is_read_from_a_release_name(name, version):
    assert parse_version(name) == version


@pytest.mark.parametrize(
    "name",
    [
        "openalgo-agent-routines-inbox-live-views",
        "",
        "v",
        "latest",
        "2",
        "1.2.3.4.5",
        "build-x2.0.1",
        "2.0.4.2b",
        "OpenAlgo v2.0.4.3",
        "Python 3.12 support, v2.0.4.3",
        "Release 13.12.2026",
        "Version 2.0.4.2 Released.",
    ],
)
def test_a_name_without_a_version_at_its_start_reads_as_none(name):
    """Only a name that starts with the version, as every release's does, names one."""
    assert parse_version(name) is None


@pytest.mark.parametrize(
    ("candidate", "current", "newer"),
    [
        ((2, 0, 4, 3), (2, 0, 4, 2), True),
        ((2, 0, 5), (2, 0, 4, 9), True),
        ((10, 0), (9, 9, 9, 9), True),
        ((2, 0, 4, 1), (2, 0, 4), True),
        ((2, 0, 4, 2), (2, 0, 4, 2), False),
        ((2, 0, 4), (2, 0, 4, 0), False),
        ((2, 0, 3, 9), (2, 0, 4, 2), False),
    ],
)
def test_versions_compare_as_numbers(candidate, current, newer):
    assert is_newer(candidate, current) is newer


def test_the_release_comes_from_its_name_not_its_slug_tag():
    release = release_from_payload(_payload())

    assert release is not None
    assert release.version == (2, 0, 4, 3)
    assert release.label == "2.0.4.3"
    assert release.name == "v2.0.4.3"
    assert release.url == TAG_PAGE
    assert release.published_at == "2026-12-20T10:00:00Z"


@pytest.mark.parametrize(
    "payload",
    [
        _payload(name="openalgo-next-release"),
        _payload(name=None),
        _payload(draft=True),
        _payload(prerelease=True),
        [_payload()],
        "not a release",
    ],
)
def test_an_answer_with_no_usable_version_is_no_release(payload):
    assert release_from_payload(payload) is None


def test_the_highlights_are_the_first_points_as_plain_text():
    assert highlights(BODY) == (
        "Update alerts: the header says when a newer release is out.",
        "Faster charts: /trading draws twice as fast.",
    )


def test_bare_links_in_the_notes_are_dropped():
    """Chat apps turn a bare address into a link; the only link sent is the release's own."""
    body = (
        "- Docs at https://evil.example/x, a mirror at www.evil.example and <https://a.example>\n"
    )

    (point,) = highlights(body)

    assert "://" not in point and "www." not in point and "example" not in point
    assert point.startswith("Docs at")


def test_markup_and_html_in_the_notes_never_survive():
    body = "- <script>alert(1)</script>**Bold** [link](https://example.com/a) <img src=x>\n"

    assert highlights(body) == ("alert(1)Bold link",)


def test_at_most_four_highlights_are_kept_and_a_long_one_is_cut():
    body = "\n".join(f"- point {n} " + "word " * 80 for n in range(6))

    kept = highlights(body)

    assert len(kept) == 4
    assert all(len(point) <= 220 for point in kept)
    assert kept[0].startswith("point 0") and kept[0].endswith("...")


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/releases/tag/x",
        'https://github.com/marketcalls/openalgo/releases/tag/x" onclick="x',
        "javascript:alert(1)",
        None,
    ],
)
def test_a_release_page_elsewhere_is_never_linked(url):
    release = release_from_payload(_payload(html_url=url))

    assert release is not None and release.url == LATEST_RELEASE_PAGE


# ---------------------------------------------------------------------------
# The check
# ---------------------------------------------------------------------------


def test_the_check_asks_github_and_sends_nothing_about_the_install(github):
    checker.check(_no_wait, time.monotonic())

    assert len(github.requests) == 1
    request = github.requests[0]
    assert request.method == "GET"
    assert str(request.url) == checker.RELEASES_API
    assert request.headers["User-Agent"] == "OpenAlgo-update-check"
    sent = " ".join(f"{name}: {value}" for name, value in request.headers.items())
    assert CURRENT not in sent
    assert request.extensions["timeout"]["read"] == checker.REQUEST_TIMEOUT_SECONDS


def test_a_newer_release_is_shown_with_the_steps_for_this_install(github):
    checker.check(_no_wait, time.monotonic())

    update = checker.status()["update"]
    assert update["version"] == "2.0.4.3"
    assert update["url"] == TAG_PAGE
    assert update["install"] == {"kind": "git", "label": "Git checkout"}
    assert update["steps"][0]["commands"]
    assert update["guide_url"] == UPGRADE_GUIDE


def test_the_running_version_or_an_older_one_shows_nothing(github, isolated):
    github.answer = lambda request: httpx.Response(200, json=_payload(name="v2.0.4.2"))

    checker.check(_no_wait, time.monotonic())

    assert checker.status() == {"enabled": True, "current_version": CURRENT, "update": None}
    assert isolated.published == []


def test_a_release_whose_name_has_no_version_is_no_update(github):
    github.answer = lambda request: httpx.Response(200, json=_payload(name="openalgo-next"))

    assert checker.check(_no_wait, time.monotonic()) == checker.RETRY_AFTER_ERROR_SECONDS
    assert checker.status()["update"] is None


def _raise(error: Exception):
    def answer(request):
        raise error

    return answer


@pytest.mark.parametrize(
    "answer",
    [
        lambda request: httpx.Response(403, json={"message": "API rate limit exceeded"}),
        lambda request: httpx.Response(500, text="oops"),
        lambda request: httpx.Response(200, text="<html>not json</html>"),
        lambda request: httpx.Response(200, json=[{"name": "v9.9.9.9"}]),
        _raise(httpx.ConnectError("offline")),
        _raise(httpx.ReadTimeout("slow")),
    ],
    ids=["rate-limited", "server-error", "bad-json", "wrong-shape", "offline", "timeout"],
)
def test_a_failed_check_shows_nothing_and_tries_again_in_an_hour(github, isolated, answer):
    github.answer = answer

    delay = checker.check(_no_wait, time.monotonic())

    assert delay == checker.RETRY_AFTER_ERROR_SECONDS
    assert checker.status()["update"] is None
    assert isolated.published == []


def test_a_failed_check_keeps_the_last_answer(github):
    checker.check(_no_wait, time.monotonic())
    github.answer = lambda request: httpx.Response(500)

    checker.check(_no_wait, time.monotonic())

    assert checker.status()["update"]["version"] == "2.0.4.3"


def test_the_answer_is_kept_and_checked_again_every_twelve_hours(github):
    github.answer = lambda request: httpx.Response(200, json=_payload(name="v2.0.4.2"))
    waits: list[float] = []

    def wait(seconds: float) -> bool:
        waits.append(seconds)
        for _ in range(5):
            checker.status()
        return len(waits) == 3

    checker.run(wait)

    assert waits == [0.0, checker.CHECK_EVERY_SECONDS, checker.CHECK_EVERY_SECONDS]
    assert len(github.requests) == 2, "reading the answer must never ask GitHub again"


def test_after_an_error_the_next_check_is_an_hour_away(github):
    github.answer = lambda request: httpx.Response(503)
    waits: list[float] = []

    def wait(seconds: float) -> bool:
        waits.append(seconds)
        return len(waits) == 2

    checker.run(wait)

    assert waits == [0.0, checker.RETRY_AFTER_ERROR_SECONDS]


def test_a_check_that_raises_does_not_end_the_checker(github, monkeypatch):
    def broken():
        raise RuntimeError("unexpected")

    monkeypatch.setattr(checker, "fetch_latest", broken)
    waits: list[float] = []

    def wait(seconds: float) -> bool:
        waits.append(seconds)
        return len(waits) == 3

    checker.run(wait)

    assert waits == [0.0, checker.RETRY_AFTER_ERROR_SECONDS, checker.RETRY_AFTER_ERROR_SECONDS]


# ---------------------------------------------------------------------------
# Switched off
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", ["False", "'false'", "0", "off", " NO "])
def test_switched_off_no_request_is_made_and_nothing_shows(github, monkeypatch, value):
    monkeypatch.setenv(checker.SWITCH, value)
    spawned: list = []
    monkeypatch.setattr(checker, "spawn_background", lambda work, name: spawned.append(name))
    checker._latest.release = _release()

    assert checker.start() is False
    assert spawned == []
    assert github.requests == []
    assert checker.status() == {"enabled": False, "current_version": CURRENT, "update": None}


@pytest.mark.parametrize("value", [None, "True", "'TRUE'", "yes"])
def test_a_missing_or_on_value_keeps_the_check_on(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(checker.SWITCH, raising=False)
    else:
        monkeypatch.setenv(checker.SWITCH, value)

    assert checker.enabled() is True


def test_start_runs_one_checker_for_the_process(monkeypatch):
    spawned: list[str] = []
    hooks: list[str] = []
    monkeypatch.setattr(checker, "spawn_background", lambda work, name: spawned.append(name))
    monkeypatch.setattr(
        checker, "register_shutdown_hook", lambda fn, name, budget_s: hooks.append(name)
    )

    assert checker.start() is True
    assert checker.start() is False
    assert spawned == ["UpdateCheck"]
    assert hooks == ["update-check"]


# ---------------------------------------------------------------------------
# The steps for each install
# ---------------------------------------------------------------------------


@pytest.fixture
def host(monkeypatch):
    state = SimpleNamespace(docker=False, termux=False)
    monkeypatch.setattr(install_kind_module, "in_container", lambda: state.docker)
    monkeypatch.setattr(install_kind_module, "in_termux", lambda: state.termux)
    return state


@pytest.fixture
def markers(tmp_path, monkeypatch):
    """The container marker files, moved under tmp_path, and no Kubernetes variable."""
    docker, podman = tmp_path / ".dockerenv", tmp_path / "run" / ".containerenv"
    monkeypatch.setattr(install_kind_module, "CONTAINER_MARKERS", (docker, podman))
    monkeypatch.delenv("KUBERNETES_SERVICE_HOST", raising=False)
    return SimpleNamespace(docker=docker, podman=podman)


@pytest.mark.parametrize("engine", ["docker", "podman"])
def test_docker_and_podman_containers_are_containers(markers, engine):
    marker = getattr(markers, engine)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("", encoding="utf-8")

    assert install_kind_module.in_container() is True


def test_a_kubernetes_pod_is_a_container(markers, monkeypatch):
    monkeypatch.setenv("KUBERNETES_SERVICE_HOST", "10.96.0.1")

    assert install_kind_module.in_container() is True


def test_a_host_without_a_marker_is_not_a_container(markers):
    assert install_kind_module.in_container() is False


def test_each_install_is_told_apart(host, tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    clone = tmp_path / "clone"
    (clone / ".git").mkdir(parents=True)
    detect = install_kind_module.install_kind

    assert detect(plain, "linux") == "plain"
    assert detect(clone, "linux") == "git"
    assert detect(clone, "win32") == "git"
    host.termux = True
    assert detect(clone, "linux") == "termux"
    host.docker = True
    assert detect(plain, "linux") == "docker"


def test_a_clone_under_the_server_folder_is_a_server_install(host, tmp_path, monkeypatch):
    monkeypatch.setattr(install_kind_module, "SERVER_ROOT", tmp_path)
    clone = tmp_path / "openalgo"
    (clone / ".git").mkdir(parents=True)

    assert install_kind_module.install_kind(clone, "linux") == "server"
    assert install_kind_module.install_kind(clone, "darwin") == "git"


def _commands(kind: InstallKind, platform: str = "linux") -> list[str]:
    return [command for step in steps_for(kind, platform) for command in step.commands]


def test_each_install_gets_its_own_steps():
    assert _commands("docker") == [
        "./docker-run.sh pull",
        "./docker-run.sh restart",
        "git pull",
        "docker compose build --no-cache",
        "docker compose up -d",
    ]
    assert _commands("server") == ["sudo bash install/update.sh"]
    assert _commands("git", "darwin") == ["bash install/update.sh", "uv run app.py"]
    assert _commands("git", "win32") == ["install\\update.bat", "uv run app.py"]
    assert _commands("termux") == [
        "mkdir -p db/backup",
        "cp db/*.db db/backup/",
        "git pull",
        "uv sync",
        "uv run upgrade/migrate_all.py",
        "uv run app.py",
    ]
    assert _commands("plain") == ["uv sync", "uv run upgrade/migrate_all.py", "uv run app.py"]


@pytest.mark.parametrize("kind", ["docker", "termux", "server", "git", "plain"])
def test_every_command_runs_on_its_own_line(kind):
    """Windows PowerShell 5.1 has no ``&&``; one command per line works in every shell."""
    assert all("&&" not in command for command in _commands(kind, "win32"))


def test_the_steps_read_as_numbered_lines_for_a_chat():
    assert step_lines(steps_for("git", "linux")) == (
        "1. In the OpenAlgo folder, run the update script. It backs up your databases, pulls "
        "the code, updates the dependencies and runs the database migrations.\n"
        "    bash install/update.sh",
        "2. Then stop OpenAlgo and start it again.\n    uv run app.py",
    )


# ---------------------------------------------------------------------------
# The log line and the alert
# ---------------------------------------------------------------------------


def test_a_newer_release_is_logged_once_per_process(github, monkeypatch):
    logged: list[tuple] = []
    monkeypatch.setattr(notices.logger, "info", lambda *args: logged.append(args))

    checker.check(_no_wait, time.monotonic())
    checker.check(_no_wait, time.monotonic())

    assert len(logged) == 1
    assert "2.0.4.3" in logged[0] and CURRENT in logged[0]


def test_the_alert_waits_for_the_chat_apps_to_start(github, isolated):
    waited: list[float] = []

    def wait(seconds: float) -> bool:
        waited.append(seconds)
        return False

    checker.check(wait, time.monotonic())

    assert len(waited) == 1
    assert (
        checker.ANNOUNCE_AFTER_START_SECONDS - 5 < waited[0] <= checker.ANNOUNCE_AFTER_START_SECONDS
    )
    assert len(isolated.published) == 1


def test_a_check_stopped_while_waiting_announces_nothing(github, isolated):
    checker.check(lambda seconds: True, time.monotonic())

    assert isolated.published == []


def test_a_release_is_announced_once_per_version_across_restarts(isolated):
    assert notices.announce(_release(), CURRENT) is True
    assert notices.announce(_release(), CURRENT) is False
    notices._reset_for_tests()
    assert notices.announce(_release(), CURRENT) is False, "a restart sent it again"

    assert notices.announce(_release((2, 0, 4, 4)), CURRENT) is True
    assert [event.version for event in isolated.published] == ["2.0.4.3", "2.0.4.4"]


def test_the_alert_names_the_release_and_how_to_update(isolated):
    notices.announce(_release(), CURRENT)

    (event,) = isolated.published
    assert isinstance(event, ReleaseAvailableEvent)
    assert event.topic == RELEASE_TOPIC
    assert event.username == "trader"
    assert (event.version, event.current_version) == ("2.0.4.3", CURRENT)
    assert event.url == TAG_PAGE
    assert event.install == "Git checkout"
    assert event.steps == step_lines(steps_for("git"))
    assert event.guide == UPGRADE_GUIDE


def test_a_stored_version_that_is_not_this_release_never_blocks_it(isolated):
    """A misread name stored 3.12 before; 2.0.4.4 and every later release are still sent."""
    notices.STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    notices.STATE_FILE.write_text('{"announced": "3.12"}', encoding="utf-8")

    assert notices.announce(_release((2, 0, 4, 4)), CURRENT) is True
    notices._reset_for_tests()
    assert notices.announce(_release((2, 0, 4, 5)), CURRENT) is True
    assert [event.version for event in isolated.published] == ["2.0.4.4", "2.0.4.5"]


def test_the_release_before_a_pulled_one_can_be_announced(isolated):
    """GitHub's latest release is the newest; one announced above it was taken down."""
    notices.announce(_release((2, 0, 4, 4)), CURRENT)
    notices._reset_for_tests()

    assert notices.announce(_release((2, 0, 4, 3)), CURRENT) is True
    notices._reset_for_tests()
    assert notices.announce(_release((2, 0, 4, 3)), CURRENT) is False


def test_with_no_admin_account_nothing_is_announced_until_one_exists(isolated, monkeypatch):
    monkeypatch.setattr(notices, "_admin_username", lambda: None)
    assert notices.announce(_release(), CURRENT) is False
    assert not notices.STATE_FILE.exists()

    monkeypatch.setattr(notices, "_admin_username", lambda: "trader")
    assert notices.announce(_release(), CURRENT) is True


def test_a_failed_admin_lookup_leaves_the_release_for_the_next_check(isolated, monkeypatch):
    def broken():
        raise RuntimeError("unexpected")

    monkeypatch.setattr(notices, "_admin_username", broken)
    with pytest.raises(RuntimeError):
        notices.announce(_release(), CURRENT)

    monkeypatch.setattr(notices, "_admin_username", lambda: "trader")
    assert notices.announce(_release(), CURRENT) is True


def test_the_alert_goes_to_the_admin_account(monkeypatch):
    import database.user_db as user_db

    monkeypatch.setattr(user_db, "find_user_by_username", lambda: SimpleNamespace(username="admin"))
    assert ADMIN_USERNAME() == "admin"

    monkeypatch.setattr(user_db, "find_user_by_username", lambda: None)
    assert ADMIN_USERNAME() is None


def test_an_unreadable_admin_account_announces_nothing(monkeypatch):
    from sqlalchemy.exc import OperationalError

    import database.user_db as user_db

    def unreadable():
        raise OperationalError("SELECT", {}, Exception("database is locked"))

    monkeypatch.setattr(user_db, "find_user_by_username", unreadable)

    assert ADMIN_USERNAME() is None


def test_an_unwritable_state_file_still_announces_once_per_process(isolated, monkeypatch, tmp_path):
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("", encoding="utf-8")
    monkeypatch.setattr(notices, "STATE_FILE", blocker / "update_check.json")

    assert notices.announce(_release(), CURRENT) is True
    assert notices.announce(_release(), CURRENT) is False
    assert len(isolated.published) == 1


# ---------------------------------------------------------------------------
# Through the alerts router
# ---------------------------------------------------------------------------


def _channel(name: str):
    channel = get_channel(name)
    assert channel is not None
    return channel


def _alert():
    alert = router.alert_for(_event())
    assert alert is not None
    return alert


def _event() -> ReleaseAvailableEvent:
    return ReleaseAvailableEvent(
        username="trader",
        version="2.0.4.3",
        current_version=CURRENT,
        url=TAG_PAGE,
        highlights=("Run migrate_all.py once.",),
        install="Git checkout",
        steps=step_lines(steps_for("git", "linux")),
        guide=UPGRADE_GUIDE,
    )


def test_openalgo_updates_is_a_group_on_the_alerts_page():
    group = next(category for category in CATEGORIES if category.id == OPENALGO_UPDATES)

    assert group.label == "OpenAlgo updates"
    assert CATEGORY_BY_TOPIC[RELEASE_TOPIC] == OPENALGO_UPDATES


@pytest.mark.parametrize("name", ["telegram", "whatsapp"])
def test_telegram_and_whatsapp_receive_it_by_default(name):
    assert settings.defaults(_channel(name)).receives(OPENALGO_UPDATES)


def test_a_release_raises_an_alert_for_the_admin():
    alert = router.alert_for(_event())

    assert alert is not None
    assert (alert.category, alert.api_type, alert.username) == (
        OPENALGO_UPDATES,
        RELEASE_NOTICE,
        "trader",
    )


def test_the_message_says_what_is_new_and_how_to_update():
    alert = _alert()

    message = build_message(alert.api_type, alert.request_data, alert.response_data)

    assert message.title == RELEASE_TITLE
    assert message.banner is None, "a release is not an order: no mode banner"
    assert message.lines[0] == f"Version: 2.0.4.3 (this install runs {CURRENT})"
    assert message.lines[1] == "What is new:\n- Run migrate_all.py once."
    assert message.lines[2].startswith("How to update (Git checkout):\n1. In the OpenAlgo folder")
    assert "    bash install/update.sh" in message.lines[2]
    assert message.lines[3:] == (f"Release notes: {TAG_PAGE}", f"Upgrade guide: {UPGRADE_GUIDE}")


def test_the_only_links_in_the_message_are_the_release_page_and_the_guide(isolated):
    body = "- Faster: see https://evil.example/notes and www.evil.example\n"
    release = release_from_payload(_payload(body=body))
    assert release is not None
    notices.announce(release, CURRENT)
    (event,) = isolated.published
    alert = router.alert_for(event)
    assert alert is not None

    message = build_message(alert.api_type, alert.request_data, alert.response_data)

    text = "\n".join(message.lines)
    assert re.findall(r"(?:https?://|www\.)\S+", text) == [TAG_PAGE, UPGRADE_GUIDE]


def test_telegram_sends_it_escaped_and_without_a_mode_banner(monkeypatch):
    import services.telegram_alert_service as telegram

    sent: list[str] = []
    monkeypatch.setattr(telegram.telegram_alert_service, "is_bot_active", lambda: True)
    monkeypatch.setattr(
        telegram,
        "get_telegram_user_by_username",
        lambda username: {"telegram_id": 7, "notifications_enabled": True},
    )
    monkeypatch.setattr(
        telegram.alert_executor, "submit", lambda fn, telegram_id, message: sent.append(message)
    )
    _channel("telegram").deliver(_alert())

    (message,) = sent
    assert message.startswith(f"*{RELEASE_TITLE}*\n")
    assert "LIVE MODE" not in message
    assert "- Run migrate\\_all.py once." in message, "Telegram Markdown must not read _ as italics"
    assert "https://docs.openalgo.in/installation-guidelines/getting-started/upgrade" in message


def test_whatsapp_sends_it_to_the_paired_owner(monkeypatch):
    import services.whatsapp_alert_service as whatsapp

    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(
        whatsapp, "get_bot_config", lambda: {"is_paired": True, "owner_username": "trader"}
    )
    monkeypatch.setattr(whatsapp, "get_whatsapp_user_by_username", lambda username: None)
    monkeypatch.setattr(
        whatsapp.alert_executor, "submit", lambda fn, jid, message: sent.append((jid, message))
    )
    _channel("whatsapp").deliver(_alert())

    ((jid, message),) = sent
    assert jid == ""
    assert message.startswith(f"*{RELEASE_TITLE}*\nVersion: 2.0.4.3")
    assert "LIVE MODE" not in message


class Recording:
    """A channel that writes down the alerts it is handed."""

    def __init__(self, name: str):
        self.name = name
        self.label = name.title()
        self.received: list = []

    def deliver(self, alert) -> None:
        self.received.append(alert)


def test_a_release_reaches_each_channel_that_receives_the_group(monkeypatch):
    from subscribers import alert_subscriber

    bus = Bus()
    channels = (Recording("telegram"), Recording("whatsapp"), Recording("slack"))
    routed = {"telegram": True, "whatsapp": True, "slack": False}
    monkeypatch.setattr(alert_subscriber, "bus", bus)
    monkeypatch.setattr(alert_subscriber, "CHANNELS", channels)
    monkeypatch.setattr(
        router,
        "settings_for",
        lambda channel: settings.ChannelSettings(
            enabled=routed[channel.name], categories=frozenset({OPENALGO_UPDATES})
        ),
    )

    alert_subscriber.raise_alert(_event())
    (alert,) = bus.published
    alert_subscriber.deliver_alert(alert)

    assert [len(channel.received) for channel in channels] == [1, 1, 0]
    assert channels[0].received[0].username == "trader"


# ---------------------------------------------------------------------------
# GET /updates/status
# ---------------------------------------------------------------------------


@pytest.fixture
def app(monkeypatch):
    from flask import Flask

    from blueprints.updates import updates_bp

    monkeypatch.setattr(session_utils, "is_session_expiry_disabled", lambda: True)
    monkeypatch.setattr(auth_db, "get_sessions_revoked_at", lambda username: None)
    monkeypatch.setattr(auth_db, "get_pre_broker_revoked_at", lambda username: None)
    flask_app = Flask(__name__)
    flask_app.secret_key = "test-secret"
    flask_app.register_blueprint(updates_bp)
    return flask_app


def _signed_in(app, *, broker: bool = True):
    client = app.test_client()
    stamp = datetime.now(pytz.timezone("Asia/Kolkata")).isoformat()
    with client.session_transaction() as cookie:
        cookie.update({"user": "trader", "auth_at": stamp})
        if broker:
            cookie.update({"logged_in": True, "login_time": stamp})
    return client


def test_the_status_needs_a_signed_in_session(app):
    response = app.test_client().get("/updates/status", headers={"Accept": "application/json"})

    assert response.status_code == 401


def test_a_signed_in_trader_reads_the_newer_release(app):
    checker._latest.release = _release()

    response = _signed_in(app).get("/updates/status")

    assert response.status_code == 200
    data = response.get_json()["data"]
    assert data["enabled"] is True and data["current_version"] == CURRENT
    assert data["update"]["version"] == "2.0.4.3"
    assert data["update"]["highlights"] == list(_release().highlights)


def test_a_trader_before_a_broker_login_reads_it_too(app):
    checker._latest.release = _release()

    response = _signed_in(app, broker=False).get("/updates/status")

    assert response.status_code == 200
    assert response.get_json()["data"]["update"]["version"] == "2.0.4.3"


def test_the_status_never_asks_github(app, github):
    _signed_in(app).get("/updates/status")

    assert github.requests == []


def test_the_status_says_when_the_check_is_off(app, monkeypatch):
    monkeypatch.setenv(checker.SWITCH, "False")
    checker._latest.release = _release()

    data = _signed_in(app).get("/updates/status").get_json()["data"]

    assert data == {"enabled": False, "current_version": CURRENT, "update": None}
