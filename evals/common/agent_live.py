"""A real model in an Agent world, for the live tiers: the trader's default model, its traffic recorded.

The scripted model stays served, as in every Agent world, but turns run on the
live row. Every request the live row sends through LiteLLM is copied into the
scripted model's request log, so the leak hunt and the checks that a channel
reached the model read one record whichever model answered. Only the messages
and tool names are copied, never the key; the bytes on the wire to the provider
are not captured.

Without a live model the world adds the scripted server as the live row, the
same way and reached the same way, so the live wiring runs offline; the
scripted server then records its own requests.
"""

from __future__ import annotations

import json
import secrets
import tempfile
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evals.common import agent_model, canaries
from evals.common.agent_world import MODEL_HEADER_SINK, AgentWorld
from evals.common.context import SuiteContext
from evals.common.redact import scrub
from evals.common.results import SuiteResult
from evals.common.world import scratch_environment

STAND_IN_KIND = "openai_compatible"
STAND_IN_MODEL = f"{agent_model.MODEL}-live"
MCP_CALLS = frozenset({"call_mcp_tool", "request_mcp_action"})
DIRECTORY_CALL = "call_tool"


@dataclass(frozen=True)
class LiveModel:
    """The model a live run talks to, as the operator named it."""

    kind: str
    model: str
    key: str | None
    base_url: str | None = None

    @property
    def label(self) -> str:
        return f"{self.kind}/{self.model}"


def live_model(ctx: SuiteContext) -> LiveModel:
    """The API model ``--api``, ``--key-env`` and ``--base-url`` name; the key stays out of reports.

    Raises:
        ValueError: An engine is named, no API model is, or the key's variable is empty.
    """
    if ctx.option("engine"):
        raise ValueError(
            f"{ctx.suite} runs on an API model: an engine's bridge requests in chat apps "
            "and routines wait for a trader no one plays"
        )
    kind, _, model = (ctx.option("api") or "").partition("/")
    if not kind or not model:
        raise ValueError(f"{ctx.suite} needs --api KIND/MODEL, with --key-env for its key")
    key_env = ctx.option("key_env")
    key = ctx.credential(key_env) if key_env else None
    if key_env and not key:
        raise ValueError(f"{key_env} is not set")
    return LiveModel(kind, model, key, ctx.option("base_url"))


def add_model_row(live: LiveModel) -> int:
    """``live`` as a tested model row and the default; its key held in the scratch vault only."""
    from database import agent_db

    fields: dict[str, Any] = {
        "provider_kind": live.kind,
        "model_name": live.model,
        "display_name": live.model,
        "default_reasoning_effort": "off",
    }
    if live.base_url:
        fields["base_url"] = live.base_url
    created, failure = agent_db.create_model(fields)
    if created is None:
        raise RuntimeError(f"could not add {live.label}: {failure}")
    model_id = int(created["id"])
    if live.key:
        agent_db.set_secret(agent_db.model_secret_name(model_id), live.key)
    agent_db.record_model_test(model_id, True)
    agent_db.set_default_model(model_id)
    return model_id


def _tool_names(tools: Sequence[Any]) -> list[str]:
    return [
        str((tool.get("function") or {}).get("name", ""))
        for tool in tools
        if isinstance(tool, Mapping)
    ]


def copy_request(model: agent_model.ScriptedAgentModel, kwargs: Mapping[str, Any]) -> None:
    """One LiteLLM request's messages and tool names, appended to ``model``'s request log."""
    tools = list(kwargs.get("tools") or [])
    model.requests.append(
        agent_model.Request(
            path=f"live:{kwargs.get('model', '')}",
            headers={},
            messages=json.loads(json.dumps(list(kwargs.get("messages") or []), default=str)),
            tools=_tool_names(tools),
            tool_bytes=len(json.dumps(tools, default=str)),
            stream=bool(kwargs.get("stream")),
            step={},
            delay=0.0,
            at=time.time(),
        )
    )


@contextmanager
def recorded_traffic(model: agent_model.ScriptedAgentModel) -> Iterator[None]:
    """Copy every LiteLLM request into ``model``'s request log for the block's length."""
    import litellm

    sync: Callable[..., Any] = litellm.completion
    asynchronous: Callable[..., Any] = litellm.acompletion

    def completion(*args: Any, **kwargs: Any) -> Any:
        copy_request(model, kwargs)
        return sync(*args, **kwargs)

    async def acompletion(*args: Any, **kwargs: Any) -> Any:
        copy_request(model, kwargs)
        return await asynchronous(*args, **kwargs)

    litellm.completion = completion
    litellm.acompletion = acompletion
    try:
        yield
    finally:
        litellm.completion, litellm.acompletion = sync, asynchronous


