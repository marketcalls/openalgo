"""agno's LiteLLM model, sending a PDF only on the turn it was attached to.

Agno replays a chat's earlier runs into every turn (``num_history_runs``), and a
replayed message keeps its ``files`` (agno 3.0.5, ``copy_history_message``). A
provider reads a PDF page by page, so one report attached early would be paid
for again on each of the next turns. Here a replayed message goes without its
files and says it had them, so the model knows to ask for the file again rather
than answer from memory of pages it can no longer see. A replayed tool call
whose arguments run past :data:`MAX_REPLAYED_ARGUMENT_CHARS` (a whole diagram,
say) goes with a short note in their place, for the same reason.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from functools import cache
from typing import Any

#: Longest arguments an earlier turn's tool call is replayed with.
MAX_REPLAYED_ARGUMENT_CHARS = 4000


def earlier_file_note(names: Sequence[str]) -> str:
    """What a replayed message says in place of the files it carried."""
    listed = ", ".join(names)
    return (
        f"[{listed} was attached to this earlier message and is not attached now. "
        "If the question needs it, ask for it to be attached again.]"
    )


def without_earlier_files(messages: Sequence[Any]) -> list[Any]:
    """``messages`` with every replayed message's files taken off and named in its text.

    A message is replaced by a copy, so the session's own stays as it was.
    """
    kept: list[Any] = []
    for message in messages:
        files = getattr(message, "files", None)
        if not (files and getattr(message, "from_history", False)):
            kept.append(message)
            continue
        names = [str(file.filename or file.name or "a file") for file in files]
        content = message.content
        note = earlier_file_note(names)
        if isinstance(content, str):
            content = f"{content}\n\n{note}" if content else note
        elif isinstance(content, list):
            content = [*content, {"type": "text", "text": note}]
        else:
            content = note
        kept.append(message.model_copy(update={"files": None, "content": content}))
    return kept


def earlier_arguments_note(size: int) -> str:
    """The arguments a replayed tool call carries in place of ones too long to repeat."""
    return json.dumps(
        {
            "note": f"This earlier call sent {size:,} characters of arguments, "
            "not repeated here. Its result says what it did."
        }
    )


def without_long_earlier_arguments(messages: Sequence[Any]) -> list[Any]:
    """``messages`` with each replayed tool call's long arguments replaced by a note.

    A message is replaced by a copy, so the session's own stays as it was.
    """
    kept: list[Any] = []
    for message in messages:
        calls = getattr(message, "tool_calls", None)
        if not (calls and getattr(message, "from_history", False)):
            kept.append(message)
            continue
        shortened = [_shortened_call(call) for call in calls]
        if shortened == calls:
            kept.append(message)
        else:
            kept.append(message.model_copy(update={"tool_calls": shortened}))
    return kept


def _shortened_call(call: Any) -> Any:
    function = call.get("function") if isinstance(call, dict) else None
    arguments = function.get("arguments") if isinstance(function, dict) else None
    if not isinstance(arguments, str) or len(arguments) <= MAX_REPLAYED_ARGUMENT_CHARS:
        return call
    return {**call, "function": {**function, "arguments": earlier_arguments_note(len(arguments))}}


@cache
def model_class() -> type:
    """The LiteLLM model class every API-model turn is built with."""
    from agno.models.litellm import LiteLLM

    class OpenAlgoLiteLLM(LiteLLM):
        """agno's LiteLLM model, replaying no files and no long arguments from earlier turns."""

        def _format_messages(self, messages: Any, compress_tool_results: bool = False) -> Any:
            replayed = without_long_earlier_arguments(without_earlier_files(messages))
            return super()._format_messages(replayed, compress_tool_results)

    return OpenAlgoLiteLLM
