"""Pause and Stop, which are not the same thing, and the difference is a position.

**Pause** ends the process and leaves whatever the run was holding exactly where
it is. A trader pauses a strategy to change a parameter, to look at what it is
doing, or before restarting the server: the position becomes theirs to manage
and the strategy stops deciding about it.

**Stop** closes what the run holds and then ends it. A trader stops a strategy
when they are finished with it.

Getting either one wrong costs money in a different direction, and neither
mistake is recoverable:

- Pausing when Stop was meant leaves a position nothing is watching.
- Stopping when Pause was meant spends a spread and gives up a position the
  trader wanted, to change a number.

So the two are separate calls, separate routes, and the one that spends is the
one the page asks about first. Each test below names the wrong implementation it
catches.
"""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

import services.openscript_commands as commands
import services.openscript_runner_service as service
from services.openscript_deployment import deployment_id

RUN = deployment_id("turn.oscript", "SYM1", "EXCH1", "1m")


class Child:
    """A run, as the registry holds one: it ends when it is told, or it does not."""

    def __init__(self, ends_when_asked=True):
        self.pid = 4242
        self.ends_when_asked = ends_when_asked
        self.signals: list[int] = []
        self.terminated = False
        self._alive = True

    def poll(self):
        return None if self._alive else 0

    def send_signal(self, number):
        self.signals.append(number)
        if self.ends_when_asked:
            self._alive = False

    def terminate(self):
        self.terminated = True
        self._alive = False

    def kill(self):
        self._alive = False

    def leaves_on_its_own(self):
        """What a run does once it has closed what it held."""
        self._alive = False


@pytest.fixture(autouse=True)
def quiet(tmp_path, monkeypatch):
    """Own registry, own instruction file, and no real waiting."""
    monkeypatch.setattr(commands, "COMMAND_FILE", tmp_path / "commands.json")
    monkeypatch.setattr(service, "RUNNING_RUNS", {})
    monkeypatch.setattr(service, "STOPPING_RUNS", set())
    monkeypatch.setattr(service, "CLOSE_SECONDS", 0.6)
    monkeypatch.setattr(service, "CLOSE_LOOK", 0.05)
    monkeypatch.setattr(service, "mark_stopped", lambda one: None)
    return tmp_path


def running(child):
    service.RUNNING_RUNS[RUN] = {
        "process": child,
        "pid": child.pid,
        "script": "turn.oscript",
        "run": RUN,
        "log_file": "",
    }
    return child


# ---------------------------------------------------------------------------
# Pause leaves the position
# ---------------------------------------------------------------------------


def test_pausing_never_asks_the_run_to_close_anything():
    """THE ONE THAT SPENDS MONEY IF IT IS WRONG.

    A trader pausing a strategy to change a parameter has not asked for the
    position to be closed. Closing it costs a spread and gives up a position
    they wanted, and no amount of undo brings it back.
    """
    running(Child())

    ok, message = service.stop_run(RUN)

    assert ok, message
    assert commands.all_commands() == {}, "pausing asked the run to close its position"
    assert RUN not in service.RUNNING_RUNS


def test_pausing_says_it_paused_and_never_says_it_closed():
    """The words a trader reads have to match what happened to their position."""
    running(Child())

    _ok, message = service.stop_run(RUN)

    assert "paused" in message
    assert "closed" not in message


# ---------------------------------------------------------------------------
# Stop closes first
# ---------------------------------------------------------------------------


def test_stopping_asks_the_run_to_close_and_waits_for_it_to_go():
    """THE ONE THIS FILE EXISTS FOR.

    Only the run knows its own size, because two deployments can hold the same
    instrument and squaring the account's net position in it would close
    somebody else's. So the run is asked, and this waits for it rather than
    terminating the process out from under the closing order.
    """
    child = running(Child(ends_when_asked=False))
    asked: list[str] = []

    def ask(run_id, what=commands.CLOSE):
        asked.append(run_id)
        commands.ask(run_id, what)
        # What a run does when it has closed what it held: it says so, then
        # leaves.
        commands.record_closed(run_id)
        child.leaves_on_its_own()

    service.ask_to_close = ask
    try:
        ok, message = service.stop_run(RUN, close=True)
    finally:
        service.ask_to_close = commands.ask

    assert ok, message
    assert asked == [RUN], "the run was never asked to close its position"
    assert child.terminated is False, "the process was killed out from under the closing order"
    assert "closed and stopped" in message


