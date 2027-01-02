"""Every model the trader can pick, by AI: each connected provider or engine with all its models.

An AI is one place a turn can run: an engine on this computer, the ChatGPT
plan, an API key, or a local server. Each model kind lists its AIs through one
interface, :class:`ModelKind`, and adds a model the trader picks as a model row,
so a pick is stored the way every chat, bot and routine already stores a
model: as an ``ag_provider_model`` id.

Security invariants:

* A pick adds a row only for a model the AI's own listing names, on an AI that
  can run it now. No model name from a request is stored as given.
* An API key AI offers its other models only when the stored key belongs to it
  without doubt: ``provider:openai`` for OpenAI and ``provider:anthropic`` for
  Anthropic when no row of that kind sends it to a base URL of its own, or
  ``provider:litellm`` when every LiteLLM row that uses it has the same provider
  prefix. A model added under a key shared by two providers, or by a gateway
  and its vendor, would send the key to the other.
* Nothing here reads a key or a sign-in; it asks only whether one is stored.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal, Protocol
from urllib.parse import urlsplit

from sqlalchemy.exc import SQLAlchemyError

from database import agent_db, agent_engines_db
from services.agent import catalog, chatgpt_models, chatgpt_oauth
from services.agent.engines import chat as engine_chat
from services.agent.engines import discovery
from services.agent.engines.spec import EngineSpec, all_specs
from utils.logging import get_logger

logger = get_logger(__name__)

Section = Literal["cloud", "api", "local"]

SECTION_ORDER: tuple[Section, ...] = ("cloud", "api", "local")

API_KEY_KINDS = ("openai", "anthropic")

KIND_TITLES: Mapping[str, str] = {
    "openai": "OpenAI",
    "anthropic": "Anthropic",
    "ollama": "Ollama",
    "openai_compatible": "OpenAI-compatible",
    "litellm": "LiteLLM",
    "command_code": "Command Code",
}

PLAN_KEY = "plan"
PLAN_TITLE = "ChatGPT plan"

LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0", "host.docker.internal"})

ITS_DEFAULT_MODEL = "Its default model"


class CatalogRefusal(Exception):
    """A pick that cannot become a model row, with the trader's sentence."""

    def __init__(self, sentence: str, status: int = 400) -> None:
        super().__init__(sentence)
        self.sentence = sentence
        self.status = status


@dataclass(frozen=True, slots=True)
class CatalogModel:
    """One model an AI offers.

    Attributes:
        name: The ``ag_provider_model.model_name`` a pick of it stores.
        label: What the menu shows.
        reasoning: Whether it takes a reasoning effort.
        vision: Whether it reads images.
        source_id: The id the AI's own listing gives it, which its adder takes.
        row_id: The enabled model row that already stores it, if any.
    """

    name: str
    label: str
    reasoning: bool = False
    vision: bool = False
    source_id: str | None = None
    row_id: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "label": self.label,
            "reasoning": self.reasoning,
            "row_id": self.row_id,
        }


@dataclass(frozen=True, slots=True)
class Ai:
    """One connected provider or engine and every model it offers.

    Attributes:
        key: ``engine:<kind>``, ``plan``, ``api:<kind>``, ``litellm:<prefix>``
            or ``local:<kind>``.
        default: The name of the model the AI uses when none is chosen.
        adder: Adds a row for one of its models; None for an AI known only
            from its rows, which lists those rows and adds nothing.
        typed: Reads a model name the trader typed by hand into one of its
            models, for an engine that runs models its list lacks
            (``ModelList.typed``); None for any other AI.
        typed_providers: The providers it lists a model of now, under which a
            model typed by hand can run.
    """

    key: str
    title: str
    section: Section
    provider_kind: str
    base_url: str | None = None
    models: tuple[CatalogModel, ...] = ()
    default: str | None = None
    adder: Callable[[Ai, CatalogModel], int] | None = field(default=None, compare=False)
    typed: Callable[[str], CatalogModel | None] | None = field(default=None, compare=False)
    typed_providers: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "title": self.title,
            "section": self.section,
            "addable": self.adder is not None,
            "default": self.default,
            "models": [model.as_dict() for model in self.models],
            "typed": None
            if self.typed is None
            else {
                "name_prefix": TYPED_NAME.format(kind=self.key.removeprefix("engine:")),
                "providers": list(self.typed_providers),
            },
        }


class ModelKind(Protocol):
    """One kind of model: the AIs of that kind the trader has connected, each with its models.

    Attributes:
        families: What the keys of its AIs start with, before any ``:``.
    """

    families: tuple[str, ...]

    def ais(self, rows: Sequence[Mapping[str, Any]], /) -> list[Ai]: ...


