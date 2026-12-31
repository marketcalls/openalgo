"""Where an API model's run takes in the messages sent to it mid-turn.

An agno run takes no input once it has started. The one place agno 3.0.5 hands
over a run's live message list between model rounds is its compression hook:
``Model.response_stream`` calls ``should_compress`` and then ``compress`` at
the top of every round, after the previous round's tool batch has finished and
before the next model request, and then yields ``CompressionCompleted``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from agno.compression.manager import CompressionManager
from agno.models.message import Message

from services.agent.steering import Steering


@dataclass
class SteeringRounds(CompressionManager):
    """Adds the messages sent mid-turn at the top of the next model round.

    Compresses nothing: it never calls a model and never rewrites a tool
    result, so ``compressed_content`` stays unset and every model formats the
    messages as it would without it.
    """

    steering: Steering | None = None

    def should_compress(
        self,
        messages: list[Message],
        tools: list | None = None,
        model: Any = None,
        response_format: Any = None,
    ) -> bool:
        return self.steering is not None and self.steering.pending()

    async def ashould_compress(
        self,
        messages: list[Message],
        tools: list | None = None,
        model: Any = None,
        response_format: Any = None,
    ) -> bool:
        return self.should_compress(messages, tools, model, response_format)

    def compress(self, messages: list[Message], run_metrics: Any = None) -> None:
        if self.steering is None:
            return
        texts = self.steering.take()
        if texts:
            messages.append(Message(role="user", content="\n\n".join(texts)))

    async def acompress(self, messages: list[Message], run_metrics: Any = None) -> None:
        self.compress(messages, run_metrics)


def attach(agent: Any, steering: Steering) -> None:
    """Make ``agent``'s runs take in what is sent to ``steering`` between rounds."""
    agent.compression_manager = SteeringRounds(steering=steering)
    agent.compress_tool_results = True