def test_a_run_that_does_not_close_stays_running_and_says_why():
    """THE ONE THAT LEAVES A POSITION UNWATCHED IF IT IS WRONG.

    The close did not happen, so the position is still there and something has
    to be able to stop it. Reporting success and dropping the run is how a
    position ends up with nothing managing it. This is the platform's own rule
    for a stop whose exit orders were refused.
    """
    child = running(Child(ends_when_asked=False))

    ok, message = service.stop_run(RUN, close=True)

    assert ok is False
    assert RUN in service.RUNNING_RUNS, "a run holding a position was dropped from the registry"
    assert child.terminated is False
    assert "still running" in message and "still holding" in message
    assert "Pause" in message, "the refusal does not say what a trader can do instead"


def test_a_run_that_leaves_without_confirming_its_close_is_not_reported_closed(monkeypatch):
    """THE ONE THAT TELLS A TRADER A POSITION IS CLOSED WHEN NOBODY KNOWS.

    A run leaves the same way after closing its position as after being told to
    stop or crashing, and a run taken over from an earlier worker reports no
    exit status at all, so its leaving proves nothing. Only its own word that
    the close is done does. Without it the Stop says so and says what to do.
    """
    stopped: list[str] = []
    monkeypatch.setattr(service, "mark_stopped", stopped.append)
    child = running(Child(ends_when_asked=False))

    def ask(run_id, what=commands.CLOSE):
        commands.ask(run_id, what)
        child.leaves_on_its_own()  # gone, without saying the position is closed

    monkeypatch.setattr(service, "ask_to_close", ask)
    ok, message = service.stop_run(RUN, close=True)

    assert ok is False
    assert message == service.CLOSE_UNCONFIRMED_MESSAGE
    assert "closed and stopped" not in message
    assert "Check your positions" in message
    assert RUN not in service.RUNNING_RUNS
    assert stopped == [RUN], "a Stop that ended the run must still stop the deployment"
    assert commands.all_commands() == {}


def test_the_success_message_is_unchanged_when_the_run_confirms(monkeypatch):
    child = running(Child(ends_when_asked=False))

    def ask(run_id, what=commands.CLOSE):
        commands.ask(run_id, what)
        commands.record_closed(run_id)
        child.leaves_on_its_own()

    monkeypatch.setattr(service, "ask_to_close", ask)
    assert service.stop_run(RUN, close=True) == (True, "closed and stopped")


def test_an_instruction_that_was_not_carried_out_is_not_left_to_be_retried():
    """Catches a closing order sent on every wake for the rest of the session.

    The run tried and did not manage it. Left in place the instruction is read
    again on the next wake, and again after that: one closing order a minute for
    a position that is not closing, and a log that says the same thing all day.
    """
    running(Child(ends_when_asked=False))

    service.stop_run(RUN, close=True)

    assert commands.all_commands() == {}


def test_stopping_a_run_that_is_not_running_is_not_reported_as_a_close():
    """An operator pressing Stop believes something is running."""
    ok, message = service.stop_run(RUN, close=True)

    assert ok is False
    assert "not running" in message


# ---------------------------------------------------------------------------
# The instruction file
# ---------------------------------------------------------------------------


def test_a_confirmed_close_is_not_an_instruction():
    """``closed`` is read by the parent; a run never acts on it."""
    commands.ask(RUN)
    commands.record_closed(RUN)

    assert commands.command_for(RUN) == commands.CLOSED
    assert commands.close_confirmed(RUN) is True
    assert commands.command_for(RUN) != commands.CLOSE


def test_a_close_is_never_written_back_after_the_parent_cleared_it():
    """A run confirming late must not leave an instruction for its next start."""
    commands.record_closed(RUN)

    assert commands.all_commands() == {}
    assert commands.close_confirmed(RUN) is False


# ---------------------------------------------------------------------------
# The run's own side of a close
# ---------------------------------------------------------------------------