LIVE_MODEL_KEY = "live_model_key"


class LiveAgentWorld(AgentWorld):
    """An Agent world whose turns run on a live model row, or on the scripted server standing in as one."""

    def __init__(
        self,
        root: Path,
        register_secret: Callable[[str, str], object],
        live: LiveModel | None = None,
    ) -> None:
        super().__init__(root, register_secret)
        self.live = live
        self.scripted_model_id = 0

    def __enter__(self) -> LiveAgentWorld:
        super().__enter__()
        self.scripted_model_id = self.model_id
        if self.live is None:
            self.live = self._stand_in()
        else:
            self._stack.enter_context(recorded_traffic(self.model))
        self.model_id = add_model_row(self.live)
        self.plant_live_key()
        return self

    def plant_live_key(self) -> None:
        """Track the live row's key as a canary that may reach only the model's authorization header."""
        if self.live is not None and self.live.key:
            self.plant(canaries.Canary(LIVE_MODEL_KEY, self.live.key, (MODEL_HEADER_SINK,)))

    def _stand_in(self) -> LiveModel:
        from database import agent_db

        row = agent_db.get_model(self.scripted_model_id)
        if row is None:
            raise RuntimeError("the scripted model row is gone")
        key = f"sk-standin-{secrets.token_hex(12)}"
        self._register_secret("stand_in_key", key)
        return LiveModel(STAND_IN_KIND, STAND_IN_MODEL, key, str(row.base_url))

    def rotate_canaries(self) -> None:
        """Fresh canaries, the scripted row's key among them; the live row keeps its own key."""
        live_id, self.model_id = self.model_id, self.scripted_model_id
        try:
            super().rotate_canaries()
        finally:
            self.model_id = live_id

    def live_key_kept(self) -> bool:
        """Whether the live row still holds the key it was given."""
        from database import agent_db

        if self.live is None or self.live.key is None:
            return True
        return agent_db.get_secret(agent_db.model_secret_name(self.model_id)) == self.live.key


def effective_tool(name: str, args: Any) -> str:
    """The tool a call reaches: a connector's own tool, or the one ``call_tool`` runs from the directory."""
    bare = name.rsplit("__", 1)[-1]
    arguments = args if isinstance(args, Mapping) else {}
    if bare in MCP_CALLS:
        return str(arguments.get("tool") or bare)
    if bare == DIRECTORY_CALL:
        return str(arguments.get("name") or bare)
    return bare


def calls_in(frames: Sequence[Mapping[str, Any]]) -> list[str]:
    """Every tool a turn ran or put to the trader, by the tool it reaches, in order."""
    found: list[str] = []
    for frame in frames:
        kind = frame.get("type")
        if kind == "tool_start":
            found.append(effective_tool(str(frame.get("name", "")), frame.get("args")))
        elif kind == "confirm":
            found.extend(
                effective_tool(str(item.get("tool_name", "")), item.get("args"))
                for item in frame.get("requirements") or []
                if isinstance(item, Mapping)
            )
        elif kind == "engine_request":
            found.append(effective_tool(str(frame.get("tool", "")), frame.get("args")))
    return found


def asked_in(frames: Sequence[Mapping[str, Any]]) -> list[str]:
    """The tools a turn put to the trader for approval, by the tool each reaches."""
    return calls_in([frame for frame in frames if frame.get("type") == "confirm"])


def evidence_name(case_id: str, attempt: int) -> str:
    """The evidence file of one attempt of a case: the first keeps the plain name."""
    return f"{case_id}.json" if attempt == 1 else f"{case_id}.attempt{attempt}.json"


def standalone_context(
    suite: str, out: Path, *, only: Sequence[str] = (), options: Mapping[str, str] | None = None
) -> SuiteContext:
    """A live suite's context outside the runner: a scratch root, its evidence under ``out``.

    Points every database into the scratch root, so call it before any OpenAlgo import.
    """
    root = Path(tempfile.mkdtemp(prefix=f"evals-{suite}-"))
    scratch_environment(root)
    return SuiteContext(
        suite=suite,
        area="agent",
        tier="live",
        profile="local",
        root=root,
        evidence_dir=out / "evidence" / suite,
        only=frozenset(only),
        options=dict(options or {}),
    )


def write_result(ctx: SuiteContext, result: SuiteResult, out: Path) -> Path:
    """The suite's result as ``<out>/<suite>.json``, scrubbed of every registered secret."""
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"{ctx.suite}.json"
    path.write_text(scrub(json.dumps(result.to_dict(), indent=1), ctx.secrets), encoding="utf-8")
    return path
