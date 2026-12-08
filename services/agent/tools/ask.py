"""Questions the model puts to the trader, answered with buttons.

``ask_trader`` shows one to six questions as a card in the chat, each with its
likely answers as buttons and room for the trader's own words, and the turn
ends with the call. The answer is the trader's next message, one ``Q:`` and
``A:`` pair per question, so it is stored, queued, steered and shown like any
other message, and a reply typed in the composer answers the card as well.

The call does not wait for the answer, as a provider's own ask tool does. A
turn that waited would hold its stream slot and a thread for as long as the
trader took, and a gthread worker ends a turn after
:data:`services.agent.stream.MAX_TURN_SECONDS` whatever it is doing.

The questions are model-authored, so they are read leniently and capped rather
than trusted: an option given as a bare string is a label, a duplicate label is
dropped (the answer could not say which row was picked), and text past a limit
is cut. Only a call with no question in it is refused.
"""

from __future__ import annotations

import copy
import json
import uuid
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from services.agent.frames import Question
from services.agent.prompts import wrap_tool_result
from services.agent.tools.base import OpenAlgoToolkit, invalid_argument
from services.agent.viz_sink import emit_frame, no_sink_message, sink_of

if TYPE_CHECKING:  # pragma: no cover - typing only
    from services.agent.tools import ToolContext

#: Not ``ask_user``: agno 3.0.5 pauses any call by that name for its own
#: ``UserFeedbackTools`` (``agno/models/base.py``), so the tool would never run.
ASK_TOOL = "ask_trader"
MAX_QUESTIONS = 6
MAX_OPTIONS = 12
MAX_QUESTION_CHARS = 2000
MAX_HEADER_CHARS = 40
MAX_LABEL_CHARS = 120
MAX_DESCRIPTION_CHARS = 400
QUESTION_ID_PREFIX = "q_"

ASK_DESCRIPTION = (
    "Ask the trader when the decision is theirs and neither their words nor a tool settle it: "
    "which instrument or expiry, how much, which of several plans. Offer the likely answers as "
    "options; they can always answer in their own words. Ask everything you need in one call. "
    "The questions show as a card and your turn ends with this call: their answer is their next "
    "message, a 'Q:' and 'A:' pair per question. Never ask what a tool can tell you, and never "
    "ask them to approve an order: placing one already asks."
)
ASK_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "questions": {
            "type": "array",
            "minItems": 1,
            "maxItems": MAX_QUESTIONS,
            "items": {
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "The question, as the trader reads it.",
                    },
                    "header": {
                        "type": "string",
                        "description": "A label of a word or two for it, such as Expiry.",
                    },
                    "multiSelect": {
                        "type": "boolean",
                        "description": "True when several options may be picked together.",
                    },
                    "options": {
                        "type": "array",
                        "maxItems": MAX_OPTIONS,
                        "description": "The likely answers, best two to four.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {"type": "string"},
                                "description": {
                                    "type": "string",
                                    "description": "What picking it means, in a line.",
                                },
                            },
                            "required": ["label"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["question"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["questions"],
    "additionalProperties": False,
}
ASKED = (
    "The trader sees your questions as a card with the options as buttons. End your turn now, "
    "without writing anything more: their answer arrives as their next message."
)
NO_QUESTION = "it holds no question to show"
NO_QUESTION_FIX = (
    "Send a list of one to six objects, each with a question and up to twelve options that "
    "each have a label."
)


def _text(value: Any, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit].strip()


def _option(value: Any) -> dict[str, str] | None:
    if isinstance(value, str):
        label = _text(value, MAX_LABEL_CHARS)
        return {"label": label} if label else None
    if not isinstance(value, Mapping):
        return None
    label = _text(value.get("label"), MAX_LABEL_CHARS)
    if not label:
        return None
    description = _text(value.get("description"), MAX_DESCRIPTION_CHARS)
    return {"label": label, "description": description} if description else {"label": label}


def _question(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    question = value.get("question")
    text = question.strip()[:MAX_QUESTION_CHARS].strip() if isinstance(question, str) else ""
    if not text:
        return None
    options: list[dict[str, str]] = []
    seen: set[str] = set()
    raw_options = value.get("options")
    for raw in raw_options if isinstance(raw_options, list) else ():
        option = _option(raw)
        if option is None or option["label"] in seen:
            continue
        seen.add(option["label"])
        options.append(option)
        if len(options) == MAX_OPTIONS:
            break
    parsed: dict[str, Any] = {"question": text}
    header = _text(value.get("header"), MAX_HEADER_CHARS)
    if header:
        parsed["header"] = header
    if value.get("multiSelect") is True or value.get("multi_select") is True:
        parsed["multiSelect"] = True
    parsed["options"] = options
    return parsed


def parse_questions(raw: Any) -> list[dict[str, Any]]:
    """The questions a call asks, capped, in the card's shape; empty when it asks none.

    Args:
        raw: The ``questions`` argument as the model sent it: a list, or that
            list as a JSON string.

    Returns:
        Up to :data:`MAX_QUESTIONS` questions, each with ``question``,
        ``options`` (``label`` and an optional ``description``) and, when
        given, ``header`` and ``multiSelect``.
    """
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            return []
    if isinstance(raw, Mapping):
        raw = raw.get("questions")
    questions: list[dict[str, Any]] = []
    for value in raw if isinstance(raw, list) else ():
        question = _question(value)
        if question is not None:
            questions.append(question)
        if len(questions) == MAX_QUESTIONS:
            break
    return questions


class AskToolkit(OpenAlgoToolkit):
    """Ask the trader questions with buttons, ending the turn."""

    def __init__(self, context: ToolContext) -> None:
        """Register ``ask_trader`` with its schema set whole.

        agno 3.0.5 derives ``list[dict[str, Any]]`` as a list of objects whose
        every value must be an empty object, so the schema is given rather
        than derived.

        Args:
            context: The run's tool context, whose ``extras`` carry the sink.
        """
        self._sink = sink_of(context)
        super().__init__(
            context,
            name="ask",
            tools=[self.ask_trader],
            stop_after_tool_call_tools=[ASK_TOOL],
        )
        function = self.functions[ASK_TOOL]
        function.description = ASK_DESCRIPTION
        function.parameters = copy.deepcopy(dict(ASK_SCHEMA))

    def ask_trader(self, questions: list[Any]) -> str:
        """Show the trader questions as a card and end the turn.

        Args:
            questions: One to six questions, each with ``question``, optional
                ``header`` and ``multiSelect``, and ``options`` with a
                ``label`` and an optional ``description``.

        Returns:
            The line telling the model its turn ends here.
        """
        parsed = parse_questions(questions)
        if not parsed:
            invalid_argument("questions", NO_QUESTION, NO_QUESTION_FIX)
        frame = Question(id=f"{QUESTION_ID_PREFIX}{uuid.uuid4().hex[:16]}", questions=tuple(parsed))
        if not emit_frame(self._sink, tool=ASK_TOOL, frame=frame):
            return wrap_tool_result(ASK_TOOL, no_sink_message("the questions"))
        return wrap_tool_result(ASK_TOOL, ASKED)