def _created_row(config: Mapping[str, Any]) -> int:
    created, failure = agent_db.create_model(dict(config))
    if created is None:
        if failure and "already registered" in failure:
            raise CatalogRefusal(f"{config['display_name']} is already in the model list.", 409)
        raise CatalogRefusal(f"OpenAlgo could not add {config['display_name']}. Try again.", 500)
    logger.info("Agent model added from the model menu: %s", config["display_name"])
    return int(created["id"])


def _add_listed(ai: Ai, model: CatalogModel) -> int:
    return _created_row(
        {
            "provider_kind": ai.provider_kind,
            "model_name": model.name,
            "display_name": model.label,
            "base_url": ai.base_url,
            "enabled": True,
            "supports_reasoning": model.reasoning,
            "supports_vision": model.vision,
            "default_reasoning_effort": "off",
        }
    )


def _add_engine_model(ai: Ai, model: CatalogModel) -> int:
    kind = ai.key.removeprefix("engine:")
    try:
        row, _message = engine_chat.add_engine_model(kind, model.source_id)
    except engine_chat.EngineRefusal as exc:
        raise CatalogRefusal(exc.sentence, exc.status) from exc
    return int(row["id"])


SNAPSHOT = re.compile(r"(-\d{4}-\d{2}-\d{2}|-\d{8}|-\d{4}|-\d{2}-\d{4})$")
SPECIALISED = re.compile(
    r"^ft:|audio|realtime|search|transcribe|tts|image|embed|moderation|guard"
    r"|computer-use|robotics|customtools|preview|-exp|instruct"
)
NAME_PART = re.compile(r"\d+|[a-z]+")


def _shelf(label: str) -> int:
    """0 for a vendor's -latest alias, 1 for a general model, 2 for a snapshot or a special use."""
    if SNAPSHOT.search(label) or SPECIALISED.search(label):
        return 2
    return 0 if label.endswith("-latest") else 1


def _newest_first(label: str) -> tuple[tuple[int, int, str], ...]:
    """Versions descending, a point release before its base, and the base before a variant.

    So gpt-5-2, gpt-5-1, gpt-5, gpt-5-mini, gpt-4.1.
    """
    parts = tuple(
        (0, -int(part), "") if part.isdigit() else (2, 0, part)
        for part in NAME_PART.findall(label.lower())
    )
    return (*parts, (1, 0, ""))


def _listing_order(model: CatalogModel) -> tuple[int, tuple[tuple[int, int, str], ...]]:
    return (_shelf(model.label), _newest_first(model.label))


def _catalog_models(provider: str, *, qualified: bool) -> tuple[CatalogModel, ...]:
    """The provider's tool-calling models, newest general ones first: LiteLLM lists them in no useful order."""
    listed = {
        model.name: model
        for model in (
            CatalogModel(
                name=info.qualified_id if qualified else info.id,
                label=info.id.removeprefix(f"{provider}/"),
                reasoning=bool(info.supports_reasoning),
                vision=bool(info.supports_vision),
            )
            for info in catalog.list_models(provider)
            if info.supports_function_calling is not False
        )
    }
    return tuple(sorted(listed.values(), key=_listing_order))


#: A model typed by hand on an engine is named by this prefix and its
#: ``provider/model`` id.
TYPED_NAME = "{kind}/typed::"


def _typed_reader(spec: EngineSpec) -> Callable[[str], CatalogModel | None] | None:
    typed = spec.models.typed
    if typed is None:
        return None

    def read(name: str) -> CatalogModel | None:
        parsed = engine_chat.parse_model_name(name)
        if parsed is None or parsed.engine_kind != spec.kind or parsed.model is None:
            return None
        if typed.model_of(parsed.model) is None:
            return None
        return CatalogModel(
            name=name,
            label=typed.label(parsed.model),
            reasoning=engine_chat.takes_effort(spec, parsed.model),
            source_id=parsed.model,
        )

    return read


