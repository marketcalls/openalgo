"""agno's LiteLLM model, sending a PDF only on the turn it was attached to.

Agno replays a chat's earlier runs into every turn (``num_history_runs``), and a
replayed message keeps its ``files`` (agno 3.0.5, ``copy_history_message``). A
provider reads a PDF page by page, so one report attached early would be paid
for again on each of the next turns. Here a replayed message goes without its
files and says it had them, so the model knows to ask for the file again rather
than answer from memory of pages it can no longer see.
"""

from __future__ import annotations

from collections.abc import Sequence
from functools import cache
from typing import Any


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


@cache
def model_class() -> type:
    """The LiteLLM model class every API-model turn is built with."""
    from agno.models.litellm import LiteLLM

    class OpenAlgoLiteLLM(LiteLLM):
        """agno's LiteLLM model, replaying no files from earlier turns."""

        def _format_messages(self, messages: Any, compress_tool_results: bool = False) -> Any:
            return super()._format_messages(without_earlier_files(messages), compress_tool_results)

    return OpenAlgoLiteLLM