RUNNER_PATH = Path(__file__).resolve().parents[1] / "openscript_host" / "openscript_runner.py"


def _child_program():
    spec = importlib.util.spec_from_file_location("openscript_child_close_under_test", RUNNER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Session:
    """What the run's loop reads of a session: a close that works, or does not."""

    def __init__(self, flat: bool):
        self.stopping = False
        self.options = SimpleNamespace(strategy_name=RUN)
        self.live = None
        self._times: list[int] = []
        self._from_feed: set[int] = set()
        self.flat = flat
        self.flattened = 0

    def flatten(self):
        self.flattened += 1
        return self.flat

    def cycle(self):
        return None


def _one_wake(child, session):
    options = SimpleNamespace(cycles=1, poll_seconds=0.0)
    feed = SimpleNamespace(live=False)
    return child._loop(session, options, feed, 0)


def test_the_run_confirms_a_close_before_it_leaves():
    child = _child_program()
    commands.ask(RUN)
    session = _Session(flat=True)

    code = _one_wake(child, session)

    assert code == child.EXIT_OK and session.flattened == 1
    assert commands.close_confirmed(RUN) is True


def test_the_run_confirms_nothing_when_its_close_did_not_fill():
    child = _child_program()
    commands.ask(RUN)
    session = _Session(flat=False)

    _one_wake(child, session)

    assert session.flattened == 1
    assert commands.close_confirmed(RUN) is False
    assert commands.all_commands() == {}, "a close it could not make is left to be retried"


def test_an_instruction_survives_the_worker_that_wrote_it(quiet):
    """It is read by another process, so it has to be on disk and not in memory."""
    commands.ask(RUN)

    assert json.loads((quiet / "commands.json").read_text(encoding="utf-8"))[RUN]["what"] == "close"
    assert commands.command_for(RUN) == commands.CLOSE


def test_an_instruction_is_cleared_by_name_and_leaves_the_others():
    other = deployment_id("turn.oscript", "SYM2", "EXCH1", "1m")
    commands.ask(RUN)
    commands.ask(other)

    commands.clear(RUN)

    assert commands.command_for(RUN) == ""
    assert commands.command_for(other) == commands.CLOSE


def test_an_instruction_this_does_not_recognise_is_never_recorded():
    """Catches a file that can carry anything.

    A child acts on what it reads here. A word it does not recognise is one it
    has to ignore, and a word nothing wrote is one nothing should act on.
    """
    commands.ask(RUN, "square-everything")
    commands.ask("not-a-deployment", commands.CLOSE)

    assert commands.all_commands() == {}


def test_an_unreadable_instruction_file_is_no_instruction(quiet):
    """Catches a run that stops trading over a file it could not parse.

    A run holding a position that refused to go on because of this would be
    worse than one that misses an instruction and is asked again in a moment.
    """
    (quiet / "commands.json").write_text("{ not json", encoding="utf-8")

    assert commands.all_commands() == {}
    assert commands.command_for(RUN) == ""


def test_nothing_in_the_command_module_needs_the_platform_to_import():
    """THE ONE THAT BROKE THE RUNNER.

    The child that reads this file is a separate process with its own working
    directory, and it deliberately does not attach to the platform's logging.
    Importing that at module level made the runner fail at startup, before it
    had read a single argument, on a path it was never going to write to.
    """
    import ast
    from pathlib import Path

    source = Path(service.__file__).parent / "openscript_commands.py"
    tree = ast.parse(source.read_text(encoding="utf-8"))
    top = [node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))]
    names = {getattr(node, "module", "") or "" for node in top}

    assert not {one for one in names if one.startswith("utils.")}, names
    assert not {one for one in names if one.startswith("database.")}, names
    assert not {one for one in names if one.startswith("blueprints.")}, names


# ---------------------------------------------------------------------------
# A close measures the run only once nothing of it is still working
# ---------------------------------------------------------------------------