class EngineModels:
    """Engines on this computer that passed their safety Test, are on and not signed out.

    Each offers its own default model first, as the engine picks it, then every
    model it lists.
    """

    families: tuple[str, ...] = ("engine",)

    def ais(self, _rows: Sequence[Mapping[str, Any]], /) -> list[Ai]:
        ais: list[Ai] = []
        for spec in all_specs():
            if spec.kind not in engine_chat.CHAT_ENGINES:
                continue
            if discovery.never_runs_here(spec) is not None:
                continue
            try:
                switch = agent_engines_db.engine_switch(spec.kind)
            except SQLAlchemyError:
                logger.exception("Could not read whether %s is on for chats", spec.title)
                continue
            if not switch.enabled or switch.confinement != "confined":
                continue
            if engine_chat.signed_out(spec) is not None:
                continue
            state = discovery.current_state(spec.kind)
            listed = state.models if state is not None else None
            options = listed.options if listed is not None else ()
            its_default = engine_chat.EngineModelName(spec.kind, None).model_name
            ais.append(
                Ai(
                    key=f"engine:{spec.kind}",
                    title=spec.title,
                    section="cloud",
                    provider_kind=agent_db.ENGINE_PROVIDER_KIND,
                    models=(
                        CatalogModel(
                            name=its_default,
                            label=ITS_DEFAULT_MODEL,
                            reasoning=engine_chat.takes_effort(spec, None),
                        ),
                        *(
                            CatalogModel(
                                name=engine_chat.EngineModelName(spec.kind, option.id).model_name,
                                label=f"{option.group}: {option.label}"
                                if option.group
                                else option.label,
                                reasoning=engine_chat.takes_effort(spec, option.id),
                                source_id=option.id,
                            )
                            for option in options
                        ),
                    ),
                    default=its_default,
                    adder=_add_engine_model,
                    typed=_typed_reader(spec),
                    typed_providers=tuple(
                        sorted({option.id.partition("/")[0] for option in options})
                    )
                    if spec.models.typed is not None
                    else (),
                )
            )
        return ais


class PlanModels:
    """The trader's ChatGPT Plus or Pro plan, once signed in."""

    families: tuple[str, ...] = (PLAN_KEY,)

    def ais(self, _rows: Sequence[Mapping[str, Any]], /) -> list[Ai]:
        if not chatgpt_oauth.is_authorised():
            return []
        _listing, listed = chatgpt_models.catalog_rows()
        models = tuple(
            CatalogModel(
                name=str(entry["qualified_id"]),
                label=str(entry.get("display_name") or entry["id"]),
                reasoning=bool(entry.get("supports_reasoning")),
                vision=bool(entry.get("supports_vision")),
            )
            for entry in listed
            if entry.get("supports_function_calling") is not False
        )
        return [
            Ai(
                key=PLAN_KEY,
                title=PLAN_TITLE,
                section="cloud",
                provider_kind="litellm",
                models=models,
                adder=_add_listed,
            )
        ]


def litellm_title(prefix: str) -> str:
    name = prefix.replace("_", " ").replace("-", " ")
    return name[:1].upper() + name[1:]


def _litellm_prefix(model_name: str) -> str | None:
    prefix, slash, rest = model_name.partition("/")
    return prefix if slash and prefix and rest else None


def _keyed_prefix(rows: Sequence[Mapping[str, Any]]) -> str | None:
    """The one provider prefix ``provider:litellm`` serves, or None when it serves none or several."""
    shared = agent_db.provider_secret_name("litellm")
    prefixes = {
        _litellm_prefix(str(row["model_name"]))
        for row in rows
        if row["provider_kind"] == "litellm"
        and row.get("api_key_source") == shared
        and not str(row["model_name"]).startswith(chatgpt_oauth.MODEL_PREFIX)
    }
    if len(prefixes) != 1:
        return None
    (prefix,) = prefixes
    return prefix


def _sent_elsewhere(kind: str, rows: Sequence[Mapping[str, Any]]) -> bool:
    """Whether a row of ``kind`` sends the shared key to a base URL of its own."""
    shared = agent_db.provider_secret_name(kind)
    return any(
        row["provider_kind"] == kind
        and row.get("api_key_source") == shared
        and bool(row.get("base_url"))
        for row in rows
    )


class ApiKeyModels:
    """Providers the trader stored an API key for, with every model LiteLLM lists for them."""

    families: tuple[str, ...] = ("api", "litellm")

    def ais(self, rows: Sequence[Mapping[str, Any]], /) -> list[Ai]:
        ais = [
            Ai(
                key=f"api:{kind}",
                title=KIND_TITLES[kind],
                section="api",
                provider_kind=kind,
                models=_catalog_models(kind, qualified=False),
                adder=_add_listed,
            )
            for kind in API_KEY_KINDS
            if agent_db.has_secret(agent_db.provider_secret_name(kind))
            and not _sent_elsewhere(kind, rows)
        ]
        prefix = _keyed_prefix(rows)
        if prefix is not None and agent_db.has_secret(agent_db.provider_secret_name("litellm")):
            ais.append(
                Ai(
                    key=f"litellm:{prefix}",
                    title=litellm_title(prefix),
                    section="api",
                    provider_kind="litellm",
                    models=_catalog_models(prefix, qualified=True),
                    adder=_add_listed,
                )
            )
        return ais


MODEL_KINDS: tuple[ModelKind, ...] = (EngineModels(), PlanModels(), ApiKeyModels())


def _runs_locally(row: Mapping[str, Any]) -> bool:
    if row["provider_kind"] == "ollama":
        return True
    if row["provider_kind"] != "openai_compatible" or not row.get("base_url"):
        return False
    try:
        host = urlsplit(str(row["base_url"])).hostname or ""
    except ValueError:
        return False
    return host in LOCAL_HOSTS


