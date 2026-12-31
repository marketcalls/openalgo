"""A message sent into a running engine reply, read at the protocol and the run.

Claude Code 2.1.337 takes a stdin message written mid-answer into its next
model call: it ends the first answer with a ``result`` whose
``queued_turn_count`` is 0, starts a turn with a new ``init``, replays the
message with the ``uuid`` it was sent with, then answers it. Codex takes one
with ``turn/steer`` on the running turn.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from services.agent.engines import run as engine_run
from services.agent.engines.claude import SPEC as CLAUDE
from services.agent.engines.claude_stream import (
    NOT_TAKEN_IN,
    STEERED_SILENT,
    ClaudeStream,
)
from services.agent.engines.codex import SPEC as CODEX
from services.agent.engines.codex_stream import CodexStream
from services.agent.engines.turn import Step, TurnRequest
from services.agent.frames import Done, DoneReason, Error, Notice, NoticeLevel, Steered, Usage

USAGE = {"input_tokens": 10, "output_tokens": 5}


def request(kind: str = "claude_code") -> TurnRequest:
    return TurnRequest(engine_kind=kind, conversation_id=1, message="hi", system_prompt="S")


def line(message: dict) -> bytes:
    return json.dumps(message).encode("utf-8")


def init() -> bytes:
    return line(
        {
            "type": "system",
            "subtype": "init",
            "session_id": "s-1",
            "model": "claude-sonnet-5-5",
            "tools": [],
            "mcp_servers": [],
        }
    )


def result(queued: int = 0) -> bytes:
    return line(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "session_id": "s-1",
            "queued_turn_count": queued,
            "usage": USAGE,
        }
    )


def replay(ident: str, text: str = "And BANKNIFTY?") -> bytes:
    message = {"role": "user", "content": text}
    return line({"type": "user", "isReplay": True, "uuid": ident, "message": message})


def delta(text: str) -> bytes:
    event = {
        "type": "content_block_delta",
        "index": 0,
        "delta": {"type": "text_delta", "text": text},
    }
    return line({"type": "stream_event", "event": event})


def started() -> ClaudeStream:
    stream = ClaudeStream(CLAUDE, request())
    step = stream.on_line(init())
    assert step.violation is None and not step.finished
    return stream


def steered(stream: ClaudeStream, text: str = "And BANKNIFTY?") -> str:
    """Send ``text`` mid-answer; the uuid it went with."""
    sent = stream.steer(text, time.monotonic())
    assert sent is not None and len(sent) == 1
    message = json.loads(sent[0])
    assert message["message"] == {"role": "user", "content": text}
    return message["uuid"]


def held(stream: ClaudeStream) -> str:
    """A reply whose first answer ended with a message sent mid-answer not yet read."""
    ident = steered(stream)
    step = stream.on_line(result())
    assert (step.frames, step.finished) == ([], False)
    return ident


class TestClaude:
    def test_the_cli_is_asked_to_replay_what_it_reads(self, tmp_path: Path):
        args = ClaudeStream(CLAUDE, request()).launch(tmp_path, {})

        assert "--replay-user-messages" in args

    def test_nothing_is_sent_before_the_cli_has_started(self):
        stream = ClaudeStream(CLAUDE, request())

        assert stream.steer("And BANKNIFTY?", time.monotonic()) is None

    def test_the_reply_splits_where_the_cli_replays_the_message(self):
        stream = started()
        ident = held(stream)

        assert stream.on_line(init()).frames == []
        assert stream.on_line(replay(ident)).frames == [Steered(content="And BANKNIFTY?")]
        stream.on_line(delta("Answering."))
        step = stream.on_line(result())

        usage, done = step.frames
        assert isinstance(usage, Usage)
        assert (usage.input_tokens, usage.output_tokens) == (20, 10)
        assert done == Done(reason=DoneReason.STOP) and step.finished

    def test_the_first_prompt_replayed_is_not_a_message_sent_mid_answer(self):
        stream = started()

        assert stream.on_line(replay("prompt-replay", "hi")).frames == []

    def test_a_turn_the_cli_says_is_queued_holds_the_reply(self):
        stream = started()

        step = stream.on_line(result(queued=1))

        assert (step.frames, step.finished) == ([], False)

    def test_a_message_the_cli_never_reads_ends_the_reply_with_a_notice(self):
        stream = started()
        held(stream)

        step = stream.on_tick(time.monotonic() + 5)

        usage, notice, done = step.frames
        assert isinstance(usage, Usage) and usage.input_tokens == 10
        assert notice == Notice(level=NoticeLevel.WARNING, message=NOT_TAKEN_IN)
        assert done == Done(reason=DoneReason.STOP) and step.finished
        assert stream.steer("Too late", time.monotonic()) is None

    def test_a_message_sent_while_the_reply_is_held_waits_its_own_grace(self):
        stream = started()
        held(stream)
        later = time.monotonic() + 1.5

        assert stream.steer("And FINNIFTY?", later) is not None

        assert stream.on_tick(later + 1).frames == []

    def test_a_turn_that_starts_and_stays_silent_is_closed(self):
        stream = started()
        held(stream)
        stream.on_line(init())

        step = stream.on_tick(time.monotonic() + 31)

        usage, error, done = step.frames
        assert isinstance(usage, Usage)
        assert isinstance(error, Error) and error.message == STEERED_SILENT
        assert done == Done(reason=DoneReason.INCOMPLETE) and step.finished

    def test_the_turns_first_words_end_the_silence_wait(self):
        """A steered answer that then runs a slow tool is not cut off."""
        stream = started()
        ident = held(stream)
        stream.on_line(init())
        stream.on_line(replay(ident))
        stream.on_line(delta("Answering."))

        assert stream.on_tick(time.monotonic() + 600) == Step()


class TestCodex:
    def test_nothing_is_sent_before_the_turn_has_started(self):
        stream = CodexStream(CODEX, request("codex"))

        assert stream.steer("And BANKNIFTY?", time.monotonic()) is None


class TestRun:
    def test_a_run_that_is_not_running_takes_nothing(self):
        assert engine_run.steer_run("no-such-run", "And BANKNIFTY?") is False

    def test_a_message_withdrawn_before_the_reader_reached_it_is_never_sent(self):
        ask = engine_run._SteerAsk("And BANKNIFTY?")

        assert ask.withdraw() is False
        assert ask.claim() is False

    def test_a_message_the_reader_claimed_reports_what_the_reader_did(self):
        ask = engine_run._SteerAsk("And BANKNIFTY?")
        assert ask.claim() is True

        ask.answer(True)

        assert ask.withdraw() is True