class _Ledger:
    """Enough of the engine's ledger for a close: settled fills make the size."""

    def __init__(self, sides):
        self.sides = sides
        self.frames = []
        self.held = 0.0

    def deliver(self, frame):
        self.frames.append(frame)

    def settle(self):
        for frame in self.frames:
            if frame.status == "filled":
                self.held += self.sides[frame.intent_id] * frame.filled_qty
        self.frames = []
        return []

    def size(self):
        return self.held


class _Broker:
    """The platform as a run's client sees it, for one entry order and a close."""

    def __init__(
        self, entry_status, cancel_takes=True, readable=True, setting="live", close_to="live"
    ):
        self.status = {"ENTRY7": entry_status}
        self.cancel_takes = cancel_takes
        self.readable = readable
        self.setting = setting
        self.close_to = close_to
        self.placed: list[dict] = []
        self.cancelled: list[str] = []

    def analyzerstatus(self, **_ignored):
        return {"status": "success", "data": {"analyze_mode": self.setting == "analyzer"}}

    def placeorder(self, **order):
        self.placed.append(order)
        self.status["CLOSE1"] = "complete"
        answer = {"status": "success", "orderid": "CLOSE1"}
        if self.close_to == "analyzer":
            answer["mode"] = "analyze"
        return answer

    def cancelorder(self, order_id, strategy):
        self.cancelled.append(order_id)
        if self.cancel_takes and self.status.get(order_id) == "open":
            self.status[order_id] = "cancelled"
        return {"status": "success"}

    def orderstatus(self, order_id, strategy):
        if not self.readable and order_id != "CLOSE1":
            raise ConnectionError("the platform did not answer")
        return {
            "status": "success",
            "data": {
                "order_status": self.status[order_id],
                "quantity": 50,
                "average_price": 800.0,
            },
        }


def _closing_session(child, broker):
    """A run that sent BUY 50 (intent 7, order ENTRY7) and has not folded it yet."""
    session = child.Session.__new__(child.Session)
    session.ledger = _Ledger({7: +1})
    session._open = {7}
    session._orders = {7: "ENTRY7"}
    session._shares = {}
    session.client = broker
    session.engine = SimpleNamespace(OrderFrame=lambda **frame: SimpleNamespace(**frame))
    session.options = SimpleNamespace(strategy_name=RUN, symbol="SBIN", exchange="NSE")
    session.product = "MIS"
    session._destination = "live"
    return session


def test_a_fill_the_run_has_not_folded_yet_is_closed():
    """THE ONE THAT LEFT 50 SBIN WITH NOTHING MANAGING IT.

    The entry filled a second before Stop, and the run folds a fill only when it
    next executes, so its size still read 0: it said nothing was open, sent no
    order, and confirmed a close while the account held the position.
    """
    child = _child_program()
    broker = _Broker("complete")
    session = _closing_session(child, broker)

    assert session.flatten(wait_seconds=1.0) is True

    assert [(one["action"], one["quantity"]) for one in broker.placed] == [("SELL", 50)]
    assert broker.cancelled == [], "a filled order was sent a cancellation"


def test_a_close_is_not_sent_once_the_analyzer_setting_has_changed(capsys):
    """THE CLOSE THAT READ AS DONE WHILE THE LIVE POSITION STAYED OPEN.

    The entry went live, the analyzer was turned on, and Stop sent the close to
    the sandbox, which filled it at once: the run said it held nothing and left.
    """
    child = _child_program()
    broker = _Broker("complete", setting="analyzer")
    session = _closing_session(child, broker)

    assert session.flatten(wait_seconds=1.0) is False

    assert broker.placed == [], "the close was sent to a destination the entry never went to"
    said = capsys.readouterr().out
    assert "not sent" in said
    assert "Closed" not in said


def test_a_close_answered_from_the_other_destination_is_not_reported_closed(capsys):
    """The setting can change between reading it and sending the close."""
    child = _child_program()
    broker = _Broker("complete", setting="live", close_to="analyzer")
    session = _closing_session(child, broker)

    assert session.flatten(wait_seconds=1.0) is False

    assert len(broker.placed) == 1
    said = capsys.readouterr().out
    assert "still open" in said
    assert "Closed" not in said