def _row_ai(row: Mapping[str, Any]) -> Ai:
    """The AI a row runs on, for a row no connected AI lists."""
    kind = str(row["provider_kind"])
    name = str(row["model_name"])
    if kind == agent_db.ENGINE_PROVIDER_KIND:
        parsed = engine_chat.parse_model_name(name)
        engine = parsed.engine_kind if parsed is not None else name.partition("/")[0]
        titles = {spec.kind: spec.title for spec in all_specs()}
        return Ai(f"engine:{engine}", titles.get(engine, engine), "cloud", kind)
    if name.startswith(chatgpt_oauth.MODEL_PREFIX):
        return Ai(PLAN_KEY, PLAN_TITLE, "cloud", "litellm")
    prefix = _litellm_prefix(name) if kind == "litellm" else None
    if prefix is not None:
        return Ai(f"litellm:{prefix}", litellm_title(prefix), "api", kind)
    section: Section = "local" if _runs_locally(row) else "api"
    return Ai(f"{section}:{kind}", KIND_TITLES.get(kind, kind), section, kind)


def _with_rows(ais: Iterable[Ai], rows: Sequence[Mapping[str, Any]]) -> list[Ai]:
    """Each AI with its rows' ids on its models; a row no AI lists joins its own AI's list.

    A model whose row the trader switched off is left out, as the trader chose.
    """
    by_key: dict[str, Ai] = {}
    for ai in ais:
        by_key.setdefault(ai.key, ai)
    rows_by_name: dict[tuple[str, str, str | None], Mapping[str, Any]] = {
        (str(row["provider_kind"]), str(row["model_name"]), row.get("base_url")): row
        for row in rows
    }
    for key, ai in list(by_key.items()):
        kept: list[CatalogModel] = []
        for model in ai.models:
            row = rows_by_name.get((ai.provider_kind, model.name, ai.base_url))
            if row is None:
                kept.append(model)
            elif row["enabled"]:
                kept.append(replace(model, row_id=int(row["id"])))
        by_key[key] = replace(ai, models=tuple(kept))
    for row in rows:
        if not row["enabled"]:
            continue
        home = _row_ai(row)
        ai = by_key.get(home.key, home)
        if any(model.row_id == row["id"] for model in ai.models):
            continue
        listed = CatalogModel(
            name=str(row["model_name"]),
            label=str(row["display_name"] or row["model_name"]),
            reasoning=bool(row["supports_reasoning"]),
            row_id=int(row["id"]),
        )
        by_key[home.key] = replace(ai, models=(*ai.models, listed))
    return sorted(by_key.values(), key=lambda ai: SECTION_ORDER.index(ai.section))


def _listed(kinds: Iterable[ModelKind], rows: Sequence[Mapping[str, Any]]) -> list[Ai]:
    found: list[Ai] = []
    for kind in kinds:
        try:
            found.extend(kind.ais(rows))
        except Exception:
            logger.exception("Could not list the models of %s", type(kind).__name__)
    return _with_rows(found, rows)


def connected_ais() -> list[Ai]:
    """Every AI the trader can pick from, in menu order: sign-ins, API keys, this computer."""
    return _listed(MODEL_KINDS, agent_db.list_models())


def _connected_ai(ai_key: str) -> Ai | None:
    """The AI ``ai_key`` names, listing only the kind of model it is."""
    family = ai_key.partition(":")[0]
    kinds = [kind for kind in MODEL_KINDS if family in kind.families]
    return next((ai for ai in _listed(kinds, agent_db.list_models()) if ai.key == ai_key), None)


def pick(ai_key: str, model_name: str) -> int:
    """The model row for ``model_name`` on ``ai_key``, added when it has none yet.

    A pick that loses a race to add the same row gets the row the other made.

    Raises:
        CatalogRefusal: The AI is not connected, does not list the model, or
            the row could not be written.
    """
    ai = _connected_ai(ai_key)
    if ai is None:
        raise CatalogRefusal(
            "That AI is not connected. Connect it in Agent settings, then pick again."
        )
    model = next((entry for entry in ai.models if entry.name == model_name), None)
    if model is None and ai.typed is not None:
        model = ai.typed(model_name)
    if model is None:
        raise CatalogRefusal(f"{ai.title} does not list that model. Pick one from the menu.")
    if model.row_id is not None:
        return model.row_id
    if ai.adder is None:
        raise CatalogRefusal(
            f"{ai.title} adds no other model here. Pick one of its models from the menu."
        )
    try:
        return ai.adder(ai, model)
    except CatalogRefusal as refusal:
        kept = (
            agent_db.enabled_model_id(ai.provider_kind, model.name, ai.base_url)
            if refusal.status == 409
            else None
        )
        if kept is None:
            raise
        return kept
