"""The SDK guide, read when the model is about to write code for the operator.

Security invariant: the guide is a constant of ``services.agent.prompts``,
written in this repository like the system prompt itself and never built from
anything a person, a page or a tool sent. So it is returned as it is, not
wrapped as data, and the model follows it as it follows the prompt.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from services.agent.prompts import SDK_GUIDE, SDK_GUIDE_TOOL
from services.agent.tools.base import OpenAlgoToolkit

if TYPE_CHECKING:  # pragma: no cover - typing only
    from services.agent.tools import ToolContext


class SdkGuideToolkit(OpenAlgoToolkit):
    """One read-only tool: how to write Python against OpenAlgo."""

    def __init__(self, context: ToolContext) -> None:
        super().__init__(context, name="sdk_guide", tools=[self.read_sdk_guide])
        assert self.read_sdk_guide.__name__ == SDK_GUIDE_TOOL

    def read_sdk_guide(self) -> str:
        """Read the guide to writing Python against OpenAlgo with the openalgo SDK.

        Call it before writing the first script, strategy or snippet for the
        operator to run, and again whenever its text is no longer in the
        conversation, and write the code the way it shows. Not for answering a
        question: use the other tools for that.

        Returns:
            The guide: the client setup, the SDK methods by area, what they
            return, and the rules every generated script follows.
        """
        return SDK_GUIDE