def test_a_resting_order_is_cancelled_before_the_run_measures_itself():
    """A limit or stop order counts as nothing held, and could fill after the run left."""
    child = _child_program()
    broker = _Broker("open")
    session = _closing_session(child, broker)

    assert session.flatten(wait_seconds=1.0) is True

    assert broker.cancelled == ["ENTRY7"]
    assert broker.placed == [], "nothing had filled, so there was nothing to close"
    assert session._open == set()


def test_an_order_that_does_not_cancel_leaves_the_run_running():
    child = _child_program()
    broker = _Broker("open", cancel_takes=False)
    session = _closing_session(child, broker)

    assert session.flatten(wait_seconds=0.2) is False

    assert broker.placed == []
    assert session._open == {7}, "the run forgot an order that is still working"


def test_an_order_that_cannot_be_read_leaves_the_run_running():
    child = _child_program()
    broker = _Broker("complete", readable=False)
    session = _closing_session(child, broker)

    assert session.flatten(wait_seconds=0.2) is False

    assert broker.placed == []


# ---------------------------------------------------------------------------
# The instruction file is changed by several processes at once
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[1]

_WRITER = r"""
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import services.openscript_commands as commands
commands.COMMAND_FILE = Path(sys.argv[2])
start, action, run_id, rounds = float(sys.argv[3]), sys.argv[4], sys.argv[5], int(sys.argv[6])
while time.time() < start:
    pass
for _ in range(rounds):
    if action == "closed":
        commands.record_closed(run_id)
    else:
        commands.ask(run_id)
        commands.clear(run_id)
"""


def _writers(command_file, jobs, rounds=1):
    """Start one process per (action, run) at the same instant, and wait for all."""
    import subprocess
    import sys
    import time

    start = time.time() + 2.0
    procs = [
        subprocess.Popen(
            [
                sys.executable,
                "-c",
                _WRITER,
                str(REPO_ROOT),
                str(command_file),
                str(start),
                action,
                run_id,
                str(rounds),
            ],
            cwd=str(command_file.parent),
        )
        for action, run_id in jobs
    ]
    for proc in procs:
        assert proc.wait(timeout=60) == 0


def _runs(count):
    return [deployment_id("turn.oscript", f"OTHER{i}", "EXCH1", "1m") for i in range(count)]


def test_closes_confirmed_at_the_same_instant_are_all_kept(quiet):
    """THE ONE THAT REPORTED A STOP THAT WORKED AS UNCONFIRMED.

    Every run writes its ``closed`` from its own process. Two that read the file
    before either wrote each wrote back what they read plus their own change, so
    one of the two was lost: measured, one in every round when started together.
    """
    runs = _runs(3)
    for _ in range(2):
        for run in runs:
            commands.ask(run)

        _writers(quiet / "commands.json", [("closed", run) for run in runs])

        assert all(commands.close_confirmed(run) for run in runs), commands.all_commands()
        for run in runs:
            commands.clear(run)


def test_changes_from_other_processes_never_lose_an_outstanding_close(quiet):
    """A lost ``close`` leaves a Stop waiting out its whole timeout."""
    waiting = RUN
    commands.ask(waiting)

    _writers(quiet / "commands.json", [("churn", run) for run in _runs(3)], rounds=20)

    assert commands.command_for(waiting) == commands.CLOSE


def test_a_file_that_could_not_be_read_is_not_written_over(quiet, monkeypatch):
    """Read as holding nothing, the change wrote every other run's instruction away."""
    other = deployment_id("turn.oscript", "SYM9", "EXCH1", "1m")
    commands.ask(other)
    real_read_text = Path.read_text

    def refused(self, *args, **kwargs):
        if self == commands.COMMAND_FILE:
            raise PermissionError("in use by another process")
        return real_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", refused)
    monkeypatch.setattr(commands, "_READ_RETRY_SECONDS", 0.0)
    commands.ask(RUN)
    monkeypatch.setattr(Path, "read_text", real_read_text)

    assert commands.command_for(other) == commands.CLOSE, "an unrelated instruction was wiped"


def test_a_change_that_changes_nothing_is_not_written(quiet):
    """Every write is a moment another process can be refused a read."""
    commands.record_closed(RUN)
    commands.clear(RUN)

    assert not (quiet / "commands.json").exists()
