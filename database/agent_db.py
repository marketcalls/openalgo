# database/agent_db.py
"""
Persistence for the /agent module: the LLM agent with a chat surface and a
docked chart surface.

The tables, all ``ag_`` prefixed. The prefix is not decoration: this codebase
already carries ``strategy_``, ``sm_`` and ``flow_`` prefixes for unrelated
things, and "model" and "message" are words several of them would otherwise
want.

- ``ag_provider_model``  one row per model the operator has enabled
- ``ag_secret``          Fernet ciphertext for a provider or per-model API key
- ``ag_setting``         key/value agent settings, no migration to add one
- ``ag_bot``             one row per bot: its instructions, model and tool scope
- ``ag_builtin_bot``     the built-in bot's settings: the fields of a bot, in one row
- ``ag_bot_change``      one row per changed field of a bot, before and after
- ``ag_skill``           one row per skill a bot learned: how to do one kind of task
- ``ag_skill_change``    one row per write to a bot's skills, before and after, for Undo
- ``ag_conversation``    what the UI lists
- ``ag_conversation_id_floor``  the highest id a conversation was given, so none is reused
- ``ag_message``         what the UI renders
- ``ag_queued_message``  a message sent while its chat answered: steered in, or sent next
- ``ag_check_back``      a time a bot set to come back to a chat, and what to check
- ``ag_watch``           a price or an order a bot watches in a chat
- ``ag_routine``         a task a bot does on a schedule, each run in a chat of its own
- ``ag_routine_run``     one row a scheduled time of a routine, and how it went
- ``ag_inbox``           one line per unattended turn that ended or could not start
- ``ag_channel``         a chat app the trader talks to their bots from, once paired
- ``ag_audit``           append-only record of every mutating tool call
- ``ag_usage``           append-only record of what each answer and summary cost
- ``ag_engine``          per engine CLI: the program path override and its switches
- ``ag_engine_session``  the engine a conversation runs on, and the engine's session id
- ``ag_mcp_server``      per MCP connector: its switch, test state and tool trust
- ``ag_transfer``        one row per agent file imported, and the bots it went into
- ``ag_imported_call``   a journal call brought from another OpenAlgo, never an audit row

Three rules this module exists to hold:

1. **The API key is never a column on the model.** It lives in ``ag_secret``
   keyed ``provider:{kind}``, so adding a fourth GPT model does not mean pasting
   the OpenAI key a fourth time. A per-model override at ``model:{id}`` is
   honoured when present and wins over the provider key, which covers two
   accounts with the same provider.
2. **Exactly one model carries ``is_default``**, and the clearing of the old one
   happens in the same transaction as the setting of the new one. Doing it in
   two commits leaves a window with two defaults, and resolution would then pick
   whichever the query ordering happened to return.
3. **A secret is compared as decrypted plaintext, never as ciphertext.** Fernet
   is non-deterministic, so a ciphertext comparison never matches and rewrites
   the row on every save. That exact mistake produced real "database is locked"
   errors in ``database/telegram_db.py``; its fix is the pattern copied here.

Timestamps are stored naive UTC and converted at the API boundary. SQLite does
not preserve a timezone on a DateTime column whatever you pass it, so storing
aware datetimes would silently hand back naive ones on the next read and make
every comparison a coin flip.

Sessions are not released per call. This module follows
``database/strategy_module_db.py``: Flask requests are covered by the
``teardown_appcontext`` handler in ``app.py``, and the module is registered in
``utils/db_sessions.py`` so anything running outside a request (the agent's real
OS thread, which is where the audit rows are written) releases it by calling
``utils.db_sessions.remove_all_scoped_sessions()`` when the run ends.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    and_,
    cast,
    event,
    false,
    func,
    not_,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.ext.declarative import declarative_base
from sqlalchemy.orm import Mapped, Query, Session, mapped_column, scoped_session, sessionmaker
from sqlalchemy.orm.exc import ObjectDeletedError

from database import agent_vault
from database.agent_vault import SecretUnreadable, VaultUnavailable
from database.auth_db import decrypt_token
from database.engine_factory import create_db_engine
from utils import real_threading
from utils.keyed_locks import KeyedLocks
from utils.logging import get_logger
from utils.thread_safe_cache import MISSING, LockedTTLCache

logger = get_logger(__name__)

# Canonical engine factory enforces the project-wide pooling policy
# (SQLite -> NullPool with check_same_thread=False) for FD hygiene.
engine = create_db_engine()

db_session = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))
Base = declarative_base()
Base.query = db_session.query_property()

# Settings are read on paths that run per request and per tool call (the
# trading-enabled flag and the kill switch are both read before an order is
# built), and they change only when an operator saves the settings page. Small,
# short-lived, and invalidated explicitly on every write, so the TTL only covers
# a path that forgot to invalidate.
_settings_cache: LockedTTLCache = LockedTTLCache(maxsize=64, ttl=300)

# Decrypted secrets are deliberately NOT cached. They are read once per agent
# run, not per token, so a cache would buy nothing and would keep provider
# plaintext alive in module state long after the run that needed it.


# ---------------------------------------------------------------------------
# Enumerated values
#
# Plain tuples rather than SQL CHECK constraints. SQLite cannot alter a CHECK
# constraint in place, so a constraint here would make every future value a
# table rebuild (see CLAUDE.md on migrations). Validation happens in the store
# and at the API boundary, where it can return a useful error.
# ---------------------------------------------------------------------------

PROVIDER_KINDS = ("openai", "anthropic", "ollama", "openai_compatible", "litellm", "engine")

#: A model row that runs on a coding-agent CLI engine rather than through LiteLLM.
#: Only the Engines section creates one; ``model_name`` is ``<kind>/<model id>``.
ENGINE_PROVIDER_KIND = "engine"
#: An engine row's ``model_name`` is ``<engine kind>/<model id or this>``.
DEFAULT_MODEL = "default"

# Kinds that address a private endpoint and therefore cannot work without one.
PROVIDER_KINDS_REQUIRING_BASE_URL = ("ollama", "openai_compatible")

REASONING_EFFORTS = ("off", "low", "medium", "high")

SURFACES = ("chat", "chart", "voice")

#: How a bot's commands are approved: ask the trader, let the engine's own reviewer
#: decide (an API model asks), or run without asking.
COMMAND_LEVELS = ("ask", "auto", "full")
#: A bot's command settings and approval level: on its row, changed only on its
#: Commands and Approvals pages, never through the bot fields, so no tool sets one.
COMMAND_BOT_FIELDS = ("commands_on", "command_level", "command_folder", "approval_level")
#: Who let a command run: the trader on its card, an exact saved command, or the level.
COMMAND_APPROVERS = ("trader", "saved", "level", "denied")
COMMAND_OUTCOMES = ("ran", "failed", "denied", "stopped", "timed_out", "refused")

#: ``ag_conversation.opened_on`` of a chat opened in the agent panel on /trading.
#: Such a chat is stored as the built-in bot's ``chat``: the panel is that bot.
OPENED_ON_TRADING = "trading"
OPENED_ON = (OPENED_ON_TRADING,)

MESSAGE_ROLES = ("user", "assistant", "system", "tool", "compaction")
#: The origin of the message an AI routine's run opens its chat with: the run's task,
#: which the run's own turn answers.
ROUTINE_ORIGIN = "routine"
#: A queued panel message's option holding the chart it was sent beside.
#: Messages beside different charts never run together; a group beside one
#: chart runs with the newest reading of it.
QUEUED_CHART_FIELD = "chart_context"

#: What makes two readings of a chart the same chart.
_CHART_IDENTITY = ("symbol", "exchange", "interval")
#: The origin of the message a Code routine's run opens its chat with: what its code
#: printed, which no model wrote and no turn answers.
CODE_RUN_ORIGIN = "code_run"
MESSAGE_ORIGINS = ("check_back", CODE_RUN_ORIGIN, ROUTINE_ORIGIN, "watch")
#: The notice of a routine's report written into a chat as an answer, which no turn there wrote.
REPORT_NOTICE = "report"


def carries_report(notices: Any) -> bool:
    """Whether a message's ``notices`` mark it as a routine's report."""
    return isinstance(notices, list) and any(
        isinstance(entry, dict) and entry.get("type") == REPORT_NOTICE for entry in notices
    )


AUDIT_PHASES = ("attempt", "result", "decision")

#: ``AgUsage.kind``: an answer, a summary of a chat's earlier turns, noticing what to
#: remember from them, or an engine's safety Test.
USAGE_KINDS = ("turn", "compaction", "memory", "safety_test")
#: ``AgUsage.source``: who or what started the work: the trader on the Agent page or
#: the trading panel, a routine (its schedule, check, webhook or order event, and a
#: bot's check-backs and watches), a chat app, or another bot handing work on.
USAGE_SOURCES = ("you", "routine", "chat_app", "bot")

ENGINE_CONFINEMENTS = ("untested", "confined", "cannot_confine")

MAX_ENGINE_CLI_PATH_CHARS = 4096

#: How many questions may wait in one chat while its answer runs.
MAX_QUEUED_PER_CONVERSATION = 10
#: Why a message waits for the next turn though it was sent to steer: the turn
#: cannot take its pictures, the turn waits on the trader's answer, or the
#: trader stopped the turn to send it.
QUEUE_HELD = ("files", "person", "restart")
#: Messages queued this close together with the same switches run as one turn.
QUEUE_COALESCE_SECONDS = 120

QUEUE_FULL = (
    f"At most {MAX_QUEUED_PER_CONVERSATION} messages can wait in a chat. Send or remove one first."
)

# Setting keys. Named constants rather than string literals at the call sites so
# a typo is an ImportError instead of a silently missing setting.
SETTING_SYSTEM_PROMPT = "system_prompt"
SETTING_DEFAULT_REASONING_EFFORT = "default_reasoning_effort"
SETTING_TRADING_ENABLED = "trading_enabled"
# The first check in services/agent/safety/risk.py. Set by an operator who wants
# every mutating tool refused without disabling the agent itself.
SETTING_KILL_SWITCH = "kill_switch"
#: The built-in bot's name, skills and "Automations on" as kept before it had a row in
#: ``ag_builtin_bot``; read once, by :func:`settle_builtin_bot`, to make that row.
SETTING_BUILTIN_BOT_NAME = "builtin_bot_name"
SETTING_BUILTIN_BOT_SKILLS = "builtin_bot_skills"
SETTING_BUILTIN_BOT_AUTOMATIONS = "builtin_bot_automations"
#: Whether this install was offered the skills it had on before skills went per bot:
#: ``offered`` once the Inbox item is made, ``fresh`` for an install with nothing to offer.
SETTING_SKILLS_OFFER = "skills_offer"
#: "Pause all": no routine of any bot starts a run while it is true; absent is false.
SETTING_AUTOMATIONS_PAUSED = "automations_paused"
SETTING_LAST_PICKED_MODEL = "last_picked_model"
#: This install's name for itself among OpenAlgo installs that share an account's
#: engine folders: written once (:func:`setting_once`) and never changed, since an
#: engine's own data for this install is kept under it.
SETTING_ENGINE_INSTANCE = "engine_instance"
#: ``{kind: unix seconds}``: when each engine last read its own model catalog
#: again past its cache (``services.agent.engines.catalogs``).
SETTING_ENGINE_CATALOGS_READ = "engine_catalogs_read"

SECRET_PROVIDER_PREFIX = "provider:"
SECRET_MODEL_PREFIX = "model:"
SECRET_MCP_PREFIX = "mcp:"
SECRET_ENGINE_PREFIX = "engine:"

MCP_SOURCES = ("builtin", "module", "custom")


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------


class AgProviderModel(Base):
    """One model the operator has enabled.

    Several providers are configured at once, each with its own key: OpenAI with
    an OpenAI key, Anthropic with an Anthropic key, a local Ollama with no key at
    all. All of them sit enabled here simultaneously and the chat surface offers
    a picker over every enabled row.

    The capability flags are operator-set, never inferred. The catalog is
    advisory: a model it has never heard of is still addable, and nothing here
    constrains ``model_name`` to a known string.
    """

    __tablename__ = "ag_provider_model"

    id = Column(Integer, primary_key=True)

    provider_kind = Column(String(32), nullable=False)
    # Passed to LiteLLM. For provider_kind 'litellm' it carries its own provider
    # prefix and is used verbatim; for the others providers.py adds the prefix.
    model_name = Column(String(200), nullable=False)
    display_name = Column(String(200), nullable=False)
    # Required for 'ollama' and 'openai_compatible', meaningless for the rest.
    base_url = Column(String(500), nullable=True)

    enabled = Column(Boolean, nullable=False, default=True)
    # Exactly one row carries this, enforced by set_default_model in the same
    # transaction that sets it. Never assign it directly.
    is_default = Column(Boolean, nullable=False, default=False)

    supports_reasoning = Column(Boolean, nullable=False, default=False)
    default_reasoning_effort = Column(String(16), nullable=False, default="off")
    supports_vision = Column(Boolean, nullable=False, default=False)
    # A tool-driven agent has to know this. A model that mangles tool calls is
    # still usable for prose and still worth listing, but the builder needs the
    # flag to decide what to hand it.
    tools_unreliable = Column(Boolean, nullable=False, default=False)

    last_tested_at = Column(DateTime, nullable=True)
    last_test_ok = Column(Boolean, nullable=True)
    # The provider's own message, verbatim. "invalid API key" and "model not
    # found" need different fixes, and a generic failure message helps nobody.
    last_test_error = Column(Text, nullable=True)

    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at = Column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )

    __table_args__ = (
        # Declared for the schema, but not relied upon: SQLite treats NULLs as
        # distinct in a UNIQUE constraint, so two rows with the same kind and
        # model_name and a NULL base_url both pass it. create_model and
        # update_model do the duplicate check themselves for that reason.
        UniqueConstraint(
            "provider_kind", "model_name", "base_url", name="uq_ag_provider_model_identity"
        ),
        Index("ix_ag_provider_model_enabled", "enabled"),
    )


class AgSecret(Base):
    """A provider or per-model API key, sealed at rest.

    ``ciphertext`` is sealed by ``database.agent_vault`` under the agent's own
    key, which is kept in the system key store or an owner-only file and never
    in the database or ``.env``. A row an older release wrote holds Fernet text
    under the ``.env`` pepper instead; :func:`reseal_secrets` seals it again.

    ``name`` is ``provider:{provider_kind}``, ``model:{id}``,
    ``oauth:chatgpt_plan``, ``mcp:{connector_key}:header:{header_name}``, or a
    connector's OAuth sign-in: ``mcp:{connector_key}:oauth`` and its
    ``:access``, ``:refresh``, ``:client_secret`` and ``:spent`` rows, or an
    engine's API key: ``engine:{kind}:{variable}``, or a chat app's token:
    ``chat_app:{kind}:{token}``.
    The value itself never leaves this module: everything that renders a secret
    renders the fingerprint and a boolean.
    """

    __tablename__ = "ag_secret"

    id = Column(Integer, primary_key=True)
    name = Column(String(200), nullable=False, unique=True, index=True)
    ciphertext = Column(Text, nullable=False)
    # Display-safe. Never the value, and not reversible to it.
    fingerprint = Column(String(80), nullable=False, default="")
    last_used_at = Column(DateTime, nullable=True)


class AgSetting(Base):
    """One agent setting. The key is the primary key.

    Key/value rather than columns so the system-prompt override, the default
    reasoning effort, the trading-enabled flag and anything added later cost no
    migration. Values are Text; booleans are stored as 'true'/'false' by
    set_bool_setting and read back by get_bool_setting.
    """

    __tablename__ = "ag_setting"

    key = Column(String(120), primary_key=True)
    value = Column(Text, nullable=True)


class _BotProfile:
    """The fields every bot has, the built-in bot included."""

    name = Column(String(80), nullable=False)
    description = Column(String(300), nullable=True)
    instructions = Column(Text, nullable=True)
    color = Column(String(20), nullable=True)
    #: The ink of the mascot's face, ``white`` or ``black``; null cuts the face out of the body.
    face_color = Column(String(8), nullable=True)
    #: The mascot's body, one of ``services.agent.bots.BODY_SHAPES``; null is the candle.
    shape = Column(String(16), nullable=True)
    #: An ``ag_provider_model`` row; None runs on the default model.
    model_id = Column(Integer, nullable=True)
    #: One of REASONING_EFFORTS; None leaves the model row's own default.
    reasoning_effort = Column(String(10), nullable=True)
    #: Toolkit keys the bot may use; None means every toolkit.
    toolkits = Column(JSON, nullable=True)
    #: MCP connector keys the bot may reach; None means every enabled connector.
    connectors = Column(JSON, nullable=True)
    #: Names of the skills turned on for the bot; None or empty means none.
    skills = Column(JSON, nullable=True)
    #: Its orders and account reads go to the sandbox, whatever the platform's mode.
    paper = Column(Boolean, nullable=False, default=False)
    #: Its routines start runs; off holds every one, each keeping its own switch.
    automations_on = Column(Boolean, nullable=False, default=True, server_default=true())
    #: Whether its runs may run commands on this computer; off for every bot until the
    #: trader turns it on (``services.agent.commands.settings``).
    commands_on = Column(Boolean, nullable=False, default=False, server_default=false())
    #: One of COMMAND_LEVELS; turning commands on sets ``ask``, and any other stored
    #: value is read as ``ask``.
    command_level = Column(String(8), nullable=False, default="ask", server_default="ask")
    #: The folder its commands run in; None is its own folder in this user's data folder.
    command_folder = Column(Text, nullable=True)
    #: The level every tool but a command asks at, one of COMMAND_LEVELS
    #: (``services.agent.approval_levels``). Null on a bot saved before approval
    #: levels: everything but its commands asks.
    approval_level = Column(String(8), nullable=True, default="ask")

    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at = Column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )


class AgBot(_BotProfile, Base):
    """A bot the trader made: its name, its own instructions, model and tool scope."""

    __tablename__ = "ag_bot"

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False, index=True)
    may_trade = Column(Boolean, nullable=False, default=False)
    #: Out of the sidebar and unable to answer until restored; its chats are kept.
    archived = Column(Boolean, nullable=False, default=False, server_default=false())
    position = Column(Integer, nullable=False, default=0)


class AgBuiltinBot(_BotProfile, Base):
    """The built-in bot every conversation with no ``bot_id`` belongs to: one row.

    It has every field of a bot but ``archived`` and ``position``: it can be
    neither archived nor deleted, and heads every list. Tables that name a bot
    keep naming it as they always have, with null or :data:`BUILTIN_BOT_KEY`.
    """

    __tablename__ = "ag_builtin_bot"

    id = Column(Integer, primary_key=True)
    #: Its trading follows the request and the operator's switch unless the trader turns it off.
    may_trade = Column(Boolean, nullable=False, default=True)


class AgMemory(Base):
    """One bot's memory: the notes its turns read, and the archive they overflow into.

    ``bot_id`` :data:`BUILTIN_BOT_KEY` is the built-in bot. ``revision``
    grows with every write, so a writer that read an older one is refused
    rather than overwriting what it never saw.
    """

    __tablename__ = "ag_memory"
    __table_args__ = (UniqueConstraint("user_id", "bot_id", name="uq_ag_memory_owner"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False)
    bot_id = Column(Integer, nullable=False)
    notes = Column(Text, nullable=False, default="")
    archive = Column(Text, nullable=False, default="")
    #: What the trader asked the bot to forget, one phrase a line. A search of
    #: past chats leaves out every passage that names one.
    forgotten = Column(Text, nullable=False, default="", server_default="")
    revision = Column(Integer, nullable=False, default=0)
    updated_at = Column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )


class AgBotChange(Base):
    """One field of a bot as the trader changed it, its value before and after.

    Instructions and description are kept whole, secrets masked; another field
    is one line. ``restorable`` is set when ``before`` is the exact earlier
    instructions, so the editor can offer them back. ``bot_id``
    :data:`BUILTIN_BOT_KEY` is the built-in bot.
    """

    __tablename__ = "ag_bot_change"
    __table_args__ = (Index("ix_ag_bot_change_owner", "user_id", "bot_id", "id"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False)
    bot_id = Column(Integer, nullable=False)
    at = Column(DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None))
    #: One of BOT_CHANGE_ACTORS.
    actor = Column(String(10), nullable=False)
    field = Column(String(40), nullable=False)
    summary = Column(String(300), nullable=False)
    before = Column(Text, nullable=False)
    after = Column(Text, nullable=False)
    restorable = Column(Boolean, nullable=False, default=False)


class AgCommandRule(Base):
    """One command the trader saved with "Always allow this command".

    A rule allows exactly ``command`` in exactly ``folder`` for one bot on one
    engine kind (``api`` or an engine spec kind), compared as whole strings.
    ``bot_id`` None is the built-in bot.
    """

    __tablename__ = "ag_command_rule"
    __table_args__ = (Index("ix_ag_command_rule_owner", "user_id", "bot_id"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False)
    bot_id = Column(Integer, nullable=True)
    engine = Column(String(20), nullable=False)
    folder = Column(Text, nullable=False)
    command = Column(Text, nullable=False)
    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )


class AgCommandRun(Base):
    """One command a bot ran, or asked to run and was refused.

    ``approved_by`` is one of COMMAND_APPROVERS and ``outcome`` one of
    COMMAND_OUTCOMES. ``bot_id`` None is the built-in bot.
    """

    __tablename__ = "ag_command_run"
    __table_args__ = (Index("ix_ag_command_run_owner", "user_id", "bot_id", "id"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False)
    bot_id = Column(Integer, nullable=True)
    conversation_id = Column(Integer, nullable=True)
    run_id = Column(String(120), nullable=True)
    engine = Column(String(20), nullable=False)
    command = Column(Text, nullable=False)
    folder = Column(Text, nullable=False)
    level = Column(String(8), nullable=False)
    approved_by = Column(String(10), nullable=False)
    outcome = Column(String(12), nullable=False)
    exit_code = Column(Integer, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    started_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )


class AgSkill(Base):
    """A skill a bot learned: how this trader wants one kind of task done.

    ``bot_id`` :data:`BUILTIN_BOT_KEY` is the built-in bot. ``revision`` counts the
    skill's writes, for compare-and-set.
    """

    __tablename__ = "ag_skill"
    __table_args__ = (UniqueConstraint("user_id", "bot_id", "name", name="uq_ag_skill_owner_name"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False)
    bot_id = Column(Integer, nullable=False)
    name = Column(String(64), nullable=False)
    description = Column(String(300), nullable=False)
    body = Column(Text, nullable=False)
    revision = Column(Integer, nullable=False, default=1)
    #: Off keeps it out of the prompt and unread by the bot; it can still be changed.
    enabled = Column(Boolean, nullable=False, default=True, server_default=true())
    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )


class AgUploadedSkill(Base):
    """A skill pack the trader uploaded: a ``SKILL.md`` and its text pages.

    Install-wide, like the skills that ship in ``.claude/skills/``, and off for
    every bot until turned on in a bot's Skills settings. ``files`` maps each
    path in the pack to its text. ``sha256`` is the digest of the pack's paths
    and texts, ``size`` its unpacked bytes. ``revision`` counts uploads under
    this name: a replace adds one and keeps every bot's switch.

    SECURITY: the text is the trader's own and is never executed; it can never
    widen what a bot may do (``services/agent/skills/uploads.py``).
    """

    __tablename__ = "ag_uploaded_skill"

    id = Column(Integer, primary_key=True)
    name = Column(String(64), nullable=False, unique=True)
    description = Column(String(1024), nullable=False)
    files = Column(JSON, nullable=False)
    sha256 = Column(String(64), nullable=False)
    size = Column(Integer, nullable=False)
    source = Column(String(16), nullable=False, default="uploaded", server_default="uploaded")
    revision = Column(Integer, nullable=False, default=1, server_default="1")
    uploaded_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )


class AgSkillChange(Base):
    """One write to a bot's learned skills, with the skill before and after it, for Undo.

    ``before`` and ``after`` are JSON of the description and body: ``before``
    is null for a skill the write created, ``after`` for one it deleted.
    """

    __tablename__ = "ag_skill_change"
    __table_args__ = (Index("ix_ag_skill_change_owner", "user_id", "bot_id", "id"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False)
    bot_id = Column(Integer, nullable=False)
    at = Column(DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None))
    #: One of SKILL_ACTORS.
    actor = Column(String(10), nullable=False)
    conversation_id = Column(Integer, nullable=True)
    name = Column(String(64), nullable=False)
    summary = Column(String(300), nullable=False)
    before = Column(Text, nullable=True)
    after = Column(Text, nullable=True)


class AgMemoryChange(Base):
    """One write to a bot's memory, with the text before and after it, for Undo.

    The archive and forgotten columns are null when the write left them alone.
    """

    __tablename__ = "ag_memory_change"
    __table_args__ = (Index("ix_ag_memory_change_owner", "user_id", "bot_id", "id"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False)
    bot_id = Column(Integer, nullable=False)
    at = Column(DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None))
    #: One of MEMORY_ACTORS.
    actor = Column(String(10), nullable=False)
    conversation_id = Column(Integer, nullable=True)
    summary = Column(String(300), nullable=False)
    #: The memory's revision once this write was stored.
    revision = Column(Integer, nullable=False)
    notes_before = Column(Text, nullable=False)
    notes_after = Column(Text, nullable=False)
    archive_before = Column(Text, nullable=True)
    archive_after = Column(Text, nullable=True)
    forgotten_before = Column(Text, nullable=True)
    forgotten_after = Column(Text, nullable=True)


#: What a chat is for, beside a chat a person works in (None): the bot's main chat its
#: routines report into, a routine's own results chat, and a routine run's chat.
CONVERSATION_KINDS = ("main", "results", "run")


class AgConversation(Base):
    """One conversation, on one surface.

    Agno's own ``SqliteDb`` owns run and requirement state so a paused
    confirmation survives across requests, and it points at its own file under
    ``db/``. This table owns what the UI lists; ``agno_session_id`` is the join
    between the two.
    """

    __tablename__ = "ag_conversation"

    id = Column(Integer, primary_key=True)
    # The session username, matching database/watchlist_db.py and
    # database/strategy_module_db.py. OpenAlgo is single user per deployment, so
    # this keeps the schema honest rather than isolating tenants.
    user_id = Column(String(80), nullable=False, index=True)

    title = Column(String(300), nullable=True)
    surface = Column(String(20), nullable=False, default="chat")
    agno_session_id = Column(String(120), nullable=True, index=True)
    #: An ``ag_bot`` row; None is the built-in bot.
    bot_id = Column(Integer, nullable=True, index=True)
    #: The model this conversation was moved to; None follows its bot's.
    model_id = Column(Integer, nullable=True)
    #: The level this chat runs commands at, one of COMMAND_LEVELS; None follows its bot's.
    command_level = Column(String(8), nullable=True)
    #: The level every other tool of this chat asks at; None follows its bot's.
    approval_level = Column(String(8), nullable=True)
    #: The last message a noticing pass read; None before the first.
    noticed_through = Column(Integer, nullable=True)
    #: Opened by a pick on a new bot's setup card; its turns are setup until the bot
    #: has instructions.
    setting_up = Column(Boolean, nullable=False, default=False, server_default=false())
    #: Where the chat was opened when not the Agent page: ``trading`` for the
    #: agent panel beside the chart (:data:`OPENED_ON_TRADING`), else None.
    opened_on = Column(String(20), nullable=True)
    #: None for a chat a person works in; ``main``, the bot's chat its routines report
    #: into; ``results``, a routine's own results chat; ``run``, a routine run's chat.
    kind = Column(String(10), nullable=True)
    #: The routine of a ``results`` or ``run`` chat.
    routine_id = Column(Integer, nullable=True)

    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at = Column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )

    __table_args__ = (Index("ix_ag_conversation_user_updated", "user_id", "updated_at"),)


class AgConversationIdFloor(Base):
    """The highest id a conversation was given; a new one is numbered above it.

    SQLite numbers a new row one above the highest id still in its table, so
    deleting the newest conversation would give its id to the next one, with
    whatever is still written under that id: the answer a stopped turn stores,
    an engine session, audit and usage rows. ``AUTOINCREMENT`` keeps such a
    floor too, but SQLite adds it only by rebuilding the table.
    """

    __tablename__ = "ag_conversation_id_floor"

    id = Column(Integer, primary_key=True)
    highest = Column(Integer, nullable=False)


_FLOOR_ROW = 1


def _newest_id() -> Any:
    return func.coalesce(select(func.max(AgConversation.id)).scalar_subquery(), 0)


def _highest_given() -> Any:
    floor = (
        select(AgConversationIdFloor.highest)
        .where(AgConversationIdFloor.id == _FLOOR_ROW)
        .scalar_subquery()
    )
    return func.max(func.coalesce(floor, 0), _newest_id())


def _raise_floor(connection: Any, given: Any) -> None:
    raised = sqlite_insert(AgConversationIdFloor).values(id=_FLOOR_ROW, highest=given)
    connection.execute(
        raised.on_conflict_do_update(
            index_elements=[AgConversationIdFloor.id],
            set_={"highest": raised.excluded.highest},
            where=raised.excluded.highest > AgConversationIdFloor.highest,
        )
    )


@event.listens_for(AgConversation, "before_insert")
def _number_above_the_floor(_mapper: Any, connection: Any, target: AgConversation) -> None:
    if target.id is None and connection.dialect.name == "sqlite":
        target.id = select(_highest_given() + 1).scalar_subquery()


@event.listens_for(AgConversation, "after_insert")
def _keep_the_floor(_mapper: Any, connection: Any, target: AgConversation) -> None:
    if connection.dialect.name == "sqlite":
        _raise_floor(connection, target.id)


_CHAT_FOLDER = re.compile(r"[0-9]{1,15}")


def _highest_numbered(folder: Path) -> int:
    try:
        return max(
            (int(entry.name) for entry in folder.iterdir() if _CHAT_FOLDER.fullmatch(entry.name)),
            default=0,
        )
    except OSError:
        return 0


def settle_conversation_id_floor() -> None:
    """Raise the floor above every id a conversation was given, for a store from before it.

    A chat deleted before the floor existed can still be named by rows in other
    tables (an answer stored after the delete, an engine pin, audit and usage
    rows) and by its media and view folders, so the floor counts them all.

    Raises:
        SQLAlchemyError: The floor could not be written; it is rolled back.
    """
    if engine.dialect.name != "sqlite":
        return
    from services.agent import mcp_app_store, media_store

    named = [
        _highest_numbered(media_store.MEDIA_ROOT),
        _highest_numbered(mcp_app_store.APPS_ROOT),
    ]
    columns = [AgConversation.id] + [
        table.c.conversation_id
        for table in Base.metadata.sorted_tables
        if "conversation_id" in table.c
    ]
    with engine.begin() as connection:
        named += [connection.scalar(select(func.max(column))) or 0 for column in columns]
        _raise_floor(connection, max(named))


class AgMessage(Base):
    """One rendered turn.

    ``tools`` and ``notices`` are JSON because they are only ever read as part of
    the message that owns them, never queried across messages. A child table
    would buy nothing and cost a migration every time a frame gains a field.
    """

    __tablename__ = "ag_message"

    id = Column(Integer, primary_key=True)
    conversation_id = Column(
        Integer,
        ForeignKey("ag_conversation.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    role = Column(String(20), nullable=False)
    content = Column(Text, nullable=False, default="")
    tools = Column(JSON, nullable=True)
    notices = Column(JSON, nullable=True)
    #: Who wrote a ``user`` row the trader did not type: one of MESSAGE_ORIGINS,
    #: or None for the trader's own words.
    origin = Column(String(20), nullable=True)
    #: A ``user`` row the running answer took in while it worked.
    sent_mid_turn = Column(Boolean, nullable=False, default=False)

    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (Index("ix_ag_message_conversation_created", "conversation_id", "created_at"),)


class AgQueuedMessage(Base):
    """A message sent while its chat was answering: waiting for the next turn, or
    steered into the running one and not yet taken in.

    The server sends the oldest waiting ones when the answer ends, whether or
    not a page is open. ``options`` holds the turn's switches as the composer
    sent them (``web_search``, ``trading_enabled``, ``reasoning_effort``), the
    files it carries (``attachments``, as the composer sent them) and the chat
    app it came from (``channel``); the model is the chat's when the message
    is sent, not when it was typed.

    ``steer_group`` is set while the message is steered into the running
    turn: the messages steered together share it, and the row goes once the
    turn takes them in. A turn that ends first puts them back to wait, so a
    message is never lost between the two. ``held`` says why a message waits
    when it did not choose to: ``files`` (the turn cannot take the files it carries),
    ``person`` (the turn waits on the trader's answer) or ``restart`` (it
    stopped the turn and goes first).
    """

    __tablename__ = "ag_queued_message"

    id = Column(Integer, primary_key=True)
    conversation_id = Column(
        Integer,
        ForeignKey("ag_conversation.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(String(80), nullable=False)
    content = Column(Text, nullable=False)
    options = Column(JSON, nullable=True)
    steer_group = Column(String(40), nullable=True)
    held = Column(String(16), nullable=True)

    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )


class AgCheckBack(Base):
    """A time a bot set to come back to a chat, with what to check then.

    ``status`` moves pending -> starting -> started, or to failed or cancelled.
    The clock claims a row by moving it to ``starting`` before it asks for the
    turn, so a row is started at most once; a row found ``starting`` after a
    restart is failed, never started again. ``retry_at`` puts off a row whose
    chat was busy. ``bot_id`` None is the built-in bot. ``options`` holds the
    switches of the turn that set it (``web_search``, ``trading_enabled``), and
    its own turn asks for the same, and ``send_to``, the channels its answer is
    also sent to. ``sent`` keeps how each of them took it. The trader may pause a
    pending row (``paused``) and resume it (``pending`` again); one that came due
    while paused starts on the next tick, and ``resumed_at`` is when it was
    resumed, so its lateness counts from then. Its bot's automations switch and
    Pause all hold a pending row the same way, and turning them back on sets
    ``resumed_at`` too.
    """

    __tablename__ = "ag_check_back"

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False)
    bot_id = Column(Integer, nullable=True)
    conversation_id = Column(
        Integer,
        ForeignKey("ag_conversation.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    note = Column(String(500), nullable=False)
    due_at = Column(DateTime, nullable=False)
    retry_at = Column(DateTime, nullable=True)
    status = Column(String(12), nullable=False, default="pending")
    outcome = Column(String(300), nullable=True)
    options = Column(JSON, nullable=True)
    watch_id = Column(Integer, nullable=True)
    sent = Column(JSON, nullable=True)
    resumed_at = Column(DateTime, nullable=True)
    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    ended_at = Column(DateTime, nullable=True)

    __table_args__ = (Index("ix_ag_check_back_status_due", "status", "due_at"),)


class AgWatch(Base):
    """A price or an order a bot watches in a chat, with no model running.

    ``status`` moves watching -> fired, expired or cancelled. Firing moves the
    row to ``fired`` and adds a check-back due at once, with this row's id as
    its ``watch_id``, in one transaction, so a watch fires at most once and its
    turn starts the way a check-back's does. ``condition`` is ``above`` (the
    price at or above ``level``) or ``below``, checked on the clock; or
    ``order`` with ``orderid`` set and ``level`` 0, fired by the order's own
    update. ``options`` holds the switches of the turn that set it.
    ``fired_words`` say what it saw when it fired, which its turn's opening
    puts before ``note``. ``paper`` marks an order read from the sandbox, the
    book it is looked up in again at start. ``options.send_to`` names the
    channels its check-back's answer is also sent to.
    """

    __tablename__ = "ag_watch"

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False)
    bot_id = Column(Integer, nullable=True)
    conversation_id = Column(
        Integer,
        ForeignKey("ag_conversation.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    symbol = Column(String(60), nullable=False)
    exchange = Column(String(20), nullable=False)
    orderid = Column(String(60), nullable=True, index=True)
    paper = Column(Boolean, nullable=True)
    condition = Column(String(8), nullable=False)
    level = Column(Float, nullable=False)
    note = Column(String(500), nullable=False)
    status = Column(String(12), nullable=False, default="watching", index=True)
    set_price = Column(Float, nullable=True)
    last_price = Column(Float, nullable=True)
    checked_at = Column(DateTime, nullable=True)
    fired_price = Column(Float, nullable=True)
    fired_words = Column(String(300), nullable=True)
    expires_at = Column(DateTime, nullable=False)
    options = Column(JSON, nullable=True)
    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    ended_at = Column(DateTime, nullable=True)


class AgInbox(Base):
    """One item that needs the trader: the one source the chat, the Inbox and the chat apps read.

    ``kind`` is ``approval`` (a call waiting on a decision), ``question`` (a
    bot's question), ``sign_in`` (a connection a run waits on), ``failed`` (a
    routine or check-back that could not run, one per failure streak),
    ``engine`` (an engine a failed re-test switched off), ``offer`` (skills to
    turn on for a bot, once after an upgrade) or ``channel`` (an alert channel
    that stopped, such as WhatsApp logged out). ``state`` is ``open``
    until it is settled, once, with a compare-and-set; ``settled_by`` and
    ``outcome`` say how. The database default of ``state`` is ``settled`` so
    the result lines kept before items existed never count as open. ``card`` is
    what the item shows and what answering it sends; ``run_id`` and
    ``request_id`` name the run and the request it answers. ``read_at`` is
    kept from the lines this table held before and is no longer written.
    """

    __tablename__ = "ag_inbox"

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False, index=True)
    bot_id = Column(Integer, nullable=True)
    conversation_id = Column(
        Integer,
        ForeignKey("ag_conversation.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )
    kind = Column(String(12), nullable=False)
    origin = Column(String(16), nullable=False)
    subject = Column(String(200), nullable=False)
    text = Column(Text, nullable=False)
    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    read_at = Column(DateTime, nullable=True)
    link = Column(String(200), nullable=True)
    state = Column(String(10), nullable=False, default="open", server_default="settled")
    card = Column(JSON, nullable=True)
    run_id = Column(String(64), nullable=True)
    request_id = Column(String(64), nullable=True)
    routine_id = Column(Integer, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    settled_at = Column(DateTime, nullable=True)
    settled_by = Column(String(12), nullable=True)
    outcome = Column(String(300), nullable=True)

    __table_args__ = (
        Index("ix_ag_inbox_open", "user_id", "state", "id"),
        Index("ix_ag_inbox_run", "run_id"),
        Index("ix_ag_inbox_routine", "routine_id"),
    )


CHANNEL_KINDS = ("telegram", "whatsapp", "slack", "discord")


class AgChannel(Base):
    """A chat app the trader talks to their bots from, paired with a one-time code.

    A trader has at most one of each ``kind``, and an account in the app
    (``external_id``, such as a Telegram user id) belongs to one trader only.
    Messages are taken only from ``chat_id``, the private chat it paired in.
    WhatsApp has no code: its ``external_id`` is the OpenAlgo user who linked
    the device, and its ``chat_id`` is ``self``, their chat with themselves.
    Slack and Discord pair with a code too: ``external_id`` is the member's or
    user's id there and ``chat_id`` their direct-message channel with the bot.
    ``bot_id`` (None for the built-in bot) and ``conversation_id`` are where
    its next message goes. ``trading`` lets its turns use the order tools;
    it is off until the trader turns it on. ``enabled`` off keeps the pairing
    but answers each message with one line saying the bot is paused there.
    """

    __tablename__ = "ag_channel"

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False)
    kind = Column(String(16), nullable=False)
    external_id = Column(String(64), nullable=False)
    chat_id = Column(String(64), nullable=False)
    label = Column(String(120), nullable=False, default="")
    bot_id = Column(Integer, nullable=True)
    conversation_id = Column(Integer, nullable=True)
    trading = Column(Boolean, nullable=False, default=False)
    enabled = Column(Boolean, nullable=False, default=True, server_default=true())
    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (
        UniqueConstraint("user_id", "kind", name="uq_ag_channel_owner"),
        UniqueConstraint("kind", "external_id", name="uq_ag_channel_account"),
    )


#: How many AI runs a routine may start in an IST day unless the trader sets another.
ROUTINE_AI_RUNS_PER_DAY = 24


class AgRoutine(Base):
    """A task a bot does each time its trigger comes, each run in a new chat of its own.

    ``trigger`` is ``schedule``, ``webhook`` or ``event``, set when it is made.
    ``schedule`` is :class:`services.agent.routine_schedule.Schedule` as JSON
    for a scheduled routine, and empty for the others. ``event`` is what an
    event routine waits for, ``{"on", "symbol"}``. ``webhook_hash`` is the
    SHA-256 of a webhook routine's address token; the token itself is never
    stored. ``failures`` counts the runs in a row that failed to start, and
    ``failed_at`` is when the last did, which spaces out the next. ``bot_id``
    None is the built-in bot. ``options`` holds the switches its turns ask
    for (``web_search``, ``trading_enabled``, and ``may_trade`` for a
    scheduled routine that trades on its own; see ``routine_trading``).
    ``kind`` is what a run does: ``ai``, a turn of its bot; ``code``, the
    Python in ``code`` run in a process of its own, what it prints the result;
    or ``check``, a check run first that wakes a turn only when it finds
    something. ``check_spec`` is a check's ``{"type": "code"}``, the Python in
    ``code``, or ``{"type": "url", "url"}``, a page it reads, and
    ``check_state`` what that page said when read last, ``{"hash", "text",
    "at"}``, the text cut to size (see ``routine_kinds``). ``time_limit`` is
    how many seconds its Python may run; None for the default.
    ``approved_code`` is the SHA-256 of the code the trader read and confirmed
    on the Automations page when letting a code routine place orders.
    ``ai_runs_per_day`` is how many AI runs it may start in an IST day, and
    ``capped_on`` the IST day (``YYYY-MM-DD``) it last reached that, so the
    trader is told once a day (see ``routine_limits``). ``runs_left`` counts
    down a schedule's ``repeat``; None for no end. ``undo`` holds what the
    Automations page's last change replaced, ``{"before": {field: value},
    "at": updated_at, "on": enabled after it, "left": runs_left before it}``,
    until any other change clears it (see ``routine_undo``). ``due_from`` is
    when a change last turned it on, changed its schedule or restored its
    archived bot: the clock runs no time from before it, so such a change never
    brings back a time already passed. None until the first such change.

    SECURITY: ``search_words`` are the only words a run's web searches are
    built from, so they hold only what the trader typed: the task typed on the
    Automations page, or the trader's messages in the chat where a bot set the
    task. Never a task a model wrote, nor the words of a webhook call or an
    event that started a run.

    SECURITY: a code routine's run may place orders only while ``options``
    has ``may_trade`` and ``approved_code`` is the digest of ``code`` as it is
    now, so a change to the code stops its orders until the trader reads the
    new code and confirms it (``routine_kinds.order_refusal``).
    """

    __tablename__ = "ag_routine"

    id = Column(Integer, primary_key=True)
    user_id = Column(String(80), nullable=False, index=True)
    bot_id = Column(Integer, nullable=True)
    name = Column(String(80), nullable=False)
    task = Column(Text, nullable=False)
    search_words = Column(Text, nullable=True)
    schedule = Column(JSON, nullable=False)
    trigger = Column(String(10), nullable=False, default="schedule", server_default="schedule")
    event = Column(JSON, nullable=True)
    webhook_hash = Column(String(64), nullable=True)
    enabled = Column(Boolean, nullable=False, default=True, server_default=true())
    options = Column(JSON, nullable=True)
    kind = Column(String(10), nullable=False, default="ai", server_default="ai")
    code = Column(Text, nullable=True)
    check_spec = Column(JSON, nullable=True)
    check_state = Column(JSON, nullable=True)
    time_limit = Column(Integer, nullable=True)
    approved_code = Column(String(64), nullable=True)
    ai_runs_per_day = Column(
        Integer,
        nullable=False,
        default=ROUTINE_AI_RUNS_PER_DAY,
        server_default=str(ROUTINE_AI_RUNS_PER_DAY),
    )
    capped_on = Column(String(10), nullable=True)
    runs_left = Column(Integer, nullable=True)
    failures = Column(Integer, nullable=False, default=0, server_default="0")
    failed_at = Column(DateTime, nullable=True)
    undo = Column(JSON, nullable=True)
    due_from = Column(DateTime, nullable=True)
    delivery_error = Column(String(300), nullable=True)
    delivery_failed_at = Column(DateTime, nullable=True)
    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (Index("ix_ag_routine_webhook_hash", "webhook_hash", unique=True),)


class AgRoutineRun(Base):
    """One scheduled time of a routine, one call or event, or one Run now, and how it went.

    Unique on the routine and the time it was for, so a time is run at most
    once whatever brings it back, and on the routine and ``delivery``, so a
    call or event delivered twice runs once. ``source``: ``schedule``,
    ``manual``, ``webhook`` or ``event``. ``status``: ``waiting`` (a call or
    event the clock has yet to start), ``starting``, ``started``, ``failed``,
    ``missed`` or ``skipped``. ``opening`` is a waiting run's first message,
    kept until it starts. ``times`` is how many scheduled times a skipped row
    stands for: times skipped for the same reason one after another share one
    row, ``first_for`` the first of them and ``scheduled_for`` the newest.
    ``started_at`` is when a run started, the moment the daily limit charges
    it to; None before, and for rows from before it was recorded. ``ai`` is
    whether the run is a turn of the bot, which the daily limit counts: the
    run of a code routine, and a check that woke nobody, is not. ``ran`` is
    the status of a code run or a check that finished, with what it printed
    (``output``, cut to size), the end of what it wrote to stderr
    (``errors``), how long it took (``duration_ms``) and its order calls
    (``orders``). Quiet ``ran`` runs one after another share a row, as
    skipped ones do.
    """

    __tablename__ = "ag_routine_run"

    id = Column(Integer, primary_key=True)
    routine_id = Column(
        Integer,
        ForeignKey("ag_routine.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    user_id = Column(String(80), nullable=False)
    scheduled_for = Column(DateTime, nullable=False)
    status = Column(String(12), nullable=False)
    manual = Column(Boolean, nullable=False, default=False, server_default=false())
    source = Column(String(10), nullable=False, default="schedule", server_default="schedule")
    delivery = Column(String(80), nullable=True)
    opening = Column(Text, nullable=True)
    conversation_id = Column(Integer, nullable=True)
    outcome = Column(String(300), nullable=True)
    times = Column(Integer, nullable=False, default=1, server_default="1")
    first_for = Column(DateTime, nullable=True)
    started_at = Column(DateTime, nullable=True)
    ai = Column(Boolean, nullable=False, default=True, server_default=true())
    output = Column(Text, nullable=True)
    errors = Column(Text, nullable=True)
    duration_ms = Column(Integer, nullable=True)
    orders = Column(JSON, nullable=True)
    report = Column(String(8), nullable=True)
    report_text = Column(Text, nullable=True)
    report_question = Column(Text, nullable=True)
    report_to = Column(Integer, nullable=True)
    report_message = Column(Integer, nullable=True)
    finished_at = Column(DateTime, nullable=True)
    sent = Column(JSON, nullable=True)
    created_at = Column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    __table_args__ = (
        UniqueConstraint("routine_id", "scheduled_for", name="uq_ag_routine_run_time"),
        Index("ix_ag_routine_run_delivery", "routine_id", "delivery", unique=True),
        Index("ix_ag_routine_run_report", "report", "finished_at"),
        Index("ix_ag_routine_run_report_to", "report_to"),
        Index("ix_ag_routine_run_chat", "conversation_id"),
    )


class AgAudit(Base):
    """Append-only record of every mutating tool call.

    Two rows per call, ``attempt`` then ``result``, and one more per approval
    ``decision``. Nothing in this module updates or deletes a row here.

    ``conversation_id`` is a plain Integer with no foreign key on purpose: this
    is a trade audit and it has to outlive the conversation it was typed into,
    so deleting a conversation leaves these rows exactly where they are.

    ``run_id`` is a String because agno's run ids are opaque strings, and the
    same id appears in the ``start`` frame the client received.

    ``user_id`` and ``bot_id`` are the chat's owner when the row was written
    (``bot_id`` None is the built-in bot), so a bot's journal keeps its orders
    after the chat is deleted. ``paper`` is whether the call ran against the
    sandbox; None on a ``decision`` row and on rows written before it was kept.
    """

    __tablename__ = "ag_audit"

    id = Column(Integer, primary_key=True)
    ts = Column(DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None))

    phase = Column(String(16), nullable=False)
    tool = Column(String(120), nullable=False)
    conversation_id = Column(Integer, nullable=True, index=True)
    run_id = Column(String(120), nullable=True, index=True)

    args = Column(JSON, nullable=True)
    risk_verdict = Column(String(60), nullable=True)
    ok = Column(Boolean, nullable=True)
    response = Column(JSON, nullable=True)
    order_ids = Column(JSON, nullable=True)

    user_id = Column(String(80), nullable=True)
    bot_id = Column(Integer, nullable=True)
    paper = Column(Boolean, nullable=True)

    __table_args__ = (
        Index("ix_ag_audit_conversation_ts", "conversation_id", "ts"),
        Index("ix_ag_audit_run_ts", "run_id", "ts"),
        Index("ix_ag_audit_owner_ts", "user_id", "ts"),
    )


class AgUsage(Base):
    """Append-only record of the tokens and money each answer and summary used.

    One row per streamed answer, per summary of earlier turns and per engine
    safety Test, which has no chat; a run that paused for an approval and was
    resumed has a row for each part.
    ``conversation_id`` has no foreign key for the reason ``ag_audit`` has
    none: deleting or editing a chat must not take what it spent out of the
    month. No text of the conversation is stored here.

    ``billing`` is the usage frame's: ``metered``, ``subscription`` or
    ``engine``. ``cost_usd`` is None when the turn has no per-token price (a
    plan or an engine sign-in) or its model is missing from the price table.
    ``user_id`` and ``bot_id`` are stamped from the chat as ``ag_audit``'s are.
    ``source`` is one of :data:`USAGE_SOURCES`; None on a row booked before
    sources were recorded, which reads as not recorded.
    """

    __tablename__ = "ag_usage"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ts: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )

    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    billing: Mapped[str] = mapped_column(String(16), nullable=False)
    model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    conversation_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(120), nullable=True)

    input_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cached_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reasoning_tokens: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cost_usd: Mapped[float | None] = mapped_column(Float, nullable=True)

    user_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    bot_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    source: Mapped[str | None] = mapped_column(String(16), nullable=True)

    __table_args__ = (
        Index("ix_ag_usage_ts", "ts"),
        Index("ix_ag_usage_owner_ts", "user_id", "ts"),
        Index("ix_ag_usage_conversation", "conversation_id"),
        Index("ix_ag_usage_run", "run_id"),
    )


class AgEngine(Base):
    """What the operator saved for one coding-agent CLI engine.

    ``kind`` is a kind from ``services.agent.engines.spec.ENGINE_KINDS``. An
    engine with no row uses the automatic search, is off and is untested.
    Discovery's findings are never stored here: they live in memory and are
    asked of the CLI again on every refresh.
    """

    __tablename__ = "ag_engine"

    kind: Mapped[str] = mapped_column(String(32), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    cli_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    confinement: Mapped[str] = mapped_column(String(20), nullable=False, default="untested")
    confinement_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    confined_fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)
    confined_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )


class AgEngineSession(Base):
    """The engine a conversation runs on, written by its first engine turn.

    A conversation is pinned to one engine for its whole life: the row exists
    from the moment that turn is claimed, and ``engine_session_id`` is filled
    in once the engine reports the session it resumes from (Claude Code's
    ``session_id``). A conversation with no row has had no engine turn, and
    one has at most one row.

    Removing messages clears ``engine_session_id`` and raises ``generation``.
    A turn stores the session its engine reports only while the generation
    is still the one it read, so a turn that started before the edit cannot
    bring the old session back.
    """

    __tablename__ = "ag_engine_session"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("ag_conversation.id", ondelete="CASCADE"),
        nullable=False,
    )
    engine_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    engine_session_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    generation: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )

    __table_args__ = (Index("uq_ag_engine_session_conversation", "conversation_id", unique=True),)


class AgMcpServer(Base):
    """One MCP connector's per-install state.

    ``source`` is ``builtin`` (shipped and on by default, such as NSE),
    ``module`` (a reviewed vendor module under ``mcp_connectors/``) or
    ``custom`` (added by the trader). A builtin or module row holds only what
    the trader chose: the switch, the test result and, through ``ag_secret``,
    the key. Its title, address and tools always come from the module. A custom
    row holds its own title, address and header names; the header values live
    in ``ag_secret`` as ``mcp:<key>:header:<Header-Name>`` and never here.

    ``config_rev`` moves on every change to the address or a header value, and
    a test counts as current only while ``tested_rev`` equals it, so a test that
    finished after an edit can never switch on the edited connector.

    ``tool_permissions`` maps a tool name to ``allow``, ``ask`` or ``block``
    for the tools the trader set one by one; a tool not in it takes
    ``default_permission``, and a null default is ``allow``. Null
    ``tool_permissions`` is a row from before per-tool permissions, read from
    the legacy ``trusted_tools`` until the migration converts it: its ticked
    tools allowed and, for a custom row, the default ``ask``.
    ``server_info`` is what a custom connector's server said about itself in
    its last passing test, already cleaned for display. ``auth_method`` is how
    a custom connector proves who it is (``oauth``, ``header`` or ``none``);
    null on a row saved before the choice existed. ``show_views`` is false when
    the trader switched off the views its tools ship (MCP Apps); null is on.
    """

    __tablename__ = "ag_mcp_server"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    module_slug: Mapped[str | None] = mapped_column(String(24), nullable=True)

    title: Mapped[str | None] = mapped_column(String(120), nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    use_for: Mapped[str | None] = mapped_column(Text, nullable=True)

    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    header_names: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    trusted_tools: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    tool_permissions: Mapped[dict[str, str] | None] = mapped_column(JSON, nullable=True)
    default_permission: Mapped[str | None] = mapped_column(String(8), nullable=True)
    server_info: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    auth_method: Mapped[str | None] = mapped_column(String(8), nullable=True)
    show_views: Mapped[bool | None] = mapped_column(Boolean, nullable=True)

    config_rev: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    tested_rev: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_test_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_test_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_test_tools: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        default=lambda: datetime.now(UTC).replace(tzinfo=None),
        onupdate=lambda: datetime.now(UTC).replace(tzinfo=None),
    )


class AgTransfer(Base):
    """One agent file the trader imported: what it was, and the bots it went into.

    ``sha256`` is the digest of the file as uploaded, so importing it again
    finds this row. ``bots`` maps each bot's key in the file to the bot here
    it was added as or merged into (0 for the built-in bot), which is where
    the same bot goes next time. ``counts`` is what the import added.
    """

    __tablename__ = "ag_transfer"
    __table_args__ = (UniqueConstraint("user_id", "sha256", name="uq_ag_transfer_file"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(80), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    #: ``openalgo``, ``bot_file``, ``assistant`` or ``skills``.
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False, default="")
    bots: Mapped[dict[str, int] | None] = mapped_column(JSON, nullable=True)
    counts: Mapped[dict[str, int] | None] = mapped_column(JSON, nullable=True)
    imported_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=lambda: datetime.now(UTC).replace(tzinfo=None)
    )


class AgImportedCall(Base):
    """A call from a bot's journal on another OpenAlgo, shown in its journal here as imported.

    Kept apart from ``ag_audit`` on purpose: the audit records what ran on
    this OpenAlgo, and the daily limits and the routine allowances count its
    rows. ``bot_id`` None is the built-in bot.
    """

    __tablename__ = "ag_imported_call"
    __table_args__ = (Index("ix_ag_imported_call_owner_at", "user_id", "bot_id", "at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[str] = mapped_column(String(80), nullable=False)
    bot_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime, nullable=False)
    tool: Mapped[str] = mapped_column(String(120), nullable=False)
    line: Mapped[str] = mapped_column(Text, nullable=False, default="")
    outcome: Mapped[str] = mapped_column(String(10), nullable=False)
    paper: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    order_ids: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    chat: Mapped[str | None] = mapped_column(String(300), nullable=True)
    transfer_id: Mapped[int | None] = mapped_column(Integer, nullable=True)


# ---------------------------------------------------------------------------
# Init
# ---------------------------------------------------------------------------


def init_db() -> None:
    """Create the agent tables if they do not exist, then add any missing connector row.

    A message steered into a turn the last run of the app never finished waits
    again, so a restart loses nothing.

    A store from an earlier release gains its approval level columns and the
    places of its Slack and Discord sends first (``agent_start_db``), the same
    as ``upgrade/migrate_agent_approval_levels.py`` and
    ``upgrade/migrate_agent_send_places.py`` give it.

    The connector rows are the ones ``upgrade/migrate_agent_mcp_connectors.py``
    adds too, through the same function, so either may run first; the built-in
    bot's row is made the same way with ``upgrade/migrate_agent_builtin_bot.py``.

    Failures are logged and swallowed. The agent is optional, and a platform
    that will not boot because the agent could not create its tables is worse
    than one that boots without it. The scoped session is released here because
    this runs in a startup worker that then goes away.
    """
    try:
        from database.db_init_helper import init_db_with_logging

        init_db_with_logging(Base, engine, "Agent DB", logger)
    except Exception:
        logger.exception("Agent DB: failed to initialize")
        db_session.rollback()
        db_session.remove()
        from database.agent_start_db import try_again

        try_again(engine)
        return
    try:
        from database.agent_start_db import bring_forward

        bring_forward(engine)
    except Exception:
        logger.exception("Agent DB: could not bring the store forward from its last release")
    try:
        settle_conversation_id_floor()
    except SQLAlchemyError:
        logger.exception("Agent DB: could not keep the highest conversation id")
    try:
        from database.agent_usage_db import settle_source_column

        if settle_source_column(engine):
            logger.info("Agent DB: the usage ledger now keeps who started the work")
    except Exception:
        logger.exception("Agent DB: could not add the usage ledger's source column")
    try:
        from services.agent.mcp.store import seed_connector_rows

        seed_connector_rows(engine)
    except Exception:
        logger.exception("Agent DB: could not add the MCP connector rows")
    unsteer_all_queued()
    # Sealed by the app as the user it runs as, never by an upgrade script: an
    # update may run those as root, and a key file root makes is one the web
    # server cannot read.
    try:
        reseal_secrets()
    except VaultUnavailable as exc:
        logger.warning(
            "Agent DB: %s did not answer, so the saved agent keys stay as they are for now",
            exc.where,
        )
    except Exception:
        logger.exception("Agent DB: could not seal the saved agent keys")
        db_session.rollback()
    try:
        settle_builtin_bot()
    except SQLAlchemyError:
        logger.exception(
            "Agent DB: could not make the built-in bot's row; its first read tries again"
        )
    try:
        from services.agent.skills.offer import settle_install

        settle_install()
    except Exception:
        logger.exception("Agent DB: could not decide whether to ask about skills")
    try:
        from services.agent.skills.catalog import settle_uploaded_names

        settle_uploaded_names()
    except Exception:
        logger.exception("Agent DB: could not settle the names of the uploaded skills")
    try:
        from services.agent.engines.chat import turn_on_passed_engines

        for kind in turn_on_passed_engines():
            logger.info("Agent DB: engine %s passed its safety test, so it is on now", kind)
    except Exception:
        logger.exception("Agent DB: could not turn on the engines that passed their safety test")
        db_session.rollback()
    try:
        hold_secrets_for_masking()
    finally:
        db_session.remove()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def utcnow() -> datetime:
    """Naive UTC, matching how every timestamp column in this module is stored."""
    return datetime.now(UTC).replace(tzinfo=None)


def _iso(value: datetime | None) -> str | None:
    """A stored naive-UTC timestamp as an explicit UTC ISO string.

    The API layer converts to IST for display. Emitting the offset here means a
    consumer never has to guess what the bare string meant.
    """
    if value is None:
        return None
    return value.replace(tzinfo=UTC).isoformat()


def fingerprint(value: str | None) -> str:
    """A display-safe identifier for a secret.

    Last four characters plus a truncated SHA-256, which is enough for an
    operator to tell two keys apart and to confirm the one they pasted is the
    one that is stored, and not enough to recover any of it. A value of eight
    characters or fewer has no safe tail to show, so it gets a constant.

    Args:
        value: The plaintext secret, or None.

    Returns:
        Either ``"...abcd sha256:0123456789ab"`` or ``"...????"``.
    """
    if not value or len(value) <= 8:
        return "...????"
    digest = hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]
    return f"...{value[-4:]} sha256:{digest}"


def provider_secret_name(provider_kind: str) -> str:
    """The secret name shared by every model of one provider kind.

    Args:
        provider_kind: One of ``PROVIDER_KINDS``.

    Returns:
        The ``provider:{kind}`` secret name.
    """
    return f"{SECRET_PROVIDER_PREFIX}{provider_kind}"


def model_secret_name(model_id: int) -> str:
    """The secret name for a per-model key override.

    Args:
        model_id: The ``ag_provider_model`` row id.

    Returns:
        The ``model:{id}`` secret name.
    """
    return f"{SECRET_MODEL_PREFIX}{model_id}"


def engine_secret_name(kind: str, env: str) -> str:
    """The secret name of an engine's API key: ``engine:{kind}:{variable}``."""
    return f"{SECRET_ENGINE_PREFIX}{kind}:{env}"


def _normalize_base_url(base_url: str | None) -> str | None:
    """An empty or whitespace-only base URL is NULL, not an empty string.

    Two spellings of "no endpoint" would defeat the duplicate check and would
    make ``providers.py`` decide whether to pass ``api_base=""`` to LiteLLM.
    """
    if base_url is None:
        return None
    cleaned = str(base_url).strip()
    return cleaned or None


def _secret_index(names: list[str]) -> dict[str, AgSecret]:
    """Look up several secrets by name in one query, as a name -> row map."""
    if not names:
        return {}
    rows = db_session.query(AgSecret).filter(AgSecret.name.in_(set(names))).all()
    return {row.name: row for row in rows}


# ---------------------------------------------------------------------------
# Serialization
#
# Nothing here ever returns a secret value. A key is reported as a boolean and
# a fingerprint, which is what the setup UI needs and all it is allowed to have:
# the password input starts empty even when a key is configured, and blank on
# save means "keep the existing key".
# ---------------------------------------------------------------------------


def shown_name(row: AgProviderModel) -> str:
    """The row's name wherever OpenAlgo shows it: an OpenCode row still named as
    it was when it was added is named by its sign-in, its stored name and model
    kept."""
    kind, _, model = str(row.model_name or "").partition("/")
    if row.provider_kind != ENGINE_PROVIDER_KIND or kind != "opencode" or not model:
        return row.display_name
    from services.agent.engines.acp import opencode_signins

    return opencode_signins.shown_row_name(
        row.display_name, None if model == DEFAULT_MODEL else model
    )


def provider_model_to_dict(
    row: AgProviderModel, secret_index: dict[str, AgSecret] | None = None
) -> dict:
    """One model row as plain JSON-safe data, with its key described but not shown.

    Args:
        row: The model row.
        secret_index: Optional pre-fetched name -> secret map, so listing many
            models costs one secret query rather than one per row. Looked up
            here when not supplied.

    Returns:
        A dict carrying ``has_api_key``, ``api_key_fingerprint`` and
        ``api_key_source`` and never the key itself.
    """
    own = model_secret_name(row.id)
    shared = provider_secret_name(row.provider_kind)
    if secret_index is None:
        secret_index = _secret_index([own, shared])

    secret = secret_index.get(own) or secret_index.get(shared)
    if secret is not None and not secret.ciphertext:
        secret = None

    return {
        "id": row.id,
        "provider_kind": row.provider_kind,
        "model_name": row.model_name,
        "display_name": shown_name(row),
        "base_url": row.base_url,
        "enabled": bool(row.enabled),
        "is_default": bool(row.is_default),
        "supports_reasoning": bool(row.supports_reasoning),
        "default_reasoning_effort": row.default_reasoning_effort,
        "supports_vision": bool(row.supports_vision),
        "tools_unreliable": bool(row.tools_unreliable),
        "last_tested_at": _iso(row.last_tested_at),
        "last_test_ok": row.last_test_ok,
        "last_test_error": row.last_test_error,
        "has_api_key": secret is not None,
        "api_key_fingerprint": secret.fingerprint if secret is not None else None,
        "api_key_source": secret.name if secret is not None else None,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def secret_to_dict(row: AgSecret) -> dict:
    """One secret row as plain JSON-safe data, without its value.

    Args:
        row: The secret row.

    Returns:
        Its name, fingerprint, a presence boolean and when it was last used.
    """
    return {
        "name": row.name,
        "fingerprint": row.fingerprint,
        "has_value": bool(row.ciphertext),
        "readable": _opens(row),
        "last_used_at": _iso(row.last_used_at),
    }


def _opens(row: AgSecret) -> bool:
    if not row.ciphertext:
        return False
    try:
        open_secret(str(row.name), str(row.ciphertext))
    except SecretUnreadable:
        return False
    return True


def conversation_to_dict(row: AgConversation, engine_kind: str | None = None) -> dict:
    """One conversation row as plain JSON-safe data.

    Args:
        row: The conversation.
        engine_kind: The engine it runs on (:func:`conversation_engine_kinds`),
            or None for a conversation that has had no engine turn.
    """
    return {
        "id": row.id,
        "user_id": row.user_id,
        "title": row.title,
        "surface": row.surface,
        "agno_session_id": row.agno_session_id,
        "engine_kind": engine_kind,
        "bot_id": row.bot_id,
        "model_id": row.model_id,
        "command_level": row.command_level,
        "approval_level": row.approval_level,
        "setting_up": bool(row.setting_up),
        "opened_on": row.opened_on,
        "kind": row.kind,
        "routine_id": row.routine_id,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def conversation_engine_kinds(conversation_ids: Sequence[int]) -> dict[int, str]:
    """The engine each of these conversations runs on; one missing has had no engine turn."""
    if not conversation_ids:
        return {}
    rows = (
        db_session.query(AgEngineSession.conversation_id, AgEngineSession.engine_kind)
        .filter(AgEngineSession.conversation_id.in_(list(conversation_ids)))
        .order_by(AgEngineSession.id.asc())
        .all()
    )
    kinds: dict[int, str] = {}
    for conversation_id, engine_kind in rows:
        kinds.setdefault(int(conversation_id), str(engine_kind))
    return kinds


def message_to_dict(row: AgMessage) -> dict:
    """One message row as plain JSON-safe data."""
    return {
        "id": row.id,
        "conversation_id": row.conversation_id,
        "role": row.role,
        "content": row.content or "",
        "tools": row.tools or [],
        "notices": row.notices or [],
        "origin": row.origin,
        "sent_mid_turn": bool(row.sent_mid_turn),
        "created_at": _iso(row.created_at),
    }


def audit_to_dict(row: AgAudit) -> dict:
    """One audit row as plain JSON-safe data."""
    return {
        "id": row.id,
        "ts": _iso(row.ts),
        "phase": row.phase,
        "tool": row.tool,
        "conversation_id": row.conversation_id,
        "run_id": row.run_id,
        "args": row.args,
        "risk_verdict": row.risk_verdict,
        "ok": row.ok,
        "response": row.response,
        "order_ids": row.order_ids or [],
    }


# ---------------------------------------------------------------------------
# Provider models
# ---------------------------------------------------------------------------


def _validate_model_config(
    provider_kind: str,
    model_name: str,
    display_name: str,
    base_url: str | None,
    default_reasoning_effort: str,
) -> str | None:
    """Check a model's fields. Returns an error message, or None when valid."""
    if provider_kind not in PROVIDER_KINDS:
        return f"Unknown provider kind '{provider_kind}'"
    if not model_name or not model_name.strip():
        return "A model name is required"
    if not display_name or not display_name.strip():
        return "A display name is required"
    if default_reasoning_effort not in REASONING_EFFORTS:
        return f"Unknown reasoning effort '{default_reasoning_effort}'"
    if provider_kind in PROVIDER_KINDS_REQUIRING_BASE_URL and not base_url:
        return f"A base URL is required for {provider_kind}"
    return None


_model_identities = threading.Lock()


def _identity_ids(provider_kind: str, model_name: str, base_url: str | None) -> Query:
    query = db_session.query(AgProviderModel.id).filter(
        AgProviderModel.provider_kind == provider_kind,
        AgProviderModel.model_name == model_name,
    )
    if base_url is None:
        return query.filter(AgProviderModel.base_url.is_(None))
    return query.filter(AgProviderModel.base_url == base_url)


def _duplicate_model_exists(
    provider_kind: str, model_name: str, base_url: str | None, exclude_id: int | None = None
) -> bool:
    """Whether another row already claims this (kind, model_name, base_url).

    Done in Python rather than left to the UNIQUE constraint because SQLite
    treats NULLs as distinct, so the constraint does not fire for the common
    case of a provider that needs no base URL.
    """
    query = _identity_ids(provider_kind, model_name, base_url)
    if exclude_id is not None:
        query = query.filter(AgProviderModel.id != exclude_id)
    return query.first() is not None


def enabled_model_id(provider_kind: str, model_name: str, base_url: str | None) -> int | None:
    """The enabled row that stores (kind, model_name, base_url), or None."""
    found = (
        _identity_ids(provider_kind, model_name, _normalize_base_url(base_url))
        .filter(AgProviderModel.enabled.is_(True))
        .first()
    )
    return int(found[0]) if found is not None else None


def _clear_other_defaults(model_id: int | None) -> None:
    """Drop ``is_default`` from every row except one. Does not commit.

    Called inside the transaction that sets the new default, so there is never a
    committed state with two defaults. ``model_id`` of None clears all of them.
    """
    query = db_session.query(AgProviderModel).filter(AgProviderModel.is_default.is_(True))
    if model_id is not None:
        query = query.filter(AgProviderModel.id != model_id)
    query.update({"is_default": False}, synchronize_session=False)


def _promote_replacement_default(excluded_id: int) -> None:
    """Hand the default to another tested, enabled API model. Does not commit.

    Called when the current default is deleted or disabled. A default must be
    tested, so an untested model is never promoted and the agent correctly falls
    back to reporting itself unconfigured until the operator tests one. An
    engine row is never promoted: it runs the trader's own CLI on their own
    plan, so it becomes the default only when the trader makes it one.
    """
    replacement = (
        db_session.query(AgProviderModel.id)
        .filter(
            AgProviderModel.id != excluded_id,
            AgProviderModel.enabled.is_(True),
            AgProviderModel.last_test_ok.is_(True),
            AgProviderModel.provider_kind != ENGINE_PROVIDER_KIND,
        )
        .order_by(AgProviderModel.id.asc())
        .first()
    )
    if replacement is None:
        return
    _clear_other_defaults(replacement[0])
    db_session.query(AgProviderModel).filter(AgProviderModel.id == replacement[0]).update(
        {"is_default": True}, synchronize_session=False
    )


def create_model(config: dict) -> tuple[dict | None, str | None]:
    """Register a model.

    The key is not part of this call. It is written once per provider through
    ``set_secret(provider_secret_name(kind), key)``, which is what lets the
    setup panel add several models of one provider from one pasted key.

    A new model is never the default: a default has to be tested first, and a
    model that has just been created has not been. ``set_default_model`` or a
    successful ``record_model_test`` promotes it.

    Two calls for one model at once add one row: the other is refused as
    already registered.

    Args:
        config: ``provider_kind``, ``model_name`` and ``display_name`` are
            required. ``base_url``, ``enabled``, ``supports_reasoning``,
            ``default_reasoning_effort``, ``supports_vision`` and
            ``tools_unreliable`` are optional.

    Returns:
        ``(payload, error)``. Exactly one of the two is not None.
    """
    try:
        provider_kind = str(config.get("provider_kind") or "").strip()
        model_name = str(config.get("model_name") or "").strip()
        display_name = str(config.get("display_name") or "").strip()
        base_url = _normalize_base_url(config.get("base_url"))
        effort = str(config.get("default_reasoning_effort") or "off").strip()

        error = _validate_model_config(provider_kind, model_name, display_name, base_url, effort)
        if error:
            return None, error

        with _model_identities:
            if _duplicate_model_exists(provider_kind, model_name, base_url):
                return None, f"{display_name} is already registered for this provider"

            row = AgProviderModel(
                provider_kind=provider_kind,
                model_name=model_name,
                display_name=display_name,
                base_url=base_url,
                enabled=bool(config.get("enabled", True)),
                is_default=False,
                supports_reasoning=bool(config.get("supports_reasoning", False)),
                default_reasoning_effort=effort,
                supports_vision=bool(config.get("supports_vision", False)),
                tools_unreliable=bool(config.get("tools_unreliable", False)),
            )
            db_session.add(row)
            db_session.commit()
        return provider_model_to_dict(row), None
    except Exception:
        db_session.rollback()
        logger.exception("Could not create agent model %s", config.get("model_name"))
        return None, "Could not register the model"


# Fields a PATCH is allowed to touch. An allowlist, not a denylist: it is the
# only thing standing between a mass-assignment and a caller setting is_default
# or last_test_ok directly, both of which have their own transactions.
#
# provider_kind and model_name are absent because they are the model's identity.
# Changing either would leave the row's test result, and the provider secret it
# resolves to, describing a different model entirely; registering the other
# model is one call and leaves an honest audit.
UPDATABLE_MODEL_FIELDS = frozenset(
    {
        "display_name",
        "base_url",
        "enabled",
        "supports_reasoning",
        "default_reasoning_effort",
        "supports_vision",
        "tools_unreliable",
    }
)


def update_model(model_id: int, changes: dict) -> tuple[dict | None, str | None]:
    """Update a registered model.

    A change of ``base_url`` invalidates the test result and any default status
    that rested on it: the credentials were tested against the old endpoint and
    say nothing about the new one.

    Disabling the current default hands the default to another tested, enabled
    model when there is one, in the same transaction.

    Args:
        model_id: The row to update.
        changes: Any subset of ``UPDATABLE_MODEL_FIELDS``.

    Returns:
        ``(payload, error)``. Exactly one of the two is not None.
    """
    try:
        row = db_session.query(AgProviderModel).filter_by(id=model_id).first()
        if row is None:
            return None, "Model not found"

        # Said rather than silently dropped. Both live outside the allowlist, so
        # a caller asking for them would otherwise get a 200 and a row that did
        # not change, which reads as success.
        if "is_default" in changes:
            return None, "Use the default action to change which model is the default"
        for identity_field in ("provider_kind", "model_name"):
            requested = changes.get(identity_field)
            if requested is not None and requested != getattr(row, identity_field):
                return None, (
                    "A model's provider and model name cannot be changed. "
                    "Register the other model instead."
                )

        base_url = row.base_url
        if "base_url" in changes:
            base_url = _normalize_base_url(changes["base_url"])
        effort = str(changes.get("default_reasoning_effort", row.default_reasoning_effort))
        display_name = str(changes.get("display_name", row.display_name) or "").strip()

        error = _validate_model_config(
            row.provider_kind, row.model_name, display_name, base_url, effort
        )
        if error:
            return None, error

        if base_url != row.base_url and _duplicate_model_exists(
            row.provider_kind, row.model_name, base_url, exclude_id=row.id
        ):
            return None, f"{display_name} is already registered at that endpoint"

        endpoint_changed = base_url != row.base_url
        was_default = bool(row.is_default)

        for field, value in changes.items():
            if field not in UPDATABLE_MODEL_FIELDS:
                continue
            if field == "base_url":
                row.base_url = base_url
            elif field == "display_name":
                row.display_name = display_name
            elif field in ("enabled", "supports_reasoning", "supports_vision", "tools_unreliable"):
                setattr(row, field, bool(value))
            else:
                setattr(row, field, value)

        if endpoint_changed:
            row.last_tested_at = None
            row.last_test_ok = None
            row.last_test_error = None

        lost_default = was_default and (endpoint_changed or not row.enabled)
        if lost_default:
            row.is_default = False
            db_session.flush()
            _promote_replacement_default(row.id)

        db_session.commit()
        db_session.expire_all()
        row = db_session.query(AgProviderModel).filter_by(id=model_id).first()
        return (provider_model_to_dict(row) if row is not None else None), None
    except Exception:
        db_session.rollback()
        logger.exception("Could not update agent model %s", model_id)
        return None, "Could not update the model"


def delete_model(model_id: int) -> tuple[bool, str | None]:
    """Remove a model, its per-model key override, its default status, and every
    bot's and chat's choice of it.

    The ``model:{id}`` secret goes with it, and the bots and chats that chose it
    go back to the default. SQLite reuses a deleted row's id when it was the
    highest one, so a secret or a choice left behind would silently become the
    key, or the model, of whichever model is registered next.

    Args:
        model_id: The row to remove.

    Returns:
        ``(ok, error)``.
    """
    try:
        row = db_session.query(AgProviderModel).filter_by(id=model_id).first()
        if row is None:
            return False, "Model not found"

        was_default = bool(row.is_default)
        db_session.query(AgSecret).filter(AgSecret.name == model_secret_name(model_id)).delete(
            synchronize_session=False
        )
        for bot_model in (AgBot, AgBuiltinBot):
            db_session.query(bot_model).filter(bot_model.model_id == model_id).update(
                {bot_model.model_id: None}, synchronize_session=False
            )
        db_session.query(AgConversation).filter(AgConversation.model_id == model_id).update(
            {AgConversation.model_id: None}, synchronize_session=False
        )
        db_session.delete(row)
        db_session.flush()
        if was_default:
            _promote_replacement_default(model_id)
        db_session.commit()
        db_session.expire_all()
        return True, None
    except Exception:
        db_session.rollback()
        logger.exception("Could not delete agent model %s", model_id)
        return False, "Could not delete the model"


def get_model(model_id: int) -> AgProviderModel | None:
    """One model row, or None.

    Args:
        model_id: The row id.

    Returns:
        The ORM row. Callers that serialize it use ``provider_model_to_dict``.
    """
    try:
        return db_session.query(AgProviderModel).filter_by(id=model_id).first()
    except Exception:
        logger.exception("Could not read agent model %s", model_id)
        return None


def get_default_model() -> AgProviderModel | None:
    """The enabled default model, or None when nothing is configured.

    The ``enabled`` filter is part of the query rather than a caller's
    responsibility: a disabled default is a contradiction the store already
    prevents, and reading it back would resolve a run onto a model the operator
    switched off. The row may be an engine row: a chat turn with no model runs
    on its engine as a turn on a picked engine row does, checked when it
    starts, and a reader that needs an API model is refused it by
    ``builder.resolve_model``.
    """
    try:
        return (
            db_session.query(AgProviderModel)
            .filter(
                AgProviderModel.is_default.is_(True),
                AgProviderModel.enabled.is_(True),
            )
            .order_by(AgProviderModel.id.asc())
            .first()
        )
    except Exception:
        logger.exception("Could not read the default agent model")
        return None


def enabled_model_names(provider_kind: str) -> list[str]:
    """The ``model_name`` of each switched-on model row of ``provider_kind``,
    oldest first; empty when the table cannot be read."""
    try:
        rows = (
            db_session.query(AgProviderModel.model_name)
            .filter(
                AgProviderModel.provider_kind == provider_kind,
                AgProviderModel.enabled.is_(True),
            )
            .order_by(AgProviderModel.id.asc())
            .all()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the agent model names")
        return []
    return [str(row.model_name or "") for row in rows]


def list_models(enabled_only: bool = False) -> list[dict]:
    """Every registered model, with its key described but not shown.

    Args:
        enabled_only: Restrict to models the operator has switched on.

    Returns:
        A list of dicts, defaults first, then oldest first.
    """
    try:
        query = db_session.query(AgProviderModel)
        if enabled_only:
            query = query.filter(AgProviderModel.enabled.is_(True))
        rows = query.order_by(AgProviderModel.is_default.desc(), AgProviderModel.id.asc()).all()

        names: list[str] = []
        for row in rows:
            names.append(model_secret_name(row.id))
            names.append(provider_secret_name(row.provider_kind))
        index = _secret_index(names)
        return [provider_model_to_dict(row, index) for row in rows]
    except Exception:
        logger.exception("Could not list agent models")
        return []


def set_default_model(model_id: int) -> tuple[bool, str | None]:
    """Make one model the default, clearing every other in the same transaction.

    Refuses an untested model. A model may be saved untested; it may not be made
    the default untested, because the default is what an unqualified request
    resolves to and a failure there surfaces mid-stream instead of at setup.
    An engine row's test is its engine's check, which says whether the program
    installed now is the one that passed the safety Test; run it again first.

    Args:
        model_id: The model to promote.

    Returns:
        ``(ok, error)``.
    """
    try:
        row = db_session.query(AgProviderModel).filter_by(id=model_id).first()
        if row is None:
            return False, "Model not found"
        if not row.enabled:
            return False, "Enable the model before making it the default"
        if not row.last_test_ok:
            return False, "Test the model's credentials before making it the default"

        _clear_other_defaults(model_id)
        db_session.query(AgProviderModel).filter(AgProviderModel.id == model_id).update(
            {"is_default": True}, synchronize_session=False
        )
        db_session.commit()
        db_session.expire_all()
        return True, None
    except Exception:
        db_session.rollback()
        logger.exception("Could not set agent model %s as the default", model_id)
        return False, "Could not set the default model"


def record_model_test(model_id: int, ok: bool, error: str | None = None) -> tuple[bool, str | None]:
    """Store the outcome of a credential test.

    On success the error is cleared, and the model takes the default when no
    model holds it: the first model an operator tests successfully is the one
    they meant to use, and leaving the platform unconfigured after a passing
    test is a dead end with no obvious next click. Promotion happens in this
    transaction, so there is never a committed state with two defaults. An
    engine row is never promoted, and an engine row that is the default is
    never replaced this way.

    On failure the provider's own message is stored verbatim, and an API model
    that was the default loses it: resolution must not send a run to
    credentials that are known not to work. An engine row keeps it. Its check
    fails for reasons outside these settings (its CLI updated itself, signed
    out, or was switched off), every turn on it runs the check again and is
    refused with the reason until it passes, and passing its safety Test again
    brings the default back without another click. Handing the default on
    would move chat apps and routines to a model the trader did not choose.

    Args:
        model_id: The model that was tested.
        ok: Whether the test call succeeded.
        error: The provider's own failure message, verbatim.

    Returns:
        ``(ok, error)`` describing the write, not the test.
    """
    try:
        row = db_session.query(AgProviderModel).filter_by(id=model_id).first()
        if row is None:
            return False, "Model not found"

        row.last_tested_at = utcnow()
        row.last_test_ok = bool(ok)
        row.last_test_error = None if ok else (error or "The provider rejected the request")

        if ok:
            if row.enabled and row.provider_kind != ENGINE_PROVIDER_KIND:
                has_default = (
                    db_session.query(AgProviderModel.id)
                    .filter(
                        AgProviderModel.is_default.is_(True),
                        AgProviderModel.enabled.is_(True),
                        AgProviderModel.id != model_id,
                    )
                    .first()
                    is not None
                )
                if not has_default:
                    _clear_other_defaults(model_id)
                    row.is_default = True
        elif row.is_default and row.provider_kind != ENGINE_PROVIDER_KIND:
            row.is_default = False
            db_session.flush()
            _promote_replacement_default(model_id)

        db_session.commit()
        db_session.expire_all()
        return True, None
    except Exception:
        db_session.rollback()
        logger.exception("Could not record the test result for agent model %s", model_id)
        return False, "Could not record the test result"


def is_configured() -> bool:
    """Whether ``/agent`` has a usable model, which is what the setup gate asks.

    True only for an enabled API-model default whose last credential test
    passed. Every chat route returns 409 while this is False, so the frontend
    is not the only thing enforcing it; the Agent chat also accepts a ready
    engine row (:func:`ready_engine_fingerprints`), and while an engine row is
    the default, a turn that names an API model.
    """
    try:
        return (
            db_session.query(AgProviderModel.id)
            .filter(
                AgProviderModel.is_default.is_(True),
                AgProviderModel.enabled.is_(True),
                AgProviderModel.last_test_ok.is_(True),
                AgProviderModel.provider_kind != ENGINE_PROVIDER_KIND,
            )
            .first()
            is not None
        )
    except Exception:
        logger.exception("Could not read the agent configuration state")
        return False


def ready_engine_fingerprints() -> dict[str, str | None]:
    """Each engine an enabled row that passed its last check runs on, while the
    engine is still on and saved as having passed its safety Test, with the
    fingerprint of the program that passed it.

    The Agent chat can answer on one of them whose program is still that one.
    An engine answers only in the Agent chat, so these open that gate and no
    other surface's. Empty when none is ready or the tables cannot be read.
    """
    try:
        model_names = (
            db_session.query(AgProviderModel.model_name)
            .filter(
                AgProviderModel.provider_kind == ENGINE_PROVIDER_KIND,
                AgProviderModel.enabled.is_(True),
                AgProviderModel.last_test_ok.is_(True),
            )
            .all()
        )
        kinds = {str(name).partition("/")[0] for (name,) in model_names}
        if not kinds:
            return {}
        usable = (
            db_session.query(AgEngine.kind, AgEngine.confined_fingerprint)
            .filter(
                AgEngine.kind.in_(sorted(kinds)),
                AgEngine.enabled.is_(True),
                AgEngine.confinement == "confined",
            )
            .all()
        )
        return {str(kind): fingerprint or None for kind, fingerprint in usable}
    except Exception:
        logger.exception("Could not read the agent engine models")
        return {}


# ---------------------------------------------------------------------------
# Secrets
# ---------------------------------------------------------------------------


#: Shown when a key cannot be saved because its key store did not answer.
VAULT_DOWN = (
    "OpenAlgo can't reach the place it keeps the agent's key right now, so "
    "nothing was saved. Try again in a moment."
)


class _VaultHolder:
    """This database's vault, built on first use."""

    lock = real_threading.Lock()
    vault: agent_vault.Vault | None = None


def vault() -> agent_vault.Vault:
    """The vault that seals this database's secrets."""
    with _VaultHolder.lock:
        if _VaultHolder.vault is None:
            _VaultHolder.vault = agent_vault.Vault(
                agent_vault.folder_for(engine.url), agent_vault.default_os_store()
            )
        return _VaultHolder.vault


def seal_secret(name: str, value: str) -> str:
    """Seal one value for the ``ciphertext`` column.

    Args:
        name: The secret's name.
        value: The plaintext.

    Returns:
        The sealed text.

    Raises:
        VaultUnavailable: The key store did not answer.
    """
    return vault().seal(name, value)


def open_secret(name: str, stored: str) -> str:
    """Open one stored value, whether sealed or written by an older release.

    Never returns the stored text itself: a value that does not open raises.

    Args:
        name: The secret's name.
        stored: The ``ciphertext`` column.

    Returns:
        The plaintext.

    Raises:
        SecretUnreadable: It does not open on this install.
    """
    if agent_vault.is_sealed(stored):
        return vault().open(name, stored)
    plain = decrypt_token(stored)
    if not plain:
        raise SecretUnreadable(name, "other_key")
    return plain


def same_secret(name: str, stored: str | None, value: str) -> bool:
    """Whether a row already holds ``value``, sealed under the current key.

    Sealing is not deterministic, so the stored text never equals a fresh seal
    of the same value; comparing plaintext is what lets an unchanged settings
    page write nothing. That matters: ``openalgo.db`` is shared with every
    module and the websocket proxy, and needless writes there have produced
    "database is locked" at startup.

    Args:
        name: The secret's name.
        stored: The row's ``ciphertext``, or None when there is no row.
        value: The plaintext about to be saved.

    Returns:
        True when nothing needs writing.
    """
    if not stored:
        return False
    try:
        return open_secret(name, stored) == value and vault().is_current(stored)
    except SecretUnreadable:
        return False


class _Unreadable:
    """Secrets already reported as unreadable, so the log names each once an hour."""

    seen = LockedTTLCache(maxsize=256, ttl=3600)


def _note_unreadable(error: SecretUnreadable) -> None:
    marker = (error.name, error.reason)
    with _Unreadable.seen.lock:
        if marker in _Unreadable.seen:
            return
        _Unreadable.seen[marker] = True
    logger.warning("Agent secret %s does not open on this install (%s)", error.name, error.reason)


def set_secret(name: str, value: str) -> tuple[bool, str | None]:
    """Store or replace one secret, writing nothing when it has not changed.

    Nothing is written when the key store does not answer: a key made now would
    orphan every value sealed under the one it could not reach.

    Args:
        name: ``provider:{kind}`` or ``model:{id}``.
        value: The plaintext secret. Empty is rejected; use ``delete_secret``.

    Returns:
        ``(ok, error)``.
    """
    if not name:
        return False, "A secret name is required"
    if not value:
        return False, "A secret value is required"

    try:
        row = db_session.query(AgSecret).filter_by(name=name).first()
        if row is not None and same_secret(name, row.ciphertext, value):
            logger.debug("Agent secret %s unchanged, skipping write", name)
            return True, None

        ciphertext = seal_secret(name, value)

        if row is None:
            row = AgSecret(name=name, ciphertext=ciphertext, fingerprint=fingerprint(value))
            db_session.add(row)
        else:
            row.ciphertext = ciphertext
            row.fingerprint = fingerprint(value)
            # A replaced key has never been used, and carrying the old timestamp
            # forward would claim it had.
            row.last_used_at = None

        db_session.commit()
        hold_secrets_for_masking()
        return True, None
    except VaultUnavailable as exc:
        db_session.rollback()
        logger.error("Could not seal agent secret %s: %s did not answer", name, exc.where)
        return False, VAULT_DOWN
    except Exception as exc:
        db_session.rollback()
        # logger.error and no traceback: this is the credential-set path the
        # build contract carves out. The exception's own message is the vector
        # that matters, not the frame locals - a stdlib traceback never prints
        # a local, but it does print str(exc), and an unlabelled key inside one
        # is not matched by utils.logging's redaction patterns, which all key
        # off a "token=" / "secret:" style label. So the name and the exception
        # type go to the log and the message does not.
        logger.error("Could not store agent secret %s: %s", name, type(exc).__name__)
        return False, "Could not store the secret"


def read_secret(name: str) -> str | None:
    """The plaintext of one secret, None when it is not set.

    A read, not a use: nothing is written here. Call ``mark_secret_used`` when a
    key is actually handed to a provider.

    Args:
        name: ``provider:{kind}`` or ``model:{id}``.

    Returns:
        The plaintext, or None.

    Raises:
        SecretUnreadable: It is saved and does not open on this install.
    """
    try:
        row = db_session.query(AgSecret).filter_by(name=name).first()
        stored = row.ciphertext if row is not None else None
    except Exception as exc:
        # Same carve-out as set_secret: nothing derived from the exception
        # beyond its class name is written, because str(exc) can quote a value.
        logger.error("Could not read agent secret %s: %s", name, type(exc).__name__)
        return None
    if not stored:
        return None
    try:
        return open_secret(name, stored)
    except SecretUnreadable as exc:
        _note_unreadable(exc)
        raise


def get_secret(name: str) -> str | None:
    """The plaintext of one secret, None when it is not set or does not open.

    Args:
        name: The secret name.

    Returns:
        The plaintext, or None.
    """
    try:
        return read_secret(name)
    except SecretUnreadable:
        return None


def secret_state(name: str) -> str:
    """Whether a secret is ``missing``, ``set``, or saved but ``unreadable`` here.

    Args:
        name: The secret name.

    Returns:
        One of the three words.
    """
    try:
        return "set" if read_secret(name) else "missing"
    except SecretUnreadable:
        return "unreadable"


def has_secret(name: str) -> bool:
    """Whether a secret is stored under ``name``, without decrypting it.

    Args:
        name: The secret name.

    Returns:
        True when a row exists.
    """
    try:
        return db_session.query(AgSecret.id).filter_by(name=name).first() is not None
    except Exception:
        logger.exception("Could not check for agent secret %s", name)
        return False


def resolve_api_key(model_id: int, provider_kind: str) -> tuple[str | None, str | None]:
    """The key a model should use, and which stored secret it came from.

    ``model:{id}`` wins when present, so two accounts with the same provider are
    expressible; ``provider:{kind}`` is the fallback, which is what lets a fourth
    GPT model reuse the OpenAI key already pasted once. Neither being present is
    a legitimate answer for ``ollama``, which needs no key at all, so the caller
    decides whether None is an error.

    Args:
        model_id: The ``ag_provider_model`` row id.
        provider_kind: That row's provider kind.

    Returns:
        ``(api_key, secret_name)``, both None when nothing is stored.

    Raises:
        SecretUnreadable: The key that would be used does not open on this
            install. The other one is not tried: it may be another account.
    """
    own = model_secret_name(model_id)
    key = read_secret(own)
    if key:
        return key, own

    shared = provider_secret_name(provider_kind)
    key = read_secret(shared)
    if key:
        return key, shared

    return None, None


def get_api_key_for_model(model_id: int, provider_kind: str) -> str | None:
    """The key a model should use, without saying where it came from.

    Args:
        model_id: The ``ag_provider_model`` row id.
        provider_kind: That row's provider kind.

    Returns:
        The plaintext key, or None when none is stored.

    Raises:
        SecretUnreadable: See :func:`resolve_api_key`.
    """
    return resolve_api_key(model_id, provider_kind)[0]


def mark_secret_used(name: str) -> bool:
    """Record that a secret was handed to a provider.

    Separate from ``get_secret`` so a read stays a read. This is one write per
    agent run rather than one per lookup, and a failure is not worth failing the
    run over.

    Args:
        name: The secret that was used.

    Returns:
        True when the row was touched.
    """
    try:
        updated = (
            db_session.query(AgSecret)
            .filter(AgSecret.name == name)
            .update({"last_used_at": utcnow()}, synchronize_session=False)
        )
        db_session.commit()
        return bool(updated)
    except Exception:
        db_session.rollback()
        logger.exception("Could not mark agent secret %s as used", name)
        return False


def delete_secret(name: str) -> bool:
    """Remove one secret.

    Args:
        name: ``provider:{kind}`` or ``model:{id}``.

    Returns:
        True when a row was removed.
    """
    try:
        deleted = (
            db_session.query(AgSecret)
            .filter(AgSecret.name == name)
            .delete(synchronize_session=False)
        )
        db_session.commit()
        hold_secrets_for_masking()
        return bool(deleted)
    except Exception:
        db_session.rollback()
        logger.exception("Could not delete agent secret %s", name)
        return False


def reseal_secrets() -> tuple[int, int]:
    """Seal under this install's key every saved secret an older release wrote.

    A row that does not open is left as it is, so nothing is lost and the
    trader can still enter it again. Nothing is read from the key store when
    every row is already sealed.

    Returns:
        ``(resealed, unreadable)``.

    Raises:
        VaultUnavailable: The key store did not answer; nothing was changed.
    """
    rows = (
        db_session.query(AgSecret)
        .filter(~AgSecret.ciphertext.startswith(agent_vault.PREFIX, autoescape=True))
        .all()
    )
    resealed = unreadable = 0
    try:
        for row in rows:
            try:
                plain = open_secret(row.name, row.ciphertext)
            except SecretUnreadable as exc:
                _note_unreadable(exc)
                unreadable += 1
                continue
            row.ciphertext = seal_secret(row.name, plain)
            resealed += 1
        if resealed:
            db_session.commit()
            logger.info(
                "Agent DB: sealed %d saved agent keys under a key kept in %s",
                resealed,
                vault().describe(),
            )
    except VaultUnavailable:
        db_session.rollback()
        raise
    return resealed, unreadable


def hold_secrets_for_masking() -> int:
    """Hand every saved value that opens to the mask on tool results and logs.

    Never raises: a mask that could not be refreshed keeps the values it had.

    Returns:
        How many values are held.
    """
    try:
        rows = db_session.query(AgSecret.name, AgSecret.ciphertext).all()
    except Exception as exc:
        logger.error("Could not list agent secrets to mask: %s", type(exc).__name__)
        return 0
    values: list[str] = []
    for name, stored in rows:
        if not stored:
            continue
        try:
            values.append(open_secret(name, stored))
        except SecretUnreadable:
            continue
    agent_vault.hold_for_masking(values)
    return len(values)


def describe_secrets(names: list[str]) -> dict[str, dict]:
    """The saved ones of ``names``, each as :func:`secret_to_dict` describes it.

    Returns:
        ``{name: description}``; empty when they could not be read.
    """
    try:
        return {name: secret_to_dict(row) for name, row in _secret_index(names).items()}
    except Exception:
        logger.exception("Could not describe agent secrets")
        return {}


def list_secrets() -> list[dict]:
    """Every stored secret, described and never shown.

    Returns:
        A list of dicts carrying the name, fingerprint and presence flag.
    """
    try:
        rows = db_session.query(AgSecret).order_by(AgSecret.name.asc()).all()
        return [secret_to_dict(row) for row in rows]
    except Exception:
        logger.exception("Could not list agent secrets")
        return []


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------


def get_setting(key: str, default: str | None = None) -> str | None:
    """One setting's value.

    Args:
        key: The setting key, from the ``SETTING_*`` constants.
        default: Returned when the key has never been written.

    Returns:
        The stored Text value, or ``default``.
    """
    cached = _settings_cache.get(key, MISSING)
    if cached is not MISSING:
        return default if cached is None else cached

    # Read before the query, so a write that commits while this read is in
    # flight is not overwritten in the cache by the value read here.
    generation = _settings_cache.generation
    try:
        row = db_session.query(AgSetting).filter_by(key=key).first()
        value = row.value if row is not None else None
        _settings_cache.fill(key, value, generation)
        return default if value is None else value
    except Exception:
        logger.exception("Could not read agent setting %s", key)
        return default


def set_setting(key: str, value: str | None) -> bool:
    """Write one setting, writing nothing when it already holds that value.

    The no-op skip is the same lesson as ``set_secret``: openalgo.db is shared,
    and a settings page that rewrites every key on every save turns an idle
    action into write-lock contention.

    Args:
        key: The setting key.
        value: The Text value, or None to store an empty setting.

    Returns:
        True when the setting now holds ``value``.
    """
    if not key:
        return False
    try:
        text_value = None if value is None else str(value)
        generation = _settings_cache.generation
        row = db_session.query(AgSetting).filter_by(key=key).first()
        if row is not None and row.value == text_value:
            _settings_cache.fill(key, text_value, generation)
            logger.debug("Agent setting %s unchanged, skipping write", key)
            return True

        if row is None:
            db_session.add(AgSetting(key=key, value=text_value))
        else:
            row.value = text_value

        db_session.commit()
        # Invalidate first, so a read that loaded the old value before this
        # commit cannot store it over the new one, then write through.
        _settings_cache.invalidate(key)
        _settings_cache[key] = text_value
        return True
    except Exception:
        db_session.rollback()
        _settings_cache.pop(key, None)
        logger.exception("Could not write agent setting %s", key)
        return False


def setting_once(key: str, value: str) -> str | None:
    """The setting's stored value, first writing ``value`` only when the key has no
    row. A stored value is never changed: of two processes writing at once, the
    first write is what both read back. Runs in a session of its own, closed before
    it returns, so a caller on any thread is left with no transaction open.

    Returns:
        The stored value, or None when it could not be read or written.
    """
    try:
        with Session(engine) as session:
            row = session.get(AgSetting, key)
            if row is None:
                session.add(AgSetting(key=key, value=value))
                try:
                    session.commit()
                except IntegrityError:
                    session.rollback()
                row = session.get(AgSetting, key)
            stored = row.value if row is not None else None
    except SQLAlchemyError:
        logger.exception("Could not keep agent setting %s", key)
        return None
    _settings_cache.invalidate(key)
    return stored or None


def forget_cached_settings(keys: Iterable[str]) -> None:
    """Drop ``keys`` from the settings cache after a transaction wrote their rows itself."""
    for key in keys:
        _settings_cache.invalidate(key)


def get_bool_setting(key: str, default: bool = False) -> bool:
    """One setting read as a boolean.

    Anything other than the stored true spellings is False, so a corrupted or
    hand-edited value fails closed. That matters for
    ``SETTING_TRADING_ENABLED``: an unreadable value must not enable trading.

    Args:
        key: The setting key.
        default: Returned when the key has never been written.

    Returns:
        The boolean value.
    """
    raw = get_setting(key)
    if raw is None:
        return default
    return raw.strip().lower() in ("true", "1", "yes", "on")


def set_bool_setting(key: str, value: bool) -> bool:
    """Write one setting as a boolean.

    Args:
        key: The setting key.
        value: The boolean to store, as 'true' or 'false'.

    Returns:
        True when the setting now holds ``value``.
    """
    return set_setting(key, "true" if value else "false")


def get_all_settings() -> dict[str, str | None]:
    """Every stored setting as a plain dict.

    Returns:
        A key -> value map. Keys that have never been written are absent.
    """
    try:
        rows = db_session.query(AgSetting).all()
        return {row.key: row.value for row in rows}
    except Exception:
        logger.exception("Could not read the agent settings")
        return {}


def delete_setting(key: str) -> bool:
    """Remove one setting, so the code default applies again.

    Args:
        key: The setting key.

    Returns:
        True when a row was removed.
    """
    try:
        deleted = (
            db_session.query(AgSetting)
            .filter(AgSetting.key == key)
            .delete(synchronize_session=False)
        )
        db_session.commit()
        _settings_cache.pop(key, None)
        return bool(deleted)
    except Exception:
        db_session.rollback()
        _settings_cache.pop(key, None)
        logger.exception("Could not delete agent setting %s", key)
        return False


def clear_agent_cache() -> None:
    """Drop the settings cache. Called on logout and on session teardown."""
    _settings_cache.clear()


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------


def create_conversation(
    user_id: str,
    title: str | None = None,
    surface: str = "chat",
    agno_session_id: str | None = None,
    bot_id: int | None = None,
    model_id: int | None = None,
    setting_up: bool = False,
    kind: str | None = None,
    routine_id: int | None = None,
) -> tuple[dict | None, str | None]:
    """Open a conversation on one surface.

    A conversation opened from the chart surface is the built-in bot's chat,
    stored as ``chat`` and opened on :data:`OPENED_ON_TRADING`, so it is listed,
    continued and remembered as every other chat of that bot is.

    Args:
        user_id: The session username.
        title: Optional title. The UI derives one from the first message when
            this is None.
        surface: ``chat``, ``chart`` or ``voice``.
        agno_session_id: The agno session this conversation is joined to, when
            it is already known.
        bot_id: The bot it belongs to, None for the built-in one.
        model_id: Its own model, None to follow its bot's.
        setting_up: Opened by a pick on its bot's setup card.
        kind: ``main``, ``results`` or ``run`` (:data:`CONVERSATION_KINDS`); None for
            a chat a person works in.
        routine_id: The routine of a ``results`` or ``run`` chat.

    Returns:
        ``(payload, error)``. Exactly one of the two is not None.
    """
    if surface not in SURFACES:
        return None, f"Unknown surface '{surface}'"
    if kind is not None and kind not in CONVERSATION_KINDS:
        raise ValueError(f"Unknown conversation kind {kind!r}")
    if surface == "chart" and bot_id is not None:
        return None, "A chat opened beside the chart belongs to the built-in bot"
    if surface == "chart" and kind is not None:
        return None, "A routine's chat is never opened beside the chart"
    trading = surface == "chart"
    try:
        row = AgConversation(
            user_id=user_id,
            title=(title or None),
            surface="chat" if trading else surface,
            agno_session_id=agno_session_id,
            bot_id=bot_id,
            model_id=model_id,
            setting_up=setting_up,
            opened_on=OPENED_ON_TRADING if trading else None,
            kind=kind,
            routine_id=routine_id,
        )
        db_session.add(row)
        db_session.commit()
        return conversation_to_dict(row), None
    except Exception:
        db_session.rollback()
        logger.exception("Could not create an agent conversation for %s", user_id)
        return None, "Could not create the conversation"


def get_conversation(conversation_id: int, user_id: str) -> AgConversation | None:
    """One conversation, scoped to its owner.

    The ``user_id`` filter is in the signature rather than left to callers so
    that no call site can forget it.

    Args:
        conversation_id: The row id.
        user_id: The session username.

    Returns:
        The ORM row, or None.
    """
    try:
        return (
            db_session.query(AgConversation).filter_by(id=conversation_id, user_id=user_id).first()
        )
    except Exception:
        logger.exception("Could not read agent conversation %s", conversation_id)
        return None


@dataclass(frozen=True)
class OfBot:
    """Conversations of one bot: ``bot_id`` None is the built-in bot."""

    bot_id: int | None


def chat_models_newest_first(user_id: str) -> list[int]:
    """The models a user's conversations run on as their own, the newest opened first, each once.

    Ordered by when each was opened, which a later message does not change.
    """
    try:
        rows = (
            db_session.query(AgConversation.model_id)
            .filter(AgConversation.user_id == user_id, AgConversation.model_id.isnot(None))
            .order_by(AgConversation.created_at.desc(), AgConversation.id.desc())
            .limit(50)
            .all()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the models of agent conversations")
        return []
    return list(dict.fromkeys(int(model_id) for (model_id,) in rows))


def list_conversations(
    user_id: str,
    surface: str | Sequence[str] | None = None,
    limit: int = 100,
    of_bot: OfBot | None = None,
    opened_on: str | None = None,
) -> list[dict]:
    """A user's conversations, most recently updated first, a routine run's own chats left out.

    A run's chat is opened from its report's See run and from its routine's card.

    Args:
        user_id: The session username.
        surface: Restrict to one surface, or to several. A page that serves more
            than one passes them all: `/agent` answers both typed and spoken
            questions into the same thread list, and listing only `chat` there
            hid every spoken session an operator had ever had.
        limit: Maximum rows to return.
        of_bot: Restrict to one bot's conversations; None lists every bot's.
        opened_on: Restrict to the chats opened there, one of :data:`OPENED_ON`.

    Returns:
        A list of conversation dicts.
    """
    try:
        query = db_session.query(AgConversation).filter(
            AgConversation.user_id == user_id,
            or_(AgConversation.kind.is_(None), AgConversation.kind != "run"),
        )
        if isinstance(surface, str):
            query = query.filter(AgConversation.surface == surface)
        elif surface:
            query = query.filter(AgConversation.surface.in_(list(surface)))
        if of_bot is not None:
            query = query.filter(
                AgConversation.bot_id.is_(None)
                if of_bot.bot_id is None
                else AgConversation.bot_id == of_bot.bot_id
            )
        if opened_on is not None:
            query = query.filter(AgConversation.opened_on == opened_on)
        rows = (
            query.order_by(AgConversation.updated_at.desc(), AgConversation.id.desc())
            .limit(limit)
            .all()
        )
        kinds = conversation_engine_kinds([row.id for row in rows])
        return [conversation_to_dict(row, kinds.get(row.id)) for row in rows]
    except Exception:
        logger.exception("Could not list agent conversations for %s", user_id)
        return []


#: Fewer characters than this search nothing: one letter is in every message.
SEARCH_MIN_CHARS = 2
#: Longer than this is a paste, not something to find.
SEARCH_MAX_CHARS = 200
SEARCH_LIMIT = 40
SEARCH_MAX_LIMIT = 100
#: How much of a message a search result shows around its match, in characters.
SNIPPET_BEFORE = 60
SNIPPET_AFTER = 90
ELLIPSIS = "..."


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text)


def message_snippet(content: str, needle: str) -> tuple[str, int, int]:
    """A line of ``content`` around ``needle``: the text, and where the match is in it.

    Whitespace runs read as one space, and an ellipsis marks text cut at
    either end. A match the database found that this cannot (its case rules
    differ) shows the message's start with no match marked.

    Returns:
        ``(snippet, match_start, match_length)`` with the match as offsets into
        the snippet.
    """
    found = re.search(re.escape(needle), content, re.IGNORECASE)
    if found is None:
        head = _squash(content[: SNIPPET_BEFORE + SNIPPET_AFTER]).strip()
        cut = len(content) > SNIPPET_BEFORE + SNIPPET_AFTER
        return head + (ELLIPSIS if cut else ""), 0, 0
    begin = max(found.start() - SNIPPET_BEFORE, 0)
    end = min(found.end() + SNIPPET_AFTER, len(content))
    before = (ELLIPSIS if begin > 0 else "") + _squash(content[begin : found.start()]).lstrip()
    match = _squash(found.group(0))
    after = _squash(content[found.end() : end]).rstrip() + (ELLIPSIS if end < len(content) else "")
    return before + match + after, len(before), len(match)


def search_messages(
    user_id: str,
    query: str,
    surface: str | Sequence[str] | None = None,
    limit: int = SEARCH_LIMIT,
) -> list[dict]:
    """Questions and answers in a user's chats that contain ``query``, newest first.

    A substring match that ignores case, over every chat the user has, as
    :func:`list_conversations` scopes them. Tool calls and summaries are not
    searched.

    Args:
        user_id: The session username.
        query: The text to find; under :data:`SEARCH_MIN_CHARS` finds nothing.
        surface: As for :func:`list_conversations`.
        limit: Maximum hits.

    Returns:
        One dict per message: ``conversation_id``, ``message_id``, ``role``,
        ``created_at``, ``snippet``, ``match_start``, ``match_length``, and the
        chat's ``title``, ``bot_id`` and ``surface``.
    """
    needle = query.strip()[:SEARCH_MAX_CHARS]
    if len(needle) < SEARCH_MIN_CHARS:
        return []
    try:
        rows = db_session.query(AgMessage, AgConversation).join(
            AgConversation, AgMessage.conversation_id == AgConversation.id
        )
        rows = rows.filter(
            AgConversation.user_id == user_id,
            AgMessage.role.in_(("user", "assistant")),
            AgMessage.content.ilike(f"%{_escape_like(needle)}%", escape="\\"),
        )
        if isinstance(surface, str):
            rows = rows.filter(AgConversation.surface == surface)
        elif surface:
            rows = rows.filter(AgConversation.surface.in_(list(surface)))
        found = rows.order_by(AgMessage.created_at.desc(), AgMessage.id.desc()).limit(limit).all()
    except Exception:
        logger.exception("Could not search the agent conversations of %s", user_id)
        return []
    hits = []
    for message, conversation in found:
        snippet, start, length = message_snippet(message.content or "", needle)
        hits.append(
            {
                "conversation_id": conversation.id,
                "message_id": message.id,
                "role": message.role,
                "created_at": _iso(message.created_at),
                "snippet": snippet,
                "match_start": start,
                "match_length": length,
                "title": conversation.title,
                "bot_id": conversation.bot_id,
                "surface": conversation.surface,
            }
        )
    return hits


NOTICE_ROWS = 200


def messages_after(conversation_id: int, after_id: int | None) -> list[dict] | None:
    """A conversation's questions and answers after message ``after_id``, oldest first.

    At most :data:`NOTICE_ROWS`, the newest ones. Not owner-scoped: the caller
    already resolved the conversation through an owner-scoped read.

    Returns:
        One dict per message: ``id``, ``role`` and ``content``; None when unreadable.
    """
    try:
        rows = db_session.query(AgMessage.id, AgMessage.role, AgMessage.content).filter(
            AgMessage.conversation_id == conversation_id,
            AgMessage.role.in_(("user", "assistant")),
        )
        if after_id is not None:
            rows = rows.filter(AgMessage.id > after_id)
        found = rows.order_by(AgMessage.id.desc()).limit(NOTICE_ROWS).all()
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the messages of agent conversation %s", conversation_id)
        return None
    return [
        {"id": message_id, "role": role, "content": content or ""}
        for message_id, role, content in reversed(found)
    ]


def set_noticed_through(conversation_id: int, message_id: int) -> bool:
    """Record the last message a noticing pass read, leaving the chat's place in the list."""
    try:
        updated = (
            db_session.query(AgConversation)
            .filter(AgConversation.id == conversation_id)
            .update(
                {
                    AgConversation.noticed_through: message_id,
                    AgConversation.updated_at: AgConversation.updated_at,
                },
                synchronize_session=False,
            )
        )
        db_session.commit()
        return bool(updated)
    except Exception:
        db_session.rollback()
        logger.exception("Could not mark agent conversation %s as noticed", conversation_id)
        return False


RECALL_ROWS = 300
RECALL_WORDS = 8


def recall_messages(
    user_id: str,
    bot_id: int | None,
    words: Sequence[str],
    *,
    leave_out: int | None = None,
    limit: int = RECALL_ROWS,
) -> list[dict] | None:
    """Questions and answers in the user's chats with one bot that contain any of ``words``.

    Newest first, ignoring case, from the chat surface's conversations with
    ``bot_id`` (None: the built-in bot). Tool calls and summaries are not read.

    Args:
        leave_out: A conversation to skip, the one asking.

    Returns:
        One dict per message: ``conversation_id``, ``message_id``, ``role``,
        ``created_at``, ``content`` and the chat's ``title``; None when unreadable.
    """
    words = [word for word in words if word][:RECALL_WORDS]
    if not words:
        return []
    try:
        rows = db_session.query(AgMessage, AgConversation).join(
            AgConversation, AgMessage.conversation_id == AgConversation.id
        )
        rows = rows.filter(
            AgConversation.user_id == user_id,
            AgConversation.surface == "chat",
            AgConversation.bot_id.is_(None) if bot_id is None else AgConversation.bot_id == bot_id,
            AgMessage.role.in_(("user", "assistant")),
            or_(*(AgMessage.content.ilike(f"%{_escape_like(w)}%", escape="\\") for w in words)),
        )
        if leave_out is not None:
            rows = rows.filter(AgConversation.id != leave_out)
        found = rows.order_by(AgMessage.created_at.desc(), AgMessage.id.desc()).limit(limit).all()
    except Exception:
        db_session.rollback()
        logger.exception("Could not search the past chats of agent bot %s", bot_id)
        return None
    return [
        {
            "conversation_id": conversation.id,
            "message_id": message.id,
            "role": message.role,
            "created_at": _iso(message.created_at),
            "content": message.content or "",
            "title": conversation.title,
        }
        for message, conversation in found
    ]


def update_conversation(
    conversation_id: int,
    user_id: str,
    title: str | None = None,
    agno_session_id: str | None = None,
) -> tuple[dict | None, str | None]:
    """Rename a conversation, or bind it to its agno session.

    Both arguments are optional and None means "leave it alone", so a rename
    cannot accidentally clear the session binding that a paused confirmation
    depends on.

    Args:
        conversation_id: The row id.
        user_id: The session username.
        title: The new title, or None to leave it.
        agno_session_id: The agno session id, or None to leave it.

    Returns:
        ``(payload, error)``. Exactly one of the two is not None.
    """
    try:
        row = get_conversation(conversation_id, user_id)
        if row is None:
            return None, "Conversation not found"
        if title is not None:
            row.title = title
        if agno_session_id is not None:
            row.agno_session_id = agno_session_id
        row.updated_at = utcnow()
        db_session.commit()
        return conversation_to_dict(row, conversation_engine_kinds([row.id]).get(row.id)), None
    except Exception:
        db_session.rollback()
        logger.exception("Could not update agent conversation %s", conversation_id)
        return None, "Could not update the conversation"


def set_conversation_model(
    conversation_id: int, user_id: str, model_id: int | None
) -> tuple[dict | None, str | None]:
    """Move a conversation to ``model_id``, or back to its bot's model with None.

    Returns:
        ``(payload, error)``. Exactly one of the two is not None.
    """
    try:
        row = get_conversation(conversation_id, user_id)
        if row is None:
            return None, "Conversation not found"
        row.model_id = model_id
        db_session.commit()
        return conversation_to_dict(row, conversation_engine_kinds([row.id]).get(row.id)), None
    except Exception:
        db_session.rollback()
        logger.exception("Could not set the model of agent conversation %s", conversation_id)
        return None, "Could not change the conversation's model"


BOT_NOT_FOUND = "Bot not found"
BOT_FIELDS = (
    "name",
    "description",
    "instructions",
    "color",
    "face_color",
    "shape",
    "model_id",
    "reasoning_effort",
    "toolkits",
    "connectors",
    "skills",
    "may_trade",
    "paper",
    "archived",
    "automations_on",
    "position",
)


#: What only a bot the trader made has: the built-in bot is never archived or moved.
OWN_BOT_FIELDS = ("archived", "position")
BUILTIN_BOT_FIELDS = tuple(field for field in BOT_FIELDS if field not in OWN_BOT_FIELDS)
#: ``bot_id`` of the built-in bot where a table keys bots by a whole number (memory,
#: learned skills, a bot's history); every other table names it with null.
BUILTIN_BOT_KEY = 0
BUILTIN_BOT_ROW = 1
BUILTIN_BOT_NAME = "OpenAlgo"
#: The built-in bot's look on a new install, on an upgrade, and after Reset look.
BUILTIN_BOT_LOOK: Mapping[str, str | None] = {
    "color": "green",
    "face_color": None,
    "shape": "hexagon",
}
BUILTIN_BOT_MADE = "made"
BUILTIN_BOT_LOOK_GIVEN = "look"
BUILTIN_BOT_STAYS = (
    "The built-in bot answers every chat without a bot of its own, so it cannot be "
    "archived or deleted."
)


def bot_key(bot_id: int | None) -> int:
    """The whole number a bot is keyed by in memory, learned skills and history."""
    return int(bot_id) if bot_id else BUILTIN_BOT_KEY


def bot_to_dict(row: AgBot | AgBuiltinBot) -> dict:
    """One bot row as plain JSON-safe data; the built-in bot's has id null."""
    own = isinstance(row, AgBot)
    return {
        "id": row.id if own else None,
        **{field: getattr(row, field) for field in BUILTIN_BOT_FIELDS},
        "archived": bool(row.archived) if own else False,
        "position": row.position if own else 0,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def _kept_switch(raw: str | None, default: bool) -> bool:
    return default if raw is None else raw.strip().lower() in ("true", "1", "yes", "on")


def builtin_bot_values(kept: Mapping[str, str | None]) -> dict[str, Any]:
    """The built-in bot's first row, from the settings ``kept`` before it had one.

    Its name, skills and "Automations on" are the trader's; the rest is how it
    ran without a row: the default model with every tool and connector, trading
    as the request and the operator's switch allow, never on paper. Its look is
    :data:`BUILTIN_BOT_LOOK`.
    """
    name = (kept.get(SETTING_BUILTIN_BOT_NAME) or "").strip()[:80]
    return {
        "name": name or BUILTIN_BOT_NAME,
        "description": None,
        "instructions": None,
        **BUILTIN_BOT_LOOK,
        "model_id": None,
        "reasoning_effort": None,
        "toolkits": None,
        "connectors": None,
        "skills": sorted(set(_json_names(kept.get(SETTING_BUILTIN_BOT_SKILLS)))),
        "may_trade": True,
        "paper": False,
        "automations_on": _kept_switch(kept.get(SETTING_BUILTIN_BOT_AUTOMATIONS), True),
    }


def kept_builtin_settings() -> dict[str, str | None]:
    """The settings the built-in bot was kept in before it had a row, read past the cache.

    Raises:
        SQLAlchemyError: The read failed.
    """
    keys = (SETTING_BUILTIN_BOT_NAME, SETTING_BUILTIN_BOT_SKILLS, SETTING_BUILTIN_BOT_AUTOMATIONS)
    rows = db_session.query(AgSetting.key, AgSetting.value).filter(AgSetting.key.in_(keys))
    return {str(key): value for key, value in rows.all()}


def settle_builtin_bot() -> str | None:
    """Make the built-in bot's row when there is none, or give a row with no look its look.

    The app's start and ``upgrade/migrate_agent_builtin_bot.py`` both call this,
    in either order. A field the trader set is never changed: the look is
    written only where colour and shape are both still empty, and two callers
    racing to make the row are settled by its primary key.

    Returns:
        :data:`BUILTIN_BOT_MADE`, :data:`BUILTIN_BOT_LOOK_GIVEN`, or None when
        there was nothing to do.

    Raises:
        SQLAlchemyError: The store could not be read or written.
    """
    try:
        if db_session.query(AgBuiltinBot.id).filter_by(id=BUILTIN_BOT_ROW).first() is None:
            values = builtin_bot_values(kept_builtin_settings())
            db_session.add(AgBuiltinBot(id=BUILTIN_BOT_ROW, **values))
            db_session.commit()
            return BUILTIN_BOT_MADE
        given = (
            db_session.query(AgBuiltinBot)
            .filter(
                AgBuiltinBot.id == BUILTIN_BOT_ROW,
                AgBuiltinBot.color.is_(None),
                AgBuiltinBot.shape.is_(None),
            )
            .update(
                {
                    AgBuiltinBot.color: BUILTIN_BOT_LOOK["color"],
                    AgBuiltinBot.shape: BUILTIN_BOT_LOOK["shape"],
                },
                synchronize_session=False,
            )
        )
        db_session.commit()
        return BUILTIN_BOT_LOOK_GIVEN if given else None
    except IntegrityError:
        db_session.rollback()
        return None
    except SQLAlchemyError:
        db_session.rollback()
        raise


def builtin_bot() -> AgBuiltinBot:
    """The built-in bot's row, made by :func:`settle_builtin_bot` the first time.

    Raises:
        SQLAlchemyError: The read failed. It is never reported as the code's
            defaults: those trade with every tool, whatever the trader narrowed.
    """
    try:
        row = db_session.query(AgBuiltinBot).filter_by(id=BUILTIN_BOT_ROW).first()
        if row is None:
            settle_builtin_bot()
            row = db_session.query(AgBuiltinBot).filter_by(id=BUILTIN_BOT_ROW).one()
        return row
    except SQLAlchemyError:
        db_session.rollback()
        raise


def bot_row(bot_id: int | None, user_id: str) -> AgBot | AgBuiltinBot | None:
    """Bot ``bot_id`` of ``user_id``, the built-in bot's row for None; None when missing.

    Raises:
        SQLAlchemyError: The read failed.
    """
    return builtin_bot() if bot_id is None else get_bot(bot_id, user_id)


def list_bots(user_id: str) -> list[dict]:
    """A user's bots, in their order."""
    try:
        rows = (
            db_session.query(AgBot)
            .filter(AgBot.user_id == user_id)
            .order_by(AgBot.position, AgBot.id)
            .all()
        )
        return [bot_to_dict(row) for row in rows]
    except Exception:
        logger.exception("Could not list the agent bots of %s", user_id)
        return []


def any_paper_bot() -> bool:
    """Whether any bot trades on paper, the built-in one included; False when the store
    cannot be read."""
    try:
        return any(
            db_session.query(model.id).filter(model.paper.is_(True)).first() is not None
            for model in (AgBuiltinBot, AgBot)
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read whether any agent bot trades on paper")
        return False


def get_bot(bot_id: int, user_id: str) -> AgBot | None:
    """One bot, scoped to its owner; None when it does not exist.

    Raises:
        SQLAlchemyError: The read failed. It is never reported as no bot: a
            chat whose bot is unknown would run as the built-in bot, which may
            trade live with every tool.
    """
    try:
        return db_session.query(AgBot).filter_by(id=bot_id, user_id=user_id).first()
    except SQLAlchemyError:
        db_session.rollback()
        raise


def create_bot(user_id: str, values: Mapping[str, Any]) -> tuple[dict | None, str | None]:
    """Add a bot from ``values``, already checked by ``services.agent.bots.checked``.

    Returns:
        ``(payload, error)``. Exactly one of the two is not None.
    """
    try:
        row = AgBot(user_id=user_id, **{k: v for k, v in values.items() if k in BOT_FIELDS})
        db_session.add(row)
        db_session.commit()
        return bot_to_dict(row), None
    except Exception:
        db_session.rollback()
        logger.exception("Could not create an agent bot for %s", user_id)
        return None, "Could not create the bot"


BOT_CHANGE_ACTORS = ("person", "bot")
BOT_CHANGES_KEPT = 200


@dataclass(frozen=True)
class BotChange:
    """One changed field, as :class:`AgBotChange` stores it."""

    field: str
    summary: str
    before: str
    after: str
    restorable: bool = False


BotJournal = Callable[[Mapping[str, Any], Mapping[str, Any]], Sequence[BotChange]]


def update_bot(
    bot_id: int | None,
    user_id: str,
    values: Mapping[str, Any],
    *,
    journal: BotJournal | None = None,
    actor: str = "person",
) -> tuple[dict | None, str | None]:
    """Change the fields of a bot named in ``values``, already checked; None is the built-in bot.

    Restoring an archived bot, or turning its automations back on, sets
    ``due_from`` on its routines that are on, so none runs a time that passed
    while it was archived or paused. The built-in bot is never archived:
    ``archived`` true is refused with :data:`BUILTIN_BOT_STAYS`, and its
    position is not kept.

    Args:
        journal: Turns the bot before and after into the changes to keep, in
            the same transaction as the write.

    Returns:
        ``(payload, error)``. Exactly one of the two is not None.
    """
    if bot_id is None and values.get("archived"):
        return None, BUILTIN_BOT_STAYS
    try:
        after = stage_bot_update(bot_id, user_id, values, journal=journal, actor=actor)
        if after is None:
            return None, BOT_NOT_FOUND
        db_session.commit()
        return after, None
    except Exception:
        db_session.rollback()
        logger.exception("Could not update agent bot %s", bot_id)
        return None, "Could not update the bot"


def stage_bot_update(
    bot_id: int | None,
    user_id: str,
    values: Mapping[str, Any],
    *,
    journal: BotJournal | None = None,
    actor: str = "person",
) -> dict | None:
    """:func:`update_bot`'s change and its history rows, left for the caller's transaction to
    commit; None when the bot is not there.

    Raises:
        SQLAlchemyError: A read or write failed; the caller rolls back.
    """
    row = bot_row(bot_id, user_id)
    if row is None:
        return None
    fields = BOT_FIELDS if bot_id is not None else BUILTIN_BOT_FIELDS
    before = bot_to_dict(row)
    for field, value in values.items():
        if field in fields:
            setattr(row, field, value)
    row.updated_at = utcnow()
    after = bot_to_dict(row)
    restored = before["archived"] and not after["archived"]
    if restored or (not before["automations_on"] and after["automations_on"]):
        db_session.query(AgRoutine).filter(
            _same_bot(AgRoutine.bot_id, bot_id),
            AgRoutine.user_id == user_id,
            AgRoutine.enabled.is_(True),
        ).update({AgRoutine.due_from: row.updated_at}, synchronize_session=False)
        _held_check_backs_resumed(
            _same_bot(AgCheckBack.bot_id, bot_id), AgCheckBack.user_id == user_id
        )
    if journal is not None:
        changes = journal(before, after)
        for change in changes:
            db_session.add(
                AgBotChange(
                    user_id=user_id,
                    bot_id=bot_key(bot_id),
                    at=row.updated_at,
                    actor=actor,
                    field=change.field,
                    summary=change.summary[:300],
                    before=change.before,
                    after=change.after,
                    restorable=change.restorable,
                )
            )
        if changes:
            db_session.flush()
            _prune_bot_changes(user_id, bot_key(bot_id))
    return after


def _prune_bot_changes(user_id: str, bot_id: int) -> None:
    stale = [
        change_id
        for (change_id,) in db_session.query(AgBotChange.id)
        .filter_by(user_id=user_id, bot_id=bot_id)
        .order_by(AgBotChange.id.desc())
        .offset(BOT_CHANGES_KEPT)
    ]
    if stale:
        db_session.query(AgBotChange).filter(AgBotChange.id.in_(stale)).delete(
            synchronize_session=False
        )


def bot_changes(user_id: str, bot_id: int, limit: int = 50) -> list[dict] | None:
    """The changes of the bot keyed ``bot_id`` (:func:`bot_key`), newest edit first, one
    edit's fields in the editor's order.

    Returns:
        The rows, or None when unreadable.
    """
    try:
        rows = (
            db_session.query(AgBotChange)
            .filter_by(user_id=user_id, bot_id=bot_id)
            .order_by(AgBotChange.at.desc(), AgBotChange.id)
            .limit(limit)
            .all()
        )
        return [
            {
                "id": row.id,
                "at": row.at.replace(tzinfo=UTC).isoformat(),
                "actor": row.actor,
                "field": row.field,
                "summary": row.summary,
                "before": row.before,
                "after": row.after,
                "restorable": bool(row.restorable),
            }
            for row in rows
        ]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the history of agent bot %s", bot_id)
        return None


def delete_bot(bot_id: int, user_id: str) -> tuple[bool, str | None]:
    """Remove a bot. Its conversations, calls and spend stay, under the built-in bot, so a
    later bot given the same id starts with none of them. Its main chat stays as a plain
    chat, so routine reports never land in it as the built-in bot's.

    Returns:
        ``(deleted, error)``.
    """
    try:
        row = get_bot(bot_id, user_id)
        if row is None:
            return False, BOT_NOT_FOUND
        db_session.query(AgConversation).filter_by(
            bot_id=bot_id, user_id=user_id, kind="main"
        ).update({AgConversation.kind: None}, synchronize_session=False)
        for moved in (AgConversation, AgAudit, AgUsage):
            db_session.query(moved).filter_by(bot_id=bot_id, user_id=user_id).update(
                {moved.bot_id: None}, synchronize_session=False
            )
        db_session.query(AgMemory).filter_by(bot_id=bot_id, user_id=user_id).delete(
            synchronize_session=False
        )
        db_session.query(AgMemoryChange).filter_by(bot_id=bot_id, user_id=user_id).delete(
            synchronize_session=False
        )
        routines = db_session.query(AgRoutine.id).filter_by(bot_id=bot_id, user_id=user_id)
        db_session.query(AgRoutineRun).filter(AgRoutineRun.routine_id.in_(routines)).delete(
            synchronize_session=False
        )
        for owned in (
            AgBotChange,
            AgCommandRule,
            AgCommandRun,
            AgSkill,
            AgSkillChange,
            AgCheckBack,
            AgWatch,
            AgRoutine,
            AgInbox,
        ):
            db_session.query(owned).filter_by(bot_id=bot_id, user_id=user_id).delete(
                synchronize_session=False
            )
        db_session.query(AgChannel).filter_by(bot_id=bot_id, user_id=user_id).update(
            {AgChannel.bot_id: None, AgChannel.conversation_id: None}, synchronize_session=False
        )
        db_session.delete(row)
        db_session.commit()
        return True, None
    except Exception:
        db_session.rollback()
        logger.exception("Could not delete agent bot %s", bot_id)
        return False, "Could not delete the bot"


MEMORY_CHANGED = "The memory changed since it was read"
MEMORY_CHANGE_NOT_FOUND = "That change is not in this memory's history"
MEMORY_NOT_LATEST = "Only the latest change can be undone"
MEMORY_ACTORS = ("bot", "person", "undo")
MEMORY_CHANGES_KEPT = 200


@dataclass(frozen=True)
class MemoryState:
    """A bot's memory as stored. A write names the revision it was made from."""

    notes: str = ""
    archive: str = ""
    revision: int = 0
    forgotten: str = ""


def _memory_state(row: AgMemory | None) -> MemoryState:
    if row is None:
        return MemoryState()
    return MemoryState(
        notes=row.notes or "",
        archive=row.archive or "",
        revision=row.revision,
        forgotten=row.forgotten or "",
    )


def read_memory(user_id: str, bot_id: int) -> MemoryState | None:
    """The bot's memory: empty at revision 0 before its first write, None when unreadable."""
    try:
        return _memory_state(
            db_session.query(AgMemory).filter_by(user_id=user_id, bot_id=bot_id).first()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the memory of agent bot %s", bot_id)
        return None


def write_memory(
    user_id: str,
    bot_id: int,
    written: MemoryState,
    *,
    expected_revision: int,
    actor: str,
    summary: str,
    conversation_id: int | None = None,
) -> tuple[MemoryState | None, str | None]:
    """Store ``written`` if the memory is still at ``expected_revision``, with its journal row.

    Returns:
        ``(state, error)``: the stored memory at its new revision, or
        :data:`MEMORY_CHANGED` when another write was stored first.
    """
    if actor not in MEMORY_ACTORS:
        raise ValueError(f"Unknown memory actor {actor!r}")
    try:
        revision = stage_memory_write(
            user_id,
            bot_id,
            written,
            expected_revision=expected_revision,
            actor=actor,
            summary=summary,
            conversation_id=conversation_id,
        )
        if revision is None:
            db_session.rollback()
            return None, MEMORY_CHANGED
        db_session.commit()
        return replace(written, revision=revision), None
    except IntegrityError:
        db_session.rollback()
        return None, MEMORY_CHANGED
    except Exception:
        db_session.rollback()
        logger.exception("Could not save the memory of agent bot %s", bot_id)
        return None, "Could not save the memory"


def stage_memory_write(
    user_id: str,
    bot_id: int,
    written: MemoryState,
    *,
    expected_revision: int,
    actor: str,
    summary: str,
    conversation_id: int | None = None,
) -> int | None:
    """:func:`write_memory` in the open transaction, not committed.

    Returns:
        The memory's new revision, or None when it is no longer at
        ``expected_revision``; the caller rolls back.
    """
    if actor not in MEMORY_ACTORS:
        raise ValueError(f"Unknown memory actor {actor!r}")
    row = db_session.query(AgMemory).filter_by(user_id=user_id, bot_id=bot_id).first()
    before = _memory_state(row)
    if before.revision != expected_revision:
        return None
    revision = expected_revision + 1
    if row is None:
        db_session.add(
            AgMemory(
                user_id=user_id,
                bot_id=bot_id,
                notes=written.notes,
                archive=written.archive,
                forgotten=written.forgotten,
                revision=revision,
            )
        )
    else:
        stored = (
            db_session.query(AgMemory)
            .filter_by(id=row.id, revision=expected_revision)
            .update(
                {
                    AgMemory.notes: written.notes,
                    AgMemory.archive: written.archive,
                    AgMemory.forgotten: written.forgotten,
                    AgMemory.revision: revision,
                    AgMemory.updated_at: datetime.now(UTC).replace(tzinfo=None),
                },
                synchronize_session=False,
            )
        )
        if stored != 1:
            return None
    archive_changed = written.archive != before.archive
    forgotten_changed = written.forgotten != before.forgotten
    db_session.add(
        AgMemoryChange(
            user_id=user_id,
            bot_id=bot_id,
            actor=actor,
            conversation_id=conversation_id,
            summary=summary[:300],
            revision=revision,
            notes_before=before.notes,
            notes_after=written.notes,
            archive_before=before.archive if archive_changed else None,
            archive_after=written.archive if archive_changed else None,
            forgotten_before=before.forgotten if forgotten_changed else None,
            forgotten_after=written.forgotten if forgotten_changed else None,
        )
    )
    db_session.flush()
    _prune_memory_changes(user_id, bot_id)
    return revision


def _prune_memory_changes(user_id: str, bot_id: int) -> None:
    stale = [
        change_id
        for (change_id,) in db_session.query(AgMemoryChange.id)
        .filter_by(user_id=user_id, bot_id=bot_id)
        .order_by(AgMemoryChange.id.desc())
        .offset(MEMORY_CHANGES_KEPT)
    ]
    if stale:
        db_session.query(AgMemoryChange).filter(AgMemoryChange.id.in_(stale)).delete(
            synchronize_session=False
        )


def memory_changes(user_id: str, bot_id: int, limit: int = 50) -> list[dict] | None:
    """The bot's memory writes, newest first; None when unreadable."""
    try:
        rows = (
            db_session.query(AgMemoryChange)
            .filter_by(user_id=user_id, bot_id=bot_id)
            .order_by(AgMemoryChange.id.desc())
            .limit(limit)
            .all()
        )
        return [
            {
                "id": row.id,
                "at": row.at.replace(tzinfo=UTC).isoformat(),
                "actor": row.actor,
                "conversation_id": row.conversation_id,
                "summary": row.summary,
                "revision": row.revision,
            }
            for row in rows
        ]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the memory history of agent bot %s", bot_id)
        return None


def undo_memory_change(
    user_id: str, bot_id: int, change_id: int, *, expected_revision: int
) -> tuple[MemoryState | None, str | None]:
    """Put the memory back as it was before ``change_id``, the latest change.

    Returns:
        ``(state, error)``. A change with later ones after it is refused with
        :data:`MEMORY_NOT_LATEST`; a stale ``expected_revision`` with
        :data:`MEMORY_CHANGED`.
    """
    try:
        change = (
            db_session.query(AgMemoryChange)
            .filter_by(id=change_id, user_id=user_id, bot_id=bot_id)
            .first()
        )
        if change is None:
            return None, MEMORY_CHANGE_NOT_FOUND
        current = read_memory(user_id, bot_id)
        if current is None:
            return None, "Could not read the memory"
        if current.revision != expected_revision:
            return None, MEMORY_CHANGED
        if change.revision != current.revision:
            return None, MEMORY_NOT_LATEST
        restored = MemoryState(
            notes=change.notes_before,
            archive=change.archive_before if change.archive_before is not None else current.archive,
            forgotten=(
                change.forgotten_before
                if change.forgotten_before is not None
                else current.forgotten
            ),
        )
        summary = f"Undid: {change.summary}"
    except Exception:
        db_session.rollback()
        logger.exception("Could not read memory change %s of agent bot %s", change_id, bot_id)
        return None, "Could not undo the change"
    return write_memory(
        user_id,
        bot_id,
        restored,
        expected_revision=expected_revision,
        actor="undo",
        summary=summary,
    )


def touch_conversation(conversation_id: int) -> bool:
    """Move a conversation to the top of the list.

    Not owner-scoped: the caller is the stream, which already resolved the
    conversation through an owner-scoped read.

    Args:
        conversation_id: The row id.

    Returns:
        True when the row was touched.
    """
    try:
        updated = (
            db_session.query(AgConversation)
            .filter(AgConversation.id == conversation_id)
            .update({"updated_at": utcnow()}, synchronize_session=False)
        )
        db_session.commit()
        return bool(updated)
    except Exception:
        db_session.rollback()
        logger.exception("Could not touch agent conversation %s", conversation_id)
        return False


def delete_conversation(conversation_id: int, user_id: str) -> tuple[bool, str | None]:
    """Delete a conversation and its messages.

    The messages are removed explicitly rather than left to the ``ondelete``
    clause on the foreign key. That clause is declarative only here: SQLite
    enforces a foreign key only when ``PRAGMA foreign_keys=ON`` is set per
    connection, and this project never sets it, so relying on the cascade would
    leave every message behind forever, unreachable through any query this
    module offers and growing without bound in a process that never restarts.

    The audit rows stay. They are a trade record and they outlive the
    conversation the trade was typed into. The ``ag_engine_session`` row goes,
    for the same reason as the messages; the engine keeps its own copy of the
    chat in its own folder.

    Args:
        conversation_id: The row id.
        user_id: The session username.

    Returns:
        ``(ok, error)``.
    """
    try:
        row = get_conversation(conversation_id, user_id)
        if row is None:
            return False, "Conversation not found"

        db_session.query(AgMessage).filter(AgMessage.conversation_id == conversation_id).delete(
            synchronize_session=False
        )
        db_session.query(AgEngineSession).filter(
            AgEngineSession.conversation_id == conversation_id
        ).delete(synchronize_session=False)
        for owned in (AgQueuedMessage, AgCheckBack, AgWatch, AgInbox):
            db_session.query(owned).filter(owned.conversation_id == conversation_id).delete(
                synchronize_session=False
            )
        db_session.query(AgChannel).filter(AgChannel.conversation_id == conversation_id).update(
            {AgChannel.conversation_id: None}, synchronize_session=False
        )
        db_session.delete(row)
        db_session.commit()
        return True, None
    except Exception:
        db_session.rollback()
        logger.exception("Could not delete agent conversation %s", conversation_id)
        return False, "Could not delete the conversation"


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------

#: The error of a write into a chat deleted before it landed.
CONVERSATION_GONE = "This chat was deleted"


def _chat_held(conversation_id: int, *, to_top: bool = False) -> bool:
    """Whether a write's chat still exists, held from here to the write's commit.

    The update takes SQLite's write lock, so a delete either committed first and
    the chat reads as gone, or waits for the commit and takes the write's rows
    with the chat. It runs on the session's connection, so the caller's other
    unsaved rows are not flushed by it; with ``to_top`` the chat moves to the
    top of the list.
    """
    held = db_session.connection().execute(
        update(AgConversation)
        .where(AgConversation.id == conversation_id)
        .values(updated_at=utcnow() if to_top else AgConversation.updated_at)
    )
    return bool(held.rowcount)


def _committed[Shaped](
    row: Any, shape: Callable[[Any], Shaped], conversation_id: int | None
) -> tuple[Shaped | None, str | None]:
    """Commit ``row`` and read it back, or :data:`CONVERSATION_GONE` when its chat's delete
    landed in between and took it."""
    db_session.commit()
    try:
        return shape(row), None
    except ObjectDeletedError:
        logger.info("Conversation %s was deleted as its write landed", conversation_id)
        return None, CONVERSATION_GONE


def _gone(conversation_id: int, what: str) -> None:
    """End a write whose chat was deleted, committing like a stored one so the
    caller's other rows are kept."""
    db_session.commit()
    logger.info("Conversation %s was deleted; its %s is not stored", conversation_id, what)


def add_message(
    conversation_id: int,
    role: str,
    content: str,
    tools: list | None = None,
    notices: list | None = None,
    origin: str | None = None,
    *,
    sent_mid_turn: bool = False,
) -> tuple[dict | None, str | None]:
    """Append one turn, and move its conversation to the top of the list.

    Both writes share one transaction, so a listed conversation can never sort
    above a message it does not have or below one it does, and a chat deleted
    while its answer ran never gets that answer.

    Args:
        conversation_id: The conversation this turn belongs to.
        role: One of ``MESSAGE_ROLES``.
        content: The rendered text.
        tools: Tool timeline entries, as the UI renders them.
        notices: Notice frames raised during the turn.
        origin: Who wrote a ``user`` row the trader did not type.
        sent_mid_turn: Whether the running answer took this ``user`` row in.

    Returns:
        ``(payload, error)``. Exactly one of the two is not None; the error is
        :data:`CONVERSATION_GONE` when the chat was deleted.
    """
    if role not in MESSAGE_ROLES:
        return None, f"Unknown message role '{role}'"
    if origin is not None and origin not in MESSAGE_ORIGINS:
        return None, f"Unknown message origin '{origin}'"
    try:
        if not _chat_held(conversation_id, to_top=True):
            _gone(conversation_id, "message")
            return None, CONVERSATION_GONE
        row = AgMessage(
            conversation_id=conversation_id,
            role=role,
            content=content or "",
            tools=tools,
            notices=notices,
            origin=origin,
            sent_mid_turn=sent_mid_turn,
        )
        db_session.add(row)
        return _committed(row, message_to_dict, conversation_id)
    except Exception:
        db_session.rollback()
        logger.exception("Could not add a message to agent conversation %s", conversation_id)
        return None, "Could not save the message"


#: The most rows a read reaching back to an older message returns.
MAX_MESSAGES_THROUGH = 5000


def list_messages(conversation_id: int, limit: int = 500, through: int | None = None) -> list[dict]:
    """A conversation's messages, oldest first.

    Args:
        conversation_id: The conversation to read.
        limit: Maximum rows to return, counted from the newest so a long
            conversation renders its recent turns rather than its first ones.
        through: A message to reach back to, as a search result opens it,
            when it is older than ``limit`` rows; up to
            :data:`MAX_MESSAGES_THROUGH` rows.

    Returns:
        A list of message dicts in chronological order.
    """
    try:
        if through is not None:
            since = (
                db_session.query(func.count(AgMessage.id))
                .filter(AgMessage.conversation_id == conversation_id, AgMessage.id >= through)
                .scalar()
            )
            limit = min(max(limit, since or 0), MAX_MESSAGES_THROUGH)
        rows = (
            db_session.query(AgMessage)
            .filter(AgMessage.conversation_id == conversation_id)
            .order_by(AgMessage.created_at.desc(), AgMessage.id.desc())
            .limit(limit)
            .all()
        )
        return [message_to_dict(row) for row in reversed(rows)]
    except Exception:
        logger.exception("Could not list messages for agent conversation %s", conversation_id)
        return []


_view_state_writers = KeyedLocks(name="agent view state")


def code_run_opening(conversation_id: int) -> dict | None:
    """The message a Code routine's run opened the chat with; None in any other chat.

    Raises:
        Exception: The read failed.
    """
    try:
        row = (
            db_session.query(AgMessage)
            .filter(
                AgMessage.conversation_id == conversation_id,
                AgMessage.origin == CODE_RUN_ORIGIN,
            )
            .order_by(AgMessage.id)
            .first()
        )
    except Exception:
        db_session.rollback()
        raise
    return message_to_dict(row) if row is not None else None


def save_view_state(conversation_id: int, view: str, state: dict[str, Any]) -> bool:
    """Keep a view's picked values on the message that drew it.

    The caller has checked the conversation is the signed-in user's. Two views
    of one message share its row, so writers in one conversation take turns.

    Args:
        conversation_id: The view's conversation.
        view: The view's id, from its ``ui`` sidecar entry.
        state: The values, already checked.

    Returns:
        True when a message holds the view and the values were kept.
    """
    with _view_state_writers.hold(conversation_id):
        try:
            rows = (
                db_session.query(AgMessage)
                .filter(
                    AgMessage.conversation_id == conversation_id,
                    AgMessage.role == "assistant",
                    cast(AgMessage.notices, Text).contains(view, autoescape=True),
                )
                .order_by(AgMessage.id.desc())
                .all()
            )
            for row in rows:
                entries = _with_view_state(row.notices, view, state)
                if entries is not None:
                    row.notices = entries
                    db_session.commit()
                    return True
            return False
        except Exception:
            db_session.rollback()
            logger.exception(
                "Could not keep a view's values in agent conversation %s", conversation_id
            )
            return False


def _with_view_state(notices: Any, view: str, state: dict[str, Any]) -> list[Any] | None:
    entries = list(notices or [])
    for index, entry in enumerate(entries):
        if isinstance(entry, dict) and entry.get("type") == "ui" and entry.get("view") == view:
            entries[index] = {**entry, "state": state}
            return entries
    return None


def turn_rows(conversation_id: int, *, from_id: int = 0, with_text: bool = False) -> list[dict]:
    """A conversation's rows from ``from_id`` on, oldest first, by id.

    Without ``with_text`` only ``id``, ``role`` and ``notices`` are read, which
    is what counting runs and reading the last usage needs; ``content`` and
    ``tools`` can be large.

    Args:
        conversation_id: The conversation to read.
        from_id: The first row id to include.
        with_text: Also read ``content`` and ``tools``.

    Returns:
        One dict per row; an empty list when the read fails.
    """
    columns = [AgMessage.id, AgMessage.role, AgMessage.notices]
    if with_text:
        columns += [AgMessage.content, AgMessage.tools]
    try:
        rows = (
            db_session.query(*columns)
            .filter(AgMessage.conversation_id == conversation_id, AgMessage.id >= from_id)
            .order_by(AgMessage.id.asc())
            .all()
        )
    except Exception:
        logger.exception("Could not read the turns of agent conversation %s", conversation_id)
        return []
    found = []
    for row in rows:
        entry = {"id": row.id, "role": row.role, "notices": row.notices or []}
        if with_text:
            entry["content"] = row.content or ""
            entry["tools"] = row.tools or []
        found.append(entry)
    return found


def last_answer(conversation_id: int) -> dict | None:
    """The newest assistant row's ``tools`` and ``notices``, or None when there is none.

    Raises when the read fails, so a caller never takes a failure for a
    conversation with no answer yet.
    """
    row = (
        db_session.query(AgMessage.tools, AgMessage.notices)
        .filter(AgMessage.conversation_id == conversation_id, AgMessage.role == "assistant")
        .order_by(AgMessage.id.desc())
        .first()
    )
    if row is None:
        return None
    return {"tools": row.tools or [], "notices": row.notices or []}


def compactions(conversation_id: int) -> list[dict]:
    """The ``compaction`` rows of a conversation, newest first."""
    try:
        rows = (
            db_session.query(AgMessage)
            .filter(AgMessage.conversation_id == conversation_id, AgMessage.role == "compaction")
            .order_by(AgMessage.id.desc())
            .all()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the dividers of agent conversation %s", conversation_id)
        raise
    return [message_to_dict(row) for row in rows]


def latest_compaction(conversation_id: int) -> dict | None:
    """The newest ``compaction`` row of a conversation, or None."""
    try:
        row = (
            db_session.query(AgMessage)
            .filter(AgMessage.conversation_id == conversation_id, AgMessage.role == "compaction")
            .order_by(AgMessage.id.desc())
            .first()
        )
    except Exception:
        logger.exception("Could not read the summary of agent conversation %s", conversation_id)
        return None
    return message_to_dict(row) if row is not None else None


class KeptMessage(Exception):
    """A truncate would remove a message that is never removed; nothing was."""


def truncate_messages_from(
    conversation_id: int, message_id: int, *, kept_notice: str | None = None
) -> list[dict]:
    """Remove one message and everything after it, returning what was removed.

    This is what an edit does to the transcript. The rows come back rather than
    a count because the caller needs their ``notices``: an assistant row carries
    the agno run that produced it, and the model's own history has to be
    truncated alongside this one or the edit is cosmetic.

    Ordering is by id rather than by ``created_at``. Two messages in one turn
    can share a timestamp to the resolution stored, and an ordering that ties is
    an ordering that can drop the wrong row.

    A conversation that runs on an engine forgets the engine's session in the
    same commit, because the engine's own copy of the chat cannot be cut:
    either both happen or neither does.

    Args:
        conversation_id: The conversation to truncate.
        message_id: The first message to remove, kept in the removal.
        kept_notice: A notice type whose messages are never removed.

    Returns:
        The removed rows, oldest first, as dicts.

    Raises:
        KeptMessage: A row to remove carries ``kept_notice``.
    """
    try:
        rows = (
            db_session.query(AgMessage)
            .filter(
                AgMessage.conversation_id == conversation_id,
                AgMessage.id >= message_id,
            )
            .order_by(AgMessage.id.asc())
            .all()
        )
        removed = [message_to_dict(row) for row in rows]
        if kept_notice is not None and any(
            isinstance(entry, dict) and entry.get("type") == kept_notice
            for row in removed
            for entry in row.get("notices") or ()
        ):
            db_session.rollback()
            raise KeptMessage(conversation_id)
        for row in rows:
            db_session.delete(row)
        if rows:
            db_session.query(AgEngineSession).filter(
                AgEngineSession.conversation_id == conversation_id
            ).update(
                {
                    "engine_session_id": None,
                    "generation": AgEngineSession.generation + 1,
                    "updated_at": utcnow(),
                },
                synchronize_session=False,
            )
        db_session.commit()
        return removed
    except KeptMessage:
        raise
    except Exception:
        db_session.rollback()
        logger.exception(
            "Could not truncate conversation %s from message %s", conversation_id, message_id
        )
        raise


def delete_messages(conversation_id: int) -> int:
    """Clear a conversation without deleting it.

    Args:
        conversation_id: The conversation to empty.

    Returns:
        How many messages were removed.
    """
    try:
        deleted = (
            db_session.query(AgMessage)
            .filter(AgMessage.conversation_id == conversation_id)
            .delete(synchronize_session=False)
        )
        db_session.commit()
        return int(deleted or 0)
    except Exception:
        db_session.rollback()
        logger.exception("Could not clear agent conversation %s", conversation_id)
        return 0


@dataclass(frozen=True)
class ChatSessions:
    """The sessions a chat's model resumes from: agno's, for an API model, and
    its engine's own. None where the chat has none."""

    agno_session_id: str | None
    engine_session_id: str | None


def forget_chat_sessions(conversation_id: int) -> ChatSessions:
    """Have the chat's next turn start new sessions, on an API model and on its
    engine, and answer the ones it had.

    The engine's pin stays and its generation rises, so a turn running
    meanwhile does not store the old session again.

    Raises:
        SQLAlchemyError: The write failed; it is rolled back.
    """
    try:
        engine = (
            db_session.query(AgEngineSession)
            .filter(AgEngineSession.conversation_id == conversation_id)
            .one_or_none()
        )
        had = ChatSessions(
            agno_session_id=agno_session_of(conversation_id),
            engine_session_id=engine.engine_session_id if engine is not None else None,
        )
        _bind_agno_session(conversation_id, None)
        if engine is not None:
            engine.engine_session_id = None
            engine.generation = engine.generation + 1
            engine.updated_at = utcnow()
        db_session.commit()
        return had
    except SQLAlchemyError:
        db_session.rollback()
        raise


def undo_fresh_start(conversation_id: int, message_id: int, had: ChatSessions) -> bool:
    """Remove the fresh start ``message_id`` and give the chat back the sessions
    it replaced, in one commit, while it is still the chat's newest message.

    Returns:
        True once undone; False when ``message_id`` is not the chat's newest
        message or not a fresh start.

    Raises:
        SQLAlchemyError: The write failed; it is rolled back.
    """
    try:
        newest = (
            db_session.query(AgMessage)
            .filter(AgMessage.conversation_id == conversation_id)
            .order_by(AgMessage.id.desc())
            .first()
        )
        if newest is None or newest.id != message_id or newest.role != "compaction":
            db_session.rollback()
            return False
        db_session.delete(newest)
        _put_sessions_back(conversation_id, had)
        db_session.commit()
        return True
    except SQLAlchemyError:
        db_session.rollback()
        raise


def restore_chat_sessions(conversation_id: int, had: ChatSessions) -> None:
    """Give the chat back the sessions :func:`forget_chat_sessions` answered.

    Raises:
        SQLAlchemyError: The write failed; it is rolled back.
    """
    try:
        _put_sessions_back(conversation_id, had)
        db_session.commit()
    except SQLAlchemyError:
        db_session.rollback()
        raise


def _put_sessions_back(conversation_id: int, had: ChatSessions) -> None:
    _bind_agno_session(conversation_id, had.agno_session_id)
    engine = (
        db_session.query(AgEngineSession)
        .filter(AgEngineSession.conversation_id == conversation_id)
        .one_or_none()
    )
    if engine is not None:
        engine.engine_session_id = had.engine_session_id
        engine.generation = engine.generation + 1
        engine.updated_at = utcnow()


def agno_session_of(conversation_id: int) -> str | None:
    """The agno session the chat's API-model turns resume, or None."""
    found = (
        db_session.query(AgConversation.agno_session_id)
        .filter(AgConversation.id == conversation_id)
        .scalar()
    )
    return str(found) if found else None


def _bind_agno_session(conversation_id: int, session_id: str | None) -> None:
    db_session.query(AgConversation).filter(AgConversation.id == conversation_id).update(
        {AgConversation.agno_session_id: session_id}
    )


# ---------------------------------------------------------------------------
# Questions waiting for their chat's answer to end
# ---------------------------------------------------------------------------


def _queued_attachments(options: object) -> list[Mapping[str, Any]]:
    files = options.get("attachments") if isinstance(options, Mapping) else None
    return [item for item in files if isinstance(item, Mapping)] if isinstance(files, list) else []


def _queued_files(options: object) -> list[dict]:
    return [
        {"name": str(item.get("name") or ""), "kind": str(item.get("kind") or "")}
        for item in _queued_attachments(options)
    ]


def queued_to_dict(row: AgQueuedMessage) -> dict:
    """One message sent while its chat answered, as the page shows it.

    Its options stay on the server; only the names of the files it carries go out.
    """
    return {
        "id": row.id,
        "conversation_id": row.conversation_id,
        "content": row.content or "",
        "created_at": _iso(row.created_at),
        "steering": row.steer_group is not None,
        "held": row.held,
        "files": _queued_files(row.options),
    }


def _queued_in(conversation_id: int) -> Query[AgQueuedMessage]:
    return (
        db_session.query(AgQueuedMessage)
        .filter(AgQueuedMessage.conversation_id == conversation_id)
        .order_by(AgQueuedMessage.created_at, AgQueuedMessage.id)
    )


def list_queued(conversation_id: int) -> list[dict]:
    """The messages sent while a conversation answered and not yet taken in, oldest first."""
    try:
        return [queued_to_dict(row) for row in _queued_in(conversation_id).all()]
    except Exception:
        logger.exception("Could not list the waiting questions of conversation %s", conversation_id)
        return []


def queued_attachments(conversation_id: int, queued_ids: Sequence[int]) -> list[dict]:
    """The files ``queued_ids`` carry, as the composer sent them, oldest message first."""
    if not queued_ids:
        return []
    try:
        rows = _queued_in(conversation_id).filter(AgQueuedMessage.id.in_(list(queued_ids))).all()
    except Exception:
        logger.exception("Could not read the files of conversation %s's queue", conversation_id)
        return []
    return [dict(item) for row in rows for item in _queued_attachments(row.options)]


def queued_options(conversation_id: int, queued_ids: Sequence[int]) -> dict[int, dict] | None:
    """How each of ``queued_ids`` was sent, by id; None when they cannot be read."""
    if not queued_ids:
        return {}
    try:
        rows = _queued_in(conversation_id).filter(AgQueuedMessage.id.in_(list(queued_ids))).all()
    except Exception:
        db_session.rollback()
        logger.exception("Could not read how conversation %s's queue was sent", conversation_id)
        return None
    return {int(row.id): dict(row.options or {}) for row in rows}


def queued_counts(conversation_ids: Iterable[int]) -> dict[int, int]:
    """How many messages wait in each of ``conversation_ids`` that has any."""
    ids = list(conversation_ids)
    if not ids:
        return {}
    try:
        rows = (
            db_session.query(AgQueuedMessage.conversation_id, func.count(AgQueuedMessage.id))
            .filter(AgQueuedMessage.conversation_id.in_(ids))
            .group_by(AgQueuedMessage.conversation_id)
            .all()
        )
        return {int(conversation_id): int(count) for conversation_id, count in rows}
    except Exception:
        db_session.rollback()
        logger.exception("Could not count the waiting messages")
        return {}


def queue_message(
    conversation_id: int,
    user_id: str,
    content: str,
    options: Mapping[str, Any] | None = None,
    *,
    held: str | None = None,
) -> tuple[dict | None, str | None]:
    """Add a message to wait for the conversation's answer to end.

    ``held`` is one of :data:`QUEUE_HELD`, or None for a message the trader chose to queue.

    Returns:
        ``(payload, error)``. Exactly one of the two is not None; the error is
        :data:`QUEUE_FULL` when the chat already has
        :data:`MAX_QUEUED_PER_CONVERSATION` waiting.
    """
    if held is not None and held not in QUEUE_HELD:
        return None, f"Unknown hold '{held}'"
    try:
        waiting = (
            db_session.query(AgQueuedMessage)
            .filter(AgQueuedMessage.conversation_id == conversation_id)
            .count()
        )
        if waiting >= MAX_QUEUED_PER_CONVERSATION:
            return None, QUEUE_FULL
        if not _chat_held(conversation_id):
            _gone(conversation_id, "waiting message")
            return None, CONVERSATION_GONE
        row = AgQueuedMessage(
            conversation_id=conversation_id,
            user_id=user_id,
            content=content,
            options=dict(options or {}),
            held=held,
        )
        db_session.add(row)
        return _committed(row, queued_to_dict, conversation_id)
    except Exception:
        db_session.rollback()
        logger.exception("Could not queue a message in conversation %s", conversation_id)
        return None, "Could not save the message"


def delete_queued(conversation_id: int, queued_id: int) -> bool:
    """Remove one waiting message; False when it is not there, was just sent, or is
    being steered into the running turn."""
    try:
        deleted = (
            db_session.query(AgQueuedMessage)
            .filter(
                AgQueuedMessage.id == queued_id,
                AgQueuedMessage.conversation_id == conversation_id,
                AgQueuedMessage.steer_group.is_(None),
            )
            .delete(synchronize_session=False)
        )
        db_session.commit()
        return bool(deleted)
    except Exception:
        db_session.rollback()
        logger.exception("Could not remove waiting question %s", queued_id)
        return False


CHECK_BACK_STATUSES = ("pending", "paused", "starting", "started", "failed", "cancelled")
#: A check-back still to come: waiting for its time, or paused by the trader.
CHECK_BACK_ACTIVE = ("pending", "paused")
CHECK_BACKS_PER_CHAT = 10
CHECK_BACKS_PER_BOT = 50
CHECK_BACK_NOT_FOUND = "Check-back not found"


def check_back_to_dict(row: AgCheckBack) -> dict:
    return {
        "id": row.id,
        "conversation_id": row.conversation_id,
        "note": row.note,
        "due_at": _iso(row.due_at),
        "status": row.status,
        "outcome": row.outcome,
        "watch_id": row.watch_id,
        "bot_id": row.bot_id,
        **sending(send_to_of(row.options), send_places_of(row.options)),
        "sent": dict(row.sent) if isinstance(row.sent, Mapping) else None,
        "created_at": _iso(row.created_at),
    }


def send_to_of(options: Any) -> list[str]:
    """The channels a check-back's or a watch's answer is also sent to."""
    chosen = options.get("send_to") if isinstance(options, Mapping) else None
    return [str(name) for name in chosen] if isinstance(chosen, list) else []


def send_places_of(options: Any) -> dict[str, str]:
    """Where each Slack or Discord of ``send_to`` was chosen to reach the trader:
    ``direct``, their direct message with the bot, or ``webhook``, the alert channel."""
    chosen = options.get("send_places") if isinstance(options, Mapping) else None
    if not isinstance(chosen, Mapping):
        return {}
    return {str(name): place for name, place in chosen.items() if place in ("direct", "webhook")}


def sending(send_to: Sequence[str], places: Mapping[str, str]) -> dict[str, Any]:
    """``send_to`` and the places of its channels, as options keep them."""
    kept = {name: places[name] for name in send_to if name in places}
    return {"send_to": list(send_to), **({"send_places": kept} if kept else {})}


def places_kept(options: Any, places: Mapping[str, str]) -> dict[str, str]:
    """``places`` for channels chosen now; one ``options`` already sent to keeps its own.

    One kept with no place on record stays without one, so it is never
    taken for a choice of the webhook.
    """
    stored = send_places_of(options)
    before = set(send_to_of(options))
    return {**{name: place for name, place in places.items() if name not in before}, **stored}


def add_check_back(
    user_id: str,
    bot_id: int | None,
    conversation_id: int,
    note: str,
    due_at: datetime,
    options: Mapping[str, Any] | None = None,
) -> tuple[dict | None, str | None]:
    """Store a check-back unless its chat or its bot already waits on as many as they may.

    Returns:
        ``(payload, error)``. Exactly one of the two is not None; the error is
        :data:`CONVERSATION_GONE` when the chat was deleted.
    """
    try:
        waiting = db_session.query(AgCheckBack).filter(
            AgCheckBack.user_id == user_id, AgCheckBack.status.in_(CHECK_BACK_ACTIVE)
        )
        if waiting.filter(AgCheckBack.conversation_id == conversation_id).count() >= (
            CHECK_BACKS_PER_CHAT
        ):
            return None, f"This chat already has {CHECK_BACKS_PER_CHAT} check-backs waiting."
        same_bot = AgCheckBack.bot_id.is_(None) if bot_id is None else AgCheckBack.bot_id == bot_id
        if waiting.filter(same_bot).count() >= CHECK_BACKS_PER_BOT:
            return None, f"This bot already has {CHECK_BACKS_PER_BOT} check-backs waiting."
        if not _chat_held(conversation_id):
            _gone(conversation_id, "check-back")
            return None, CONVERSATION_GONE
        row = AgCheckBack(
            user_id=user_id,
            bot_id=bot_id,
            conversation_id=conversation_id,
            note=note,
            due_at=due_at,
            options=dict(options) if options else None,
        )
        db_session.add(row)
        return _committed(row, check_back_to_dict, conversation_id)
    except Exception:
        db_session.rollback()
        logger.exception("Could not store a check-back in conversation %s", conversation_id)
        return None, "Could not store the check-back"


def check_backs_of(conversation_id: int, user_id: str) -> list[dict] | None:
    """The chat's check-backs still waiting, and the ones that failed, soonest first.

    None when the read failed.
    """
    try:
        rows = (
            db_session.query(AgCheckBack)
            .filter(
                AgCheckBack.conversation_id == conversation_id,
                AgCheckBack.user_id == user_id,
                AgCheckBack.status.in_(("pending", "paused", "starting", "failed")),
            )
            .order_by(AgCheckBack.due_at, AgCheckBack.id)
            .all()
        )
        return [check_back_to_dict(row) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the check-backs of conversation %s", conversation_id)
        return None


def send_to_stored(
    model: type[AgCheckBack] | type[AgWatch], row_id: int, user_id: str
) -> list[str]:
    """Where a trader's check-back or watch is also sent now; empty when it cannot be read."""
    try:
        row = db_session.query(model).filter(model.id == row_id, model.user_id == user_id).first()
        return send_to_of(row.options) if row is not None else []
    except Exception:
        db_session.rollback()
        logger.exception("Could not read where %s %s is also sent", model.__tablename__, row_id)
        return []


def change_send_to(
    model: type[AgCheckBack] | type[AgWatch],
    row_id: int,
    conversation_id: int | None,
    user_id: str,
    send_to: Sequence[str],
    places: Mapping[str, str],
) -> tuple[bool, str | None]:
    """Set where a waiting or paused check-back's or watch's answer is also sent.

    ``conversation_id`` None finds the trader's row in any of their chats.
    ``places`` is where Slack and Discord reach the trader now, kept for a
    channel the row did not send to before.

    Returns:
        ``(done, error)``: the not-found message when no such row of theirs waits.
    """
    waiting = ("pending" if model is AgCheckBack else "watching", "paused")
    missing = CHECK_BACK_NOT_FOUND if model is AgCheckBack else WATCH_NOT_FOUND
    try:
        query = db_session.query(model).filter(
            model.id == row_id, model.user_id == user_id, model.status.in_(waiting)
        )
        if conversation_id is not None:
            query = query.filter(model.conversation_id == conversation_id)
        row = query.with_for_update().first()
        if row is None:
            db_session.rollback()
            return False, missing
        kept = {key: value for key, value in (row.options or {}).items() if key != "send_places"}
        row.options = {**kept, **sending(send_to, places_kept(row.options, places))}
        db_session.commit()
        return True, None
    except Exception:
        db_session.rollback()
        logger.exception("Could not change where %s %s is also sent", model.__tablename__, row_id)
        return False, "Could not change where it is also sent"


def record_check_back_sent(check_back_id: int, sent: Mapping[str, str]) -> None:
    """Add how some channels took a check-back's answer to what the check-back keeps."""
    try:
        row = db_session.get(AgCheckBack, check_back_id)
        if row is not None:
            row.sent = {**(row.sent or {}), **sent}
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not keep how check-back %s was sent", check_back_id)


def cancel_check_back(
    check_back_id: int, conversation_id: int, user_id: str
) -> tuple[bool, str | None]:
    """Cancel a waiting check-back, or clear a failed one from the chat.

    Returns:
        ``(done, error)``: :data:`CHECK_BACK_NOT_FOUND` when no such row waits
        or failed in that chat.
    """
    try:
        changed = (
            db_session.query(AgCheckBack)
            .filter(
                AgCheckBack.id == check_back_id,
                AgCheckBack.conversation_id == conversation_id,
                AgCheckBack.user_id == user_id,
                AgCheckBack.status.in_(("pending", "paused", "failed")),
            )
            .update(
                {AgCheckBack.status: "cancelled", AgCheckBack.ended_at: utcnow()},
                synchronize_session=False,
            )
        )
        db_session.commit()
        return (True, None) if changed == 1 else (False, CHECK_BACK_NOT_FOUND)
    except Exception:
        db_session.rollback()
        logger.exception("Could not cancel check-back %s", check_back_id)
        return False, "Could not cancel the check-back"


CHECK_BACK_ENDED = "This check-back has already started, failed or been cancelled."


def set_check_back_paused(
    check_back_id: int, user_id: str, paused: bool
) -> tuple[dict | None, str | None]:
    """Pause a waiting check-back, or resume a paused one, once, with a compare-and-set.

    A resumed one whose time passed starts on the next tick: ``resumed_at``
    marks when, and its lateness counts from then.

    Returns:
        ``(payload, error)``: :data:`CHECK_BACK_NOT_FOUND` for none of the
        trader's, :data:`CHECK_BACK_ENDED` for one no longer to come.
    """
    before, after = ("pending", "paused") if paused else ("paused", "pending")
    values: dict[Any, Any] = {AgCheckBack.status: after}
    if not paused:
        values[AgCheckBack.resumed_at] = utcnow()
        values[AgCheckBack.retry_at] = None
    try:
        changed = (
            db_session.query(AgCheckBack)
            .filter(
                AgCheckBack.id == check_back_id,
                AgCheckBack.user_id == user_id,
                AgCheckBack.status == before,
            )
            .update(values, synchronize_session=False)
        )
        db_session.commit()
        row = (
            db_session.query(AgCheckBack)
            .filter(AgCheckBack.id == check_back_id, AgCheckBack.user_id == user_id)
            .first()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not pause or resume check-back %s", check_back_id)
        return None, "Could not change the check-back. Try again."
    if row is None:
        return None, CHECK_BACK_NOT_FOUND
    if not changed and row.status != after:
        return None, CHECK_BACK_ENDED
    return check_back_to_dict(row), None


def _of_bots(column: Any, bot_id: int | None, every_bot: bool) -> Any:
    return true() if every_bot else _same_bot(column, bot_id)


def active_check_backs(
    user_id: str, bot_id: int | None, *, every_bot: bool = False
) -> list[dict] | None:
    """A bot's check-backs still to come, waiting or paused, soonest first; every bot's
    with ``every_bot``. None when the read failed."""
    try:
        rows = (
            db_session.query(AgCheckBack)
            .filter(
                AgCheckBack.user_id == user_id,
                AgCheckBack.status.in_(CHECK_BACK_ACTIVE),
                _of_bots(AgCheckBack.bot_id, bot_id, every_bot),
            )
            .order_by(AgCheckBack.due_at, AgCheckBack.id)
            .all()
        )
        return [check_back_to_dict(row) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the check-backs of bot %s", bot_id)
        return None


@dataclass(frozen=True, slots=True)
class DueCheckBack:
    id: int
    user_id: str
    conversation_id: int
    note: str
    due_at: datetime
    options: dict[str, Any]
    watch_id: int | None = None
    #: What a fired watch saw, put before its note in the opening.
    seen: str = ""
    #: When the trader last resumed it after a pause, or turned its bot's
    #: automations back on; None when never held.
    resumed_at: datetime | None = None
    bot_id: int | None = None

    @property
    def late_from(self) -> datetime:
        """Its time, or its resume when it came due while paused: lateness counts from here."""
        return max(self.due_at, self.resumed_at or self.due_at)


def due_check_backs(now: datetime, limit: int = 20) -> list[DueCheckBack]:
    """Waiting check-backs whose time, or retry time, has come, soonest first."""
    try:
        rows = (
            db_session.query(AgCheckBack)
            .filter(
                AgCheckBack.status == "pending",
                func.coalesce(AgCheckBack.retry_at, AgCheckBack.due_at) <= now,
                _automations_on(AgCheckBack.bot_id),
            )
            .order_by(AgCheckBack.due_at, AgCheckBack.id)
            .limit(limit)
            .all()
        )
        seen = _fired_words({row.watch_id for row in rows if row.watch_id is not None})
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the due check-backs")
        return []
    return [
        DueCheckBack(
            id=row.id,
            user_id=row.user_id,
            conversation_id=row.conversation_id,
            note=row.note,
            due_at=row.due_at,
            options=dict(row.options) if isinstance(row.options, Mapping) else {},
            watch_id=row.watch_id,
            seen=seen.get(row.watch_id, "") if row.watch_id is not None else "",
            resumed_at=row.resumed_at,
            bot_id=row.bot_id,
        )
        for row in rows
    ]


def _fired_words(watch_ids: set[int]) -> dict[int, str]:
    if not watch_ids:
        return {}
    rows = db_session.query(AgWatch.id, AgWatch.fired_words).filter(AgWatch.id.in_(watch_ids))
    return {watch_id: words or "" for watch_id, words in rows}


def claim_check_back(check_back_id: int) -> bool:
    """Move a waiting check-back to ``starting``; False when another claim got there first."""
    try:
        claimed = (
            db_session.query(AgCheckBack)
            .filter(AgCheckBack.id == check_back_id, AgCheckBack.status == "pending")
            .update({AgCheckBack.status: "starting"}, synchronize_session=False)
        )
        db_session.commit()
        return claimed == 1
    except Exception:
        db_session.rollback()
        logger.exception("Could not claim check-back %s", check_back_id)
        return False


def settle_check_back(
    check_back_id: int,
    status: str,
    *,
    outcome: str | None = None,
    retry_at: datetime | None = None,
) -> None:
    """Record how a claimed check-back went: started, failed, or pending again at ``retry_at``."""
    if status not in CHECK_BACK_STATUSES:
        raise ValueError(f"Unknown check-back status {status!r}")
    values: dict[Any, Any] = {
        AgCheckBack.status: status,
        AgCheckBack.outcome: outcome[:300] if outcome else None,
        AgCheckBack.retry_at: retry_at,
    }
    if status in ("started", "failed"):
        values[AgCheckBack.ended_at] = utcnow()
    try:
        db_session.query(AgCheckBack).filter(AgCheckBack.id == check_back_id).update(
            values, synchronize_session=False
        )
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not record how check-back %s went", check_back_id)


ORDER_CONDITION = "order"
WATCH_CONDITIONS = ("above", "below", ORDER_CONDITION)
WATCH_STATUSES = ("watching", "paused", "fired", "expired", "cancelled")
#: A watch still on: checked, or paused by the trader and still counted against the caps.
WATCH_ACTIVE = ("watching", "paused")
WATCH_ENDED = "This watch has already fired, expired or been cancelled."
WATCHES_PER_CHAT = 10
WATCHES_PER_BOT = 50
WATCHES_PER_TRADER = 100
WATCH_NOT_FOUND = "No such watch in this chat."


def watch_to_dict(row: AgWatch) -> dict:
    return {
        "id": row.id,
        "conversation_id": row.conversation_id,
        "symbol": row.symbol,
        "exchange": row.exchange,
        "orderid": row.orderid,
        "condition": row.condition,
        "level": row.level,
        "note": row.note,
        "status": row.status,
        "bot_id": row.bot_id,
        "set_price": row.set_price,
        "last_price": row.last_price,
        "checked_at": _iso(row.checked_at),
        "fired_price": row.fired_price,
        "expires_at": _iso(row.expires_at),
        "created_at": _iso(row.created_at),
        "ended_at": _iso(row.ended_at),
        **sending(send_to_of(row.options), send_places_of(row.options)),
    }


@dataclass(frozen=True, slots=True)
class NewWatch:
    symbol: str
    exchange: str
    condition: str
    level: float
    note: str
    expires_at: datetime
    set_price: float | None
    options: dict[str, Any]
    orderid: str | None = None
    paper: bool = False


@dataclass(frozen=True, slots=True, order=True)
class WatchedOrder:
    """An order a watch waits on; ``paper`` when it was read from the sandbox."""

    user_id: str
    orderid: str
    paper: bool


def add_watch(
    user_id: str, bot_id: int | None, conversation_id: int, watch: NewWatch
) -> tuple[dict | None, str | None]:
    """Store a watch unless its chat, its bot or its trader already has as many as they may.

    Returns:
        ``(payload, error)``. Exactly one of the two is not None; the error is
        :data:`CONVERSATION_GONE` when the chat was deleted.
    """
    if watch.condition not in WATCH_CONDITIONS:
        raise ValueError(f"Unknown watch condition {watch.condition!r}")
    if (watch.condition == ORDER_CONDITION) != bool(watch.orderid):
        raise ValueError("An order watch, and only an order watch, names an order")
    try:
        watching = db_session.query(AgWatch).filter(
            AgWatch.user_id == user_id, AgWatch.status.in_(WATCH_ACTIVE)
        )
        if watching.filter(AgWatch.conversation_id == conversation_id).count() >= (
            WATCHES_PER_CHAT
        ):
            return None, f"This chat already has {WATCHES_PER_CHAT} watches."
        if watching.filter(_same_bot(AgWatch.bot_id, bot_id)).count() >= WATCHES_PER_BOT:
            return None, f"This bot already has {WATCHES_PER_BOT} watches."
        if watching.count() >= WATCHES_PER_TRADER:
            return None, f"You already have {WATCHES_PER_TRADER} watches across your bots."
        row = AgWatch(
            user_id=user_id,
            bot_id=bot_id,
            conversation_id=conversation_id,
            symbol=watch.symbol,
            exchange=watch.exchange,
            orderid=watch.orderid,
            paper=watch.paper,
            condition=watch.condition,
            level=watch.level,
            note=watch.note,
            set_price=watch.set_price,
            last_price=watch.set_price,
            expires_at=watch.expires_at,
            options=dict(watch.options) or None,
        )
        if not _chat_held(conversation_id):
            _gone(conversation_id, "watch")
            return None, CONVERSATION_GONE
        db_session.add(row)
        return _committed(row, watch_to_dict, conversation_id)
    except Exception:
        db_session.rollback()
        logger.exception("Could not store a watch in conversation %s", conversation_id)
        return None, "Could not store the watch"


def watches_of(conversation_id: int, user_id: str) -> list[dict] | None:
    """The chat's watches still watching or paused, and the ones that expired, oldest first.

    None when the read failed.
    """
    try:
        rows = (
            db_session.query(AgWatch)
            .filter(
                AgWatch.conversation_id == conversation_id,
                AgWatch.user_id == user_id,
                AgWatch.status.in_((*WATCH_ACTIVE, "expired")),
            )
            .order_by(AgWatch.id)
            .all()
        )
        return [watch_to_dict(row) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the watches of conversation %s", conversation_id)
        return None


def cancel_watch(watch_id: int, conversation_id: int, user_id: str) -> tuple[bool, str | None]:
    """Stop a watch, or clear an expired one, of this chat's."""
    try:
        changed = (
            db_session.query(AgWatch)
            .filter(
                AgWatch.id == watch_id,
                AgWatch.conversation_id == conversation_id,
                AgWatch.user_id == user_id,
                AgWatch.status.in_((*WATCH_ACTIVE, "expired")),
            )
            .update(
                {AgWatch.status: "cancelled", AgWatch.ended_at: utcnow()},
                synchronize_session=False,
            )
        )
        db_session.commit()
        return (True, None) if changed else (False, WATCH_NOT_FOUND)
    except Exception:
        db_session.rollback()
        logger.exception("Could not cancel watch %s", watch_id)
        return False, "Could not cancel the watch"


def watch_of(watch_id: int, user_id: str) -> dict | None:
    """One of the trader's watches as it stands now; None when there is none or the read failed."""
    try:
        row = (
            db_session.query(AgWatch)
            .filter(AgWatch.id == watch_id, AgWatch.user_id == user_id)
            .first()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read watch %s", watch_id)
        return None
    return watch_to_dict(row) if row is not None else None


def set_watch_paused(watch_id: int, user_id: str, paused: bool) -> tuple[dict | None, str | None]:
    """Pause a watch, which is then not checked, or resume a paused one, with a compare-and-set.

    A paused watch still ends at its time.

    Returns:
        ``(payload, error)``: :data:`WATCH_NOT_FOUND` for none of the trader's,
        :data:`WATCH_ENDED` for one no longer on.
    """
    before, after = ("watching", "paused") if paused else ("paused", "watching")
    try:
        changed = (
            db_session.query(AgWatch)
            .filter(AgWatch.id == watch_id, AgWatch.user_id == user_id, AgWatch.status == before)
            .update({AgWatch.status: after}, synchronize_session=False)
        )
        db_session.commit()
        row = (
            db_session.query(AgWatch)
            .filter(AgWatch.id == watch_id, AgWatch.user_id == user_id)
            .first()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not pause or resume watch %s", watch_id)
        return None, "Could not change the watch. Try again."
    if row is None:
        return None, WATCH_NOT_FOUND
    if not changed and row.status != after:
        return None, WATCH_ENDED
    return watch_to_dict(row), None


def active_watches_of(
    user_id: str, bot_id: int | None, *, every_bot: bool = False
) -> list[dict] | None:
    """A bot's watches still on, watching or paused, oldest first; every bot's with
    ``every_bot``. None when the read failed."""
    try:
        rows = (
            db_session.query(AgWatch)
            .filter(
                AgWatch.user_id == user_id,
                AgWatch.status.in_(WATCH_ACTIVE),
                _of_bots(AgWatch.bot_id, bot_id, every_bot),
            )
            .order_by(AgWatch.id)
            .all()
        )
        return [watch_to_dict(row) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the watches of bot %s", bot_id)
        return None


@dataclass(frozen=True, slots=True)
class ActiveWatch:
    id: int
    user_id: str
    conversation_id: int
    symbol: str
    exchange: str
    condition: str
    level: float
    note: str
    last_price: float | None


def active_watches(now: datetime) -> list[ActiveWatch]:
    """Every price watch still watching, not past its end and not held by its bot's
    automations or Pause all, oldest first."""
    return _watching(now, AgWatch.orderid.is_(None), only_switched_on=True)


def order_watches(user_id: str, orderid: str, now: datetime) -> list[ActiveWatch]:
    """The trader's watches on one order still watching and not past their end."""
    return _watching(now, AgWatch.user_id == user_id, AgWatch.orderid == orderid)


def watched_orders(now: datetime, one: tuple[str, str] | None = None) -> list[WatchedOrder]:
    """Each order a watch still waits on; only the trader's order ``one`` names when given."""
    only = () if one is None else (AgWatch.user_id == one[0], AgWatch.orderid == one[1])
    try:
        rows = (
            db_session.query(AgWatch.user_id, AgWatch.orderid, AgWatch.paper)
            .filter(
                AgWatch.status == "watching",
                AgWatch.expires_at > now,
                AgWatch.orderid.is_not(None),
                *only,
            )
            .distinct()
            .all()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the watched orders")
        return []
    return sorted(WatchedOrder(str(row.user_id), str(row.orderid), bool(row.paper)) for row in rows)


def _watching(now: datetime, *criteria: Any, only_switched_on: bool = False) -> list[ActiveWatch]:
    try:
        switched = (_automations_on(AgWatch.bot_id),) if only_switched_on else ()
        rows = (
            db_session.query(AgWatch)
            .filter(AgWatch.status == "watching", AgWatch.expires_at > now, *criteria, *switched)
            .order_by(AgWatch.id)
            .all()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the watches")
        return []
    return [
        ActiveWatch(
            id=row.id,
            user_id=row.user_id,
            conversation_id=row.conversation_id,
            symbol=row.symbol,
            exchange=row.exchange,
            condition=row.condition,
            level=float(row.level),
            note=row.note,
            last_price=None if row.last_price is None else float(row.last_price),
        )
        for row in rows
    ]


def expire_watches(now: datetime) -> list[int]:
    """End every watch past its time, a paused one too; the chats they were in."""
    try:
        rows = (
            db_session.query(AgWatch.id, AgWatch.conversation_id)
            .filter(AgWatch.status.in_(WATCH_ACTIVE), AgWatch.expires_at <= now)
            .all()
        )
        if not rows:
            return []
        db_session.query(AgWatch).filter(
            AgWatch.id.in_([row.id for row in rows]), AgWatch.status.in_(WATCH_ACTIVE)
        ).update(
            {AgWatch.status: "expired", AgWatch.ended_at: now},
            synchronize_session=False,
        )
        db_session.commit()
        return sorted({row.conversation_id for row in rows})
    except Exception:
        db_session.rollback()
        logger.exception("Could not end the watches past their time")
        return []


def record_watch_price(watch_id: int, price: float, now: datetime) -> None:
    try:
        db_session.query(AgWatch).filter(
            AgWatch.id == watch_id, AgWatch.status == "watching"
        ).update(
            {AgWatch.last_price: price, AgWatch.checked_at: now},
            synchronize_session=False,
        )
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not record the price of watch %s", watch_id)


def fire_watch(watch_id: int, price: float | None, now: datetime, words: str) -> int | None:
    """Mark a watch fired with ``words`` saying what it saw, and add its check-back due
    now, together; the check-back carries the watch's note whole.

    Returns:
        The check-back's id; None when the watch had already ended.
    """
    try:
        fired = (
            db_session.query(AgWatch)
            .filter(AgWatch.id == watch_id, AgWatch.status == "watching")
            .update(
                {
                    AgWatch.status: "fired",
                    AgWatch.fired_price: price,
                    AgWatch.fired_words: words[:300],
                    AgWatch.last_price: price,
                    AgWatch.checked_at: now,
                    AgWatch.ended_at: now,
                },
                synchronize_session=False,
            )
        )
        if not fired:
            db_session.rollback()
            return None
        row = db_session.get(AgWatch, watch_id)
        if row is None:
            db_session.rollback()
            return None
        check_back = AgCheckBack(
            user_id=row.user_id,
            bot_id=row.bot_id,
            conversation_id=row.conversation_id,
            note=row.note,
            due_at=now,
            options=row.options,
            watch_id=watch_id,
        )
        db_session.add(check_back)
        db_session.commit()
        return int(check_back.id)
    except Exception:
        db_session.rollback()
        logger.exception("Could not fire watch %s", watch_id)
        return None


INBOX_KINDS = ("approval", "question", "sign_in", "failed", "engine", "offer", "channel")
INBOX_OPEN = "open"
INBOX_SETTLED = "settled"
#: Who or what settled an item: the trader, a routine that trades on its own, an
#: expiry, the turn's end, a restart, a fix made elsewhere, or a dismissal.
INBOX_SETTLERS = ("trader", "routine", "timeout", "turn_end", "restart", "resolved", "dismissed")
#: Settled items a trader keeps; open ones are never pruned.
INBOX_KEPT = 200
INBOX_LISTED = 100
INBOX_NOT_FOUND = "Nothing like that waits on you."


class InboxUnreadable(Exception):
    """The items could not be read; a gate that needs one refuses."""


@dataclass(frozen=True, slots=True)
class NewInboxItem:
    """An item to open. ``card`` is what it shows and what answering it sends."""

    kind: str
    origin: str
    subject: str
    text: str
    link: str | None = None
    card: Mapping[str, Any] | None = None
    run_id: str | None = None
    request_id: str | None = None
    routine_id: int | None = None
    expires_at: datetime | None = None


def answered_on(surface: str | None, opened_on: str | None) -> str | None:
    """Where a conversation is answered: ``chart`` for a chat opened beside the chart."""
    return "chart" if opened_on == OPENED_ON_TRADING else surface


def answered_surface(row: AgConversation) -> str:
    """Where a stored conversation is answered (:func:`answered_on`), ``chat`` when unset.

    Only ``chat`` is an Agent page chat: a routine reports there, and an Inbox
    answer resumes a run on the surface given here.
    """
    return answered_on(row.surface, row.opened_on) or "chat"


def inbox_item_to_dict(row: AgInbox, surface: str | None = None) -> dict:
    """An item as the API serves it; ``surface`` is where it is answered (:func:`answered_on`)."""
    return {
        "id": row.id,
        "bot_id": row.bot_id,
        "conversation_id": row.conversation_id,
        "kind": row.kind,
        "origin": row.origin,
        "subject": row.subject,
        "text": row.text,
        "link": row.link,
        "card": row.card or {},
        "run_id": row.run_id,
        "request_id": row.request_id,
        "routine_id": row.routine_id,
        "state": row.state,
        "expires_at": _iso(row.expires_at),
        "settled_at": _iso(row.settled_at),
        "settled_by": row.settled_by,
        "outcome": row.outcome,
        "created_at": _iso(row.created_at),
        "surface": surface,
    }


def _prune_settled(user_id: str) -> None:
    """Drop the trader's settled items past the newest :data:`INBOX_KEPT`, on the index."""
    oldest_kept = (
        db_session.query(AgInbox.id)
        .filter(AgInbox.user_id == user_id, AgInbox.state == INBOX_SETTLED)
        .order_by(AgInbox.id.desc())
        .offset(INBOX_KEPT - 1)
        .limit(1)
        .scalar()
    )
    if oldest_kept is not None:
        db_session.query(AgInbox).filter(
            AgInbox.user_id == user_id,
            AgInbox.state == INBOX_SETTLED,
            AgInbox.id < oldest_kept,
        ).delete(synchronize_session=False)


def run_chat_routine_gone(conversation_id: int | None) -> bool:
    """Whether this is a routine run's own chat whose routine was deleted."""
    if conversation_id is None:
        return False
    try:
        chat = db_session.get(AgConversation, conversation_id)
        return (
            chat is not None
            and chat.kind == "run"
            and chat.routine_id is not None
            and db_session.query(AgRoutine.id).filter(AgRoutine.id == chat.routine_id).first()
            is None
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the routine of chat %s", conversation_id)
        return False


def open_inbox_item(
    user_id: str,
    bot_id: int | None,
    conversation_id: int | None,
    item: NewInboxItem,
    *,
    settled: str | None = None,
) -> int | None:
    """Store an open item, or with ``settled`` one already settled with that outcome; its id,
    or None when it could not be stored or its chat was deleted.

    An item of a run's own chat carries the run's routine, so deleting the
    routine settles it.
    """
    _known_kind(item)
    try:
        row = _inbox_row(user_id, bot_id, conversation_id, item, settled)
        if conversation_id is not None and not _chat_held(conversation_id):
            _gone(conversation_id, "inbox item")
            return None
        db_session.add(row)
        _prune_settled(user_id)
        return _committed(row, lambda added: int(added.id), conversation_id)[0]
    except Exception:
        db_session.rollback()
        logger.exception("Could not store an inbox item")
        return None


def _known_kind(item: NewInboxItem) -> None:
    if item.kind not in INBOX_KINDS:
        raise ValueError(f"Unknown inbox kind {item.kind!r}")


def _inbox_row(
    user_id: str,
    bot_id: int | None,
    conversation_id: int | None,
    item: NewInboxItem,
    settled: str | None = None,
) -> AgInbox:
    routine_id = item.routine_id
    if routine_id is None and conversation_id is not None:
        chat = db_session.get(AgConversation, conversation_id)
        if chat is not None and chat.kind == "run":
            routine_id = chat.routine_id
    row = AgInbox(
        user_id=user_id,
        bot_id=bot_id,
        conversation_id=conversation_id,
        kind=item.kind,
        origin=item.origin,
        subject=item.subject[:200],
        text=item.text,
        link=item.link[:200] if item.link else None,
        state=INBOX_OPEN if settled is None else INBOX_SETTLED,
        card=dict(item.card) if item.card is not None else None,
        run_id=item.run_id[:64] if item.run_id else None,
        request_id=item.request_id[:64] if item.request_id else None,
        routine_id=routine_id,
        expires_at=item.expires_at,
    )
    if settled is not None:
        row.settled_at = utcnow()
        row.settled_by = "resolved"
        row.outcome = settled[:300]
    return row


def claim_setting(
    key: str, value: str, item: tuple[str, NewInboxItem] | None = None
) -> tuple[bool, int | None]:
    """Write setting ``key`` once, and the trader's Inbox ``item`` in the same commit.

    Only the writer that inserts the row claims it; a write that fails stores
    neither, so the next writer can still claim it.

    Returns:
        ``(claimed, item id)``: ``(False, None)`` when another writer claimed it first.

    Raises:
        SQLAlchemyError: The write failed for another reason.
    """
    if item is not None:
        _known_kind(item[1])
    try:
        db_session.add(AgSetting(key=key, value=value))
        row = None if item is None else _inbox_row(item[0], None, None, item[1])
        if row is not None:
            db_session.add(row)
        db_session.commit()
    except IntegrityError:
        db_session.rollback()
        return False, None
    except Exception:
        db_session.rollback()
        raise
    _settings_cache.invalidate(key)
    return True, None if row is None else int(row.id)


def refresh_failure_item(
    user_id: str, bot_id: int | None, item: NewInboxItem
) -> tuple[int | None, bool]:
    """Open a routine's failure item, or bring its open one up to date: one per streak.

    Returns:
        ``(id, opened)``: the item, and whether it is new. ``(None, False)``
        when it could not be stored.
    """
    if item.kind != "failed" or item.routine_id is None:
        raise ValueError("A failure streak needs a failed item with its routine")
    try:
        open_row = (
            db_session.query(AgInbox)
            .filter(
                AgInbox.routine_id == item.routine_id,
                AgInbox.kind == "failed",
                AgInbox.state == INBOX_OPEN,
                AgInbox.user_id == user_id,
            )
            .order_by(AgInbox.id.desc())
            .first()
        )
        if open_row is not None:
            open_row.subject = item.subject[:200]
            open_row.text = item.text
            open_row.link = item.link[:200] if item.link else open_row.link
            open_row.card = dict(item.card) if item.card is not None else open_row.card
            db_session.commit()
            return int(open_row.id), False
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the failure item of routine %s", item.routine_id)
        return None, False
    return open_inbox_item(user_id, bot_id, None, item), True


def open_inbox_item_once(
    user_id: str, item: NewInboxItem, *, since: datetime | None = None
) -> tuple[int | None, bool]:
    """Open an item unless one of its kind and ``request_id`` is open for the trader,
    opened at or after ``since`` when given.

    Returns:
        ``(id, opened)``: the open item, and whether it is new. ``(None, False)``
        when it could not be read or stored.
    """
    if not item.request_id:
        raise ValueError("An item opened once is named by its request_id")
    try:
        query = db_session.query(AgInbox.id).filter(
            AgInbox.user_id == user_id,
            AgInbox.kind == item.kind,
            AgInbox.request_id == item.request_id,
            AgInbox.state == INBOX_OPEN,
        )
        if since is not None:
            query = query.filter(AgInbox.created_at >= since)
        open_id = query.order_by(AgInbox.id.desc()).limit(1).scalar()
        db_session.rollback()
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the open item %s", item.request_id)
        return None, False
    if open_id is not None:
        return int(open_id), False
    item_id = open_inbox_item(user_id, None, None, item)
    return item_id, item_id is not None


def get_inbox_item(user_id: str, item_id: int) -> dict | None:
    """One of the trader's items, open or settled; None when it is not theirs.

    Raises:
        InboxUnreadable: The read failed.
    """
    try:
        row = (
            db_session.query(AgInbox)
            .filter(AgInbox.id == item_id, AgInbox.user_id == user_id)
            .first()
        )
        return inbox_item_to_dict(row) if row is not None else None
    except Exception as exc:
        db_session.rollback()
        logger.exception("Could not read inbox item %s", item_id)
        raise InboxUnreadable(str(item_id)) from exc


def inbox_item_of(
    user_id: str, *, run_id: str | None = None, request_id: str | None = None
) -> dict | None:
    """The newest item a run or a request opened, open or settled; None for none.

    Raises:
        InboxUnreadable: The read failed.
    """
    try:
        query = db_session.query(AgInbox).filter(AgInbox.user_id == user_id)
        if run_id is not None:
            query = query.filter(AgInbox.run_id == run_id)
        if request_id is not None:
            query = query.filter(AgInbox.request_id == request_id)
        row = query.order_by(AgInbox.id.desc()).first()
        return inbox_item_to_dict(row) if row is not None else None
    except Exception as exc:
        db_session.rollback()
        logger.exception("Could not read the inbox item of run %s", run_id)
        raise InboxUnreadable(str(run_id or request_id)) from exc


def settle_inbox_item(item_id: int, by: str, outcome: str | None = None) -> bool:
    """Settle one open item, once: True only for the caller that settled it."""
    if by not in INBOX_SETTLERS:
        raise ValueError(f"Unknown settler {by!r}")
    try:
        changed = (
            db_session.query(AgInbox)
            .filter(AgInbox.id == item_id, AgInbox.state == INBOX_OPEN)
            .update(
                {
                    AgInbox.state: INBOX_SETTLED,
                    AgInbox.settled_at: utcnow(),
                    AgInbox.settled_by: by,
                    AgInbox.outcome: outcome[:300] if outcome else None,
                },
                synchronize_session=False,
            )
        )
        db_session.commit()
        return bool(changed)
    except Exception:
        db_session.rollback()
        logger.exception("Could not settle inbox item %s", item_id)
        return False


def reopen_inbox_item(item_id: int) -> None:
    """Open again an item whose answer could not be sent."""
    try:
        db_session.query(AgInbox).filter(AgInbox.id == item_id).update(
            {
                AgInbox.state: INBOX_OPEN,
                AgInbox.settled_at: None,
                AgInbox.settled_by: None,
                AgInbox.outcome: None,
            },
            synchronize_session=False,
        )
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not open inbox item %s again", item_id)


def settle_inbox_items(
    by: str,
    outcome: str | None = None,
    *,
    user_id: str | None = None,
    kinds: Sequence[str] | None = None,
    conversation_id: int | None = None,
    routine_id: int | None = None,
    run_id: str | None = None,
    request_id: str | None = None,
    link: str | None = None,
    created_before: datetime | None = None,
) -> list[int]:
    """Settle every open item that matches; the ids settled."""
    if by not in INBOX_SETTLERS:
        raise ValueError(f"Unknown settler {by!r}")
    try:
        query = db_session.query(AgInbox.id).filter(AgInbox.state == INBOX_OPEN)
        if user_id is not None:
            query = query.filter(AgInbox.user_id == user_id)
        if kinds is not None:
            query = query.filter(AgInbox.kind.in_(list(kinds)))
        if conversation_id is not None:
            query = query.filter(AgInbox.conversation_id == conversation_id)
        if routine_id is not None:
            query = query.filter(AgInbox.routine_id == routine_id)
        if run_id is not None:
            query = query.filter(AgInbox.run_id == run_id)
        if request_id is not None:
            query = query.filter(AgInbox.request_id == request_id)
        if link is not None:
            query = query.filter(AgInbox.link == link)
        if created_before is not None:
            query = query.filter(AgInbox.created_at < created_before)
        ids = [int(item_id) for (item_id,) in query.all()]
        if not ids:
            db_session.rollback()
            return []
        settled = []
        for item_id in ids:
            changed = (
                db_session.query(AgInbox)
                .filter(AgInbox.id == item_id, AgInbox.state == INBOX_OPEN)
                .update(
                    {
                        AgInbox.state: INBOX_SETTLED,
                        AgInbox.settled_at: utcnow(),
                        AgInbox.settled_by: by,
                        AgInbox.outcome: outcome[:300] if outcome else None,
                    },
                    synchronize_session=False,
                )
            )
            if changed:
                settled.append(item_id)
        db_session.commit()
        return settled
    except Exception:
        db_session.rollback()
        logger.exception("Could not settle inbox items")
        return []


@dataclass(frozen=True, slots=True)
class InboxListing:
    """The newest open items, and how many are open: what needs the trader now."""

    rows: list[dict]
    count: int


def inbox_of(user_id: str) -> InboxListing | None:
    """The trader's open items, newest first, read on ``ix_ag_inbox_open``; None when the read failed."""
    try:
        open_items = db_session.query(AgInbox).filter(
            AgInbox.user_id == user_id, AgInbox.state == INBOX_OPEN
        )
        rows = (
            open_items.outerjoin(AgConversation, AgConversation.id == AgInbox.conversation_id)
            .add_columns(AgConversation.surface, AgConversation.opened_on)
            .order_by(AgInbox.id.desc())
            .limit(INBOX_LISTED)
            .all()
        )
        return InboxListing(
            rows=[
                inbox_item_to_dict(row, answered_on(surface, opened_on))
                for row, surface, opened_on in rows
            ],
            count=int(open_items.with_entities(func.count(AgInbox.id)).scalar() or 0),
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read an inbox")
        return None


def has_open_approval(conversation_id: int) -> bool:
    """Whether a call in this chat still waits in the Inbox for the trader's
    approval. True when it cannot be read."""
    try:
        return (
            db_session.query(AgInbox.id)
            .filter(
                AgInbox.conversation_id == conversation_id,
                AgInbox.kind == "approval",
                AgInbox.state == INBOX_OPEN,
            )
            .first()
            is not None
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the open approvals of chat %s", conversation_id)
        return True


def open_items_in(conversation_id: int, user_id: str) -> list[dict]:
    """The open items of one chat, oldest first: what its cards may still be answered on."""
    try:
        rows = (
            db_session.query(AgInbox)
            .filter(
                AgInbox.conversation_id == conversation_id,
                AgInbox.user_id == user_id,
                AgInbox.state == INBOX_OPEN,
            )
            .order_by(AgInbox.id)
            .all()
        )
        return [inbox_item_to_dict(row) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the open items of chat %s", conversation_id)
        return []


def end_open_approvals(outcome: str) -> list[dict]:
    """Settle every open approval at start: their calls ended with the process. The items ended."""
    try:
        rows = (
            db_session.query(AgInbox)
            .filter(AgInbox.kind == "approval", AgInbox.state == INBOX_OPEN)
            .all()
        )
        ended = [inbox_item_to_dict(row) for row in rows]
        for row in rows:
            row.state = INBOX_SETTLED
            row.settled_at = utcnow()
            row.settled_by = "restart"
            row.outcome = outcome[:300]
        db_session.commit()
        return ended
    except Exception:
        db_session.rollback()
        logger.exception("Could not end the approvals open at start")
        return []


def fail_interrupted_check_backs(outcome: str) -> int:
    """Fail every check-back a stop caught while starting; how many there were."""
    try:
        failed = (
            db_session.query(AgCheckBack)
            .filter(AgCheckBack.status == "starting")
            .update(
                {
                    AgCheckBack.status: "failed",
                    AgCheckBack.outcome: outcome[:300],
                    AgCheckBack.ended_at: utcnow(),
                },
                synchronize_session=False,
            )
        )
        db_session.commit()
        return int(failed)
    except Exception:
        db_session.rollback()
        logger.exception("Could not fail the interrupted check-backs")
        return 0


ROUTINES_PER_BOT = 20
ROUTINE_NOT_FOUND = "Routine not found"
ROUTINE_CHANGED = "The routine changed after it was read, so nothing was changed. Read it again."
ROUTINE_CHANGED_SINCE = "It changed since, so it can't be undone here."
ROUTINE_RUN_STATUSES = ("waiting", "starting", "started", "ran", "failed", "missed", "skipped")
ROUTINE_KINDS = ("ai", "code", "check")
ROUTINE_TRIGGERS = ("schedule", "webhook", "event")
ROUTINE_RUN_SOURCES = ("schedule", "manual", "webhook", "event")
#: The run sources an outside call or event starts.
CALLED_SOURCES = ("webhook", "event")
#: The newest runs a routine keeps.
ROUTINE_RUNS_KEPT = 200
#: How long a call's or event's run counts against its routine's hourly limit.
CALL_LIMIT_WINDOW = timedelta(hours=1)
#: The runs not yet started; trimming the history never takes one.
OPEN_RUN_STATUSES = ("waiting", "starting")
#: The runs that count against a routine's daily limit on AI runs.
AI_RUN_STATUSES = ("waiting", "starting", "started")
#: How long a run the daily limit counts is kept from trimming: longer than an IST day.
AI_RUN_WINDOW = timedelta(hours=24)


def routine_to_dict(row: AgRoutine) -> dict:
    trigger = row.trigger or "schedule"
    return {
        "id": row.id,
        "bot_id": row.bot_id,
        "name": row.name,
        "task": row.task,
        "trigger": trigger,
        "schedule": row.schedule if trigger == "schedule" else None,
        "event": row.event if trigger == "event" else None,
        "has_address": row.webhook_hash is not None,
        "enabled": bool(row.enabled),
        "options": row.options or {},
        "kind": row.kind or "ai",
        "code": row.code,
        "check": row.check_spec if row.kind == "check" else None,
        "check_read_at": (row.check_state or {}).get("at") if row.kind == "check" else None,
        "time_limit": row.time_limit,
        "code_approved": _code_approved(row),
        "ai_runs_per_day": row.ai_runs_per_day or ROUTINE_AI_RUNS_PER_DAY,
        "runs_left": row.runs_left,
        "failures": row.failures or 0,
        "delivery_error": row.delivery_error,
        "delivery_failed_at": _iso(row.delivery_failed_at),
        "undo": sorted(row.undo["before"]) if row.undo else None,
        "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at),
    }


def routine_run_to_dict(row: AgRoutineRun) -> dict:
    return {
        "id": row.id,
        "routine_id": row.routine_id,
        "scheduled_for": _iso(row.scheduled_for),
        "status": row.status,
        "manual": bool(row.manual),
        "source": row.source or ("manual" if row.manual else "schedule"),
        "conversation_id": row.conversation_id,
        "outcome": row.outcome,
        "times": row.times or 1,
        "first_for": _iso(row.first_for),
        "started_at": _iso(row.started_at),
        "ai": row.ai is not False,
        "output": row.output,
        "errors": row.errors,
        "duration_ms": row.duration_ms,
        "orders": row.orders or [],
        "report": row.report,
        "report_to": row.report_to,
        "finished_at": _iso(row.finished_at),
        "sent": row.sent or {},
        "created_at": _iso(row.created_at),
    }


def code_digest(code: str | None) -> str | None:
    """The SHA-256 of a routine's code, as ``approved_code`` keeps it; None for none."""
    if not code:
        return None
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _code_approved(row: AgRoutine) -> bool:
    return row.approved_code is not None and code_digest(row.code) == row.approved_code


def _owned_routine(routine_id: int, user_id: str) -> AgRoutine | None:
    return (
        db_session.query(AgRoutine)
        .filter(AgRoutine.id == routine_id, AgRoutine.user_id == user_id)
        .first()
    )


def routine_trades_alone(routine_id: int, user_id: str) -> bool:
    """Whether the trader's routine exists, is on, and still may trade on its own; False when
    unreadable.

    Read as columns, never as a row this thread's session already holds, so a
    pause or a switch turned off in another thread counts at once.
    """
    try:
        found = (
            db_session.query(AgRoutine.enabled, AgRoutine.options)
            .filter(AgRoutine.id == routine_id, AgRoutine.user_id == user_id)
            .first()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read whether routine %s trades on its own", routine_id)
        return False
    if found is None or not found[0] or not isinstance(found[1], dict):
        return False
    return found[1].get("may_trade") is True and found[1].get("trading_enabled") is True


def _same_bot(column: Any, bot_id: int | None) -> Any:
    return column.is_(None) if bot_id is None else column == bot_id


def list_routines(user_id: str, bot_id: int | None) -> list[dict] | None:
    """A bot's routines, oldest first; None when the read failed."""
    try:
        rows = (
            db_session.query(AgRoutine)
            .filter(AgRoutine.user_id == user_id, _same_bot(AgRoutine.bot_id, bot_id))
            .order_by(AgRoutine.id)
            .all()
        )
        return [routine_to_dict(row) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the routines of bot %s", bot_id)
        return None


def list_user_routines(user_id: str) -> list[dict] | None:
    """Every routine of ``user_id``, whichever bot it belongs to, oldest first; None when the read failed."""
    try:
        rows = (
            db_session.query(AgRoutine)
            .filter(AgRoutine.user_id == user_id)
            .order_by(AgRoutine.id)
            .all()
        )
        return [routine_to_dict(row) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the routines of %s", user_id)
        return None


def get_routine(routine_id: int, user_id: str) -> dict | None:
    try:
        row = _owned_routine(routine_id, user_id)
        return routine_to_dict(row) if row is not None else None
    except Exception:
        db_session.rollback()
        logger.exception("Could not read routine %s", routine_id)
        return None


def shown_routine(routine_id: int, user_id: str | None, bot_id: int | None) -> dict | None:
    """A routine of ``user_id``'s bot ``bot_id`` as an approval card names it.

    None when it is another user's or another bot's, gone, or unread, or when
    the owner is unknown, so a card never shows a routine the chat may not touch.
    """
    if not user_id:
        return None
    try:
        row = _owned_routine(routine_id, user_id)
        if row is None or row.bot_id != bot_id:
            return None
        return routine_to_dict(row)
    except Exception:
        db_session.rollback()
        logger.exception("Could not read routine %s for its approval card", routine_id)
        return None


def chat_owner(conversation_id: object) -> tuple[str | None, int | None]:
    """The user and bot of a chat; ``(None, None)`` when it is gone or cannot be read."""
    if isinstance(conversation_id, str) and conversation_id.isdigit():
        conversation_id = int(conversation_id)
    return _owner(conversation_id)


def create_routine(
    user_id: str, bot_id: int | None, values: Mapping[str, Any]
) -> tuple[dict | None, str | None]:
    """Store a routine of ``values``, already checked.

    ``values``: name, task, trigger, schedule or event, enabled, options,
    ``ai_runs_per_day`` and ``runs_left``, ``webhook_hash`` for a webhook
    routine, and ``kind`` with its ``code``, ``check_spec``, ``time_limit``
    and ``approved_code``.

    Returns:
        ``(payload, error)``. Exactly one of the two is not None.
    """
    try:
        count = (
            db_session.query(AgRoutine)
            .filter(AgRoutine.user_id == user_id, _same_bot(AgRoutine.bot_id, bot_id))
            .count()
        )
        if count >= ROUTINES_PER_BOT:
            return None, f"A bot has at most {ROUTINES_PER_BOT} routines."
        row = AgRoutine(
            user_id=user_id,
            bot_id=bot_id,
            name=values["name"],
            task=values["task"],
            search_words=values.get("search_words") or None,
            trigger=values.get("trigger", "schedule"),
            schedule=dict(values.get("schedule") or {}),
            event=dict(values["event"]) if values.get("event") else None,
            webhook_hash=values.get("webhook_hash"),
            enabled=bool(values.get("enabled", True)),
            options=dict(values.get("options") or {}) or None,
            kind=values.get("kind", "ai"),
            code=values.get("code"),
            check_spec=values.get("check_spec"),
            time_limit=values.get("time_limit"),
            approved_code=values.get("approved_code"),
            ai_runs_per_day=values.get("ai_runs_per_day", ROUTINE_AI_RUNS_PER_DAY),
            runs_left=values.get("runs_left"),
        )
        db_session.add(row)
        db_session.commit()
        return routine_to_dict(row), None
    except Exception:
        db_session.rollback()
        logger.exception("Could not store a routine for bot %s", bot_id)
        return None, "Could not store the routine"


_ROUTINE_FIELDS = (
    "name",
    "task",
    "search_words",
    "schedule",
    "event",
    "enabled",
    "options",
    "ai_runs_per_day",
    "runs_left",
    "code",
    "check_spec",
    "time_limit",
    "approved_code",
)
_UNDOABLE_FIELDS = (
    "name",
    "task",
    "search_words",
    "schedule",
    "event",
    "enabled",
    "options",
    "ai_runs_per_day",
    "code",
    "check_spec",
    "time_limit",
    "approved_code",
)


def update_routine(
    routine_id: int,
    user_id: str,
    values: Mapping[str, Any],
    *,
    undoable: bool = False,
    unchanged: Callable[[dict], bool] | None = None,
) -> tuple[dict | None, str | None]:
    """Change a routine's fields in ``values``, already checked; any change ends a run of failures.

    A schedule sent unchanged keeps the runs it has left, and turning on a
    routine whose schedule made all its runs starts them again. A request that
    changes nothing writes nothing, so what undo holds stays.

    Args:
        routine_id: The routine.
        user_id: Its owner.
        values: The checked fields to set, and ``due_from``, the moment the
            change is asked, kept when it turns the routine on or changes its
            schedule.
        undoable: Keep the fields this change replaces that a person edits,
            so the Automations page can put them back, with whether the change
            left the routine on and the runs it had left before it, which undo
            compares and never writes back. Any other change forgets them.
        unchanged: Given the routine as this write reads it, False when it is no
            longer the routine the change was worked out from; the change is
            then not made.

    Returns:
        ``(payload, error)``: :data:`ROUTINE_NOT_FOUND` for no such routine,
        :data:`ROUTINE_CHANGED` when ``unchanged`` says no.
    """
    try:
        row = _owned_routine(routine_id, user_id)
        if row is None:
            return None, ROUTINE_NOT_FOUND
        if unchanged is not None and not unchanged(routine_to_dict(row)):
            db_session.rollback()
            return None, ROUTINE_CHANGED
        if "schedule" in values and values["schedule"] == row.schedule:
            values = {key: value for key, value in values.items() if key != "runs_left"}
        before = {field: getattr(row, field) for field in _ROUTINE_FIELDS}
        for field in _ROUTINE_FIELDS:
            if field in values:
                setattr(row, field, values[field])
        if values.get("enabled") is True and row.runs_left == 0 and "runs_left" not in values:
            row.runs_left = (row.schedule or {}).get("repeat") or None
        changed = {field for field in _ROUTINE_FIELDS if getattr(row, field) != before[field]}
        if not changed:
            db_session.rollback()
            return routine_to_dict(row), None
        if row.enabled and (not before["enabled"] or "schedule" in changed):
            row.due_from = values.get("due_from") or utcnow()
        if "check_spec" in changed:
            row.check_state = None
        replaced = {field: before[field] for field in _UNDOABLE_FIELDS if field in changed}
        row.failures = 0
        row.failed_at = None
        row.updated_at = utcnow()
        row.undo = (
            {
                "before": replaced,
                "at": _iso(row.updated_at),
                "on": row.enabled,
                "left": before["runs_left"],
            }
            if undoable and replaced
            else None
        )
        db_session.commit()
        return routine_to_dict(row), None
    except Exception:
        db_session.rollback()
        logger.exception("Could not change routine %s", routine_id)
        return None, "Could not change the routine"


def routine_undo(routine_id: int, user_id: str) -> tuple[dict | None, dict | None]:
    """``(routine, undo)``: the routine and what the page's last change replaced, or None."""
    try:
        row = _owned_routine(routine_id, user_id)
        if row is None:
            return None, None
        return routine_to_dict(row), row.undo
    except Exception:
        db_session.rollback()
        logger.exception("Could not read routine %s", routine_id)
        return None, None


def undoable_before(undo: Mapping[str, Any]) -> dict[str, Any]:
    """The fields a page change replaced that undo may write back."""
    return {field: value for field, value in undo["before"].items() if field in _UNDOABLE_FIELDS}


def scheduled_runs_since(routine_id: int, since: datetime) -> int | None:
    """How many of a routine's due times the clock took since ``since``; None when unread."""
    try:
        return int(
            db_session.query(func.count(AgRoutineRun.id))
            .filter(
                AgRoutineRun.routine_id == routine_id,
                AgRoutineRun.source == "schedule",
                AgRoutineRun.created_at >= since.astimezone(UTC).replace(tzinfo=None),
            )
            .scalar()
            or 0
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not count the runs of routine %s", routine_id)
        return None


def undo_routine_change(
    routine_id: int,
    user_id: str,
    undo: Mapping[str, Any],
    values: Mapping[str, Any],
    *,
    enabled: bool,
    runs_left: int | None,
) -> tuple[dict | None, str | None]:
    """Write ``values`` back, only while the routine is as ``undo``'s change left it.

    The write is one compare-and-set on ``updated_at``, a kept ``undo`` and the
    switch and runs left as the caller read them, so neither a change nor a run
    the clock counts after the read is ever overwritten. ``values`` may carry
    ``due_from``, the moment undo is asked, kept when it turns the routine on
    or puts back a schedule.

    Returns:
        ``(payload, error)``: :data:`ROUTINE_CHANGED_SINCE` when it changed since.
    """
    try:
        written = {field: value for field, value in values.items() if field in _ROUTINE_FIELDS}
        if "schedule" in written or written.get("enabled") is True:
            written["due_from"] = values.get("due_from") or utcnow()
        if "check_spec" in written:
            written["check_state"] = None
        changed_at = datetime.fromisoformat(undo["at"]).replace(tzinfo=None)
        left_as_read = (
            AgRoutine.runs_left.is_(None) if runs_left is None else AgRoutine.runs_left == runs_left
        )
        restored = (
            db_session.query(AgRoutine)
            .filter(
                AgRoutine.id == routine_id,
                AgRoutine.user_id == user_id,
                AgRoutine.undo.isnot(None),
                AgRoutine.updated_at == changed_at,
                AgRoutine.enabled.is_(enabled),
                left_as_read,
            )
            .update(
                {
                    **{getattr(AgRoutine, field): value for field, value in written.items()},
                    AgRoutine.undo: None,
                    AgRoutine.failures: 0,
                    AgRoutine.failed_at: None,
                    AgRoutine.updated_at: utcnow(),
                },
                synchronize_session=False,
            )
        )
        if restored != 1:
            db_session.rollback()
            return None, ROUTINE_CHANGED_SINCE
        db_session.commit()
        row = _owned_routine(routine_id, user_id)
        return (routine_to_dict(row), None) if row is not None else (None, ROUTINE_NOT_FOUND)
    except Exception:
        db_session.rollback()
        logger.exception("Could not undo the change to routine %s", routine_id)
        return None, "Could not undo the change"


def routine_search_words(routine_id: int, user_id: str) -> str:
    """The trader's own words a routine's runs search with; empty when it has none."""
    try:
        row = _owned_routine(routine_id, user_id)
        return (row.search_words or "") if row is not None else ""
    except Exception:
        db_session.rollback()
        logger.exception("Could not read routine %s", routine_id)
        return ""


def delete_routine(
    routine_id: int, user_id: str, *, unchanged: Callable[[dict], bool] | None = None
) -> tuple[bool, str | None]:
    """Delete a routine and its runs.

    Args:
        unchanged: Given the routine as this delete reads it, False when it is
            no longer what the trader approved deleting; it is then kept.

    Returns:
        ``(deleted, error)``: :data:`ROUTINE_CHANGED` when ``unchanged`` says no.
    """
    try:
        row = _owned_routine(routine_id, user_id)
        if row is None:
            return False, ROUTINE_NOT_FOUND
        if unchanged is not None and not unchanged(routine_to_dict(row)):
            db_session.rollback()
            return False, ROUTINE_CHANGED
        db_session.query(AgRoutineRun).filter(AgRoutineRun.routine_id == routine_id).delete(
            synchronize_session=False
        )
        db_session.delete(row)
        db_session.commit()
        return True, None
    except Exception:
        db_session.rollback()
        logger.exception("Could not delete routine %s", routine_id)
        return False, "Could not delete the routine"


@dataclass(frozen=True, slots=True)
class ScheduledRoutine:
    """An enabled routine, as the clock reads it."""

    id: int
    user_id: str
    bot_id: int | None
    name: str
    task: str
    schedule: dict[str, Any]
    options: dict[str, Any]
    failures: int
    failed_at: datetime | None
    created_at: datetime
    #: The newest scheduled time it has a run for; None before its first.
    last_scheduled: datetime | None
    search_words: str = ""
    ai_runs_per_day: int = ROUTINE_AI_RUNS_PER_DAY
    #: When a change last turned it on or changed its schedule; see :class:`AgRoutine`.
    due_from: datetime | None = None
    kind: str = "ai"


def _live_bot() -> Any:
    return or_(
        AgRoutine.bot_id.is_(None),
        AgRoutine.bot_id.in_(db_session.query(AgBot.id).filter(AgBot.archived.is_(False))),
    )


def _switch_now(key: str, default: bool) -> bool:
    """A boolean setting read from the database now, past the settings cache.

    Raises:
        SQLAlchemyError: The read failed, so the caller starts nothing.
    """
    raw = db_session.query(AgSetting.value).filter(AgSetting.key == key).scalar()
    return default if raw is None else raw.strip().lower() in ("true", "1", "yes", "on")


def _running_bot() -> Any:
    """Routines whose bot is not archived and has its automations on; none under Pause all.

    Raises:
        SQLAlchemyError: A switch could not be read.
    """
    return _automations_on(AgRoutine.bot_id, AgBot.archived.is_(False))


def _automations_on(bot_column: Any, *bot_criteria: Any) -> Any:
    """Rows whose bot, matching ``bot_criteria``, has its automations on; none under Pause all.

    Raises:
        SQLAlchemyError: A switch could not be read.
    """
    if _switch_now(SETTING_AUTOMATIONS_PAUSED, False):
        return false()
    switched_on = db_session.query(AgBot.id).filter(AgBot.automations_on.is_(True), *bot_criteria)
    own = bot_column.in_(switched_on)
    if _builtin_automations_now():
        return or_(bot_column.is_(None), own)
    return own


def _builtin_automations_now() -> bool:
    """The built-in bot's "Automations on", read now.

    Raises:
        SQLAlchemyError: The read failed.
    """
    return bool(builtin_bot().automations_on)


def bot_automations_on(bot_id: int | None) -> bool:
    """Whether bot ``bot_id``'s work may start now; False when a switch cannot be read."""
    try:
        return automations_on_now(bot_id)
    except SQLAlchemyError:
        db_session.rollback()
        logger.exception("Could not read the automation switches of bot %s", bot_id)
        return False


def _held_check_backs_resumed(*criteria: Any) -> None:
    """Count the lateness of check-backs a switch held from now, so none is missed for it."""
    now = utcnow()
    db_session.query(AgCheckBack).filter(
        AgCheckBack.status == "pending", AgCheckBack.due_at <= now, *criteria
    ).update({AgCheckBack.resumed_at: now}, synchronize_session=False)


def automations_on_now(bot_id: int | None) -> bool:
    """Whether bot ``bot_id``'s routines may start runs now: its switch on and Pause all off.

    Raises:
        SQLAlchemyError: A switch could not be read.
    """
    if _switch_now(SETTING_AUTOMATIONS_PAUSED, False):
        return False
    if bot_id is None:
        return _builtin_automations_now()
    found = db_session.query(AgBot.automations_on).filter(AgBot.id == bot_id).scalar()
    return bool(found)


def automations_paused() -> bool:
    """Whether Pause all is on."""
    return get_bool_setting(SETTING_AUTOMATIONS_PAUSED, False)


def _due_from_now(*criteria: Any) -> None:
    """Start the clock's look at now for the routines on that match, so no missed time runs late."""
    db_session.query(AgRoutine).filter(AgRoutine.enabled.is_(True), *criteria).update(
        {AgRoutine.due_from: utcnow()}, synchronize_session=False
    )
    db_session.commit()


def set_automations_paused(paused: bool) -> bool:
    """Turn Pause all on or off; True when the switch now says ``paused``.

    Each routine and bot keeps its own switch. Resuming first moves the clock
    past the times missed while paused.
    """
    try:
        if not paused and automations_paused():
            _held_check_backs_resumed()
            _due_from_now()
    except Exception:
        db_session.rollback()
        logger.exception("Could not move the routines past the times missed under Pause all")
        return False
    return set_bool_setting(SETTING_AUTOMATIONS_PAUSED, paused)


def _last_chat(routine_id: int) -> int | None:
    """The chat of a routine's newest run that started, to keep two from overlapping."""
    return (
        db_session.query(AgRoutineRun.conversation_id)
        .filter(AgRoutineRun.routine_id == routine_id, AgRoutineRun.status == "started")
        .order_by(AgRoutineRun.id.desc())
        .limit(1)
        .scalar()
    )


def scheduled_routines() -> list[ScheduledRoutine]:
    """Every enabled scheduled routine whose bot is not archived and has its automations
    on; none under Pause all or when a switch cannot be read."""
    try:
        rows = (
            db_session.query(AgRoutine)
            .filter(
                AgRoutine.enabled.is_(True),
                AgRoutine.trigger == "schedule",
                or_(AgRoutine.runs_left.is_(None), AgRoutine.runs_left > 0),
                _running_bot(),
            )
            .all()
        )
        found = []
        for row in rows:
            last = (
                db_session.query(func.max(AgRoutineRun.scheduled_for))
                .filter(AgRoutineRun.routine_id == row.id, AgRoutineRun.manual.is_(False))
                .scalar()
            )
            found.append(
                ScheduledRoutine(
                    id=row.id,
                    user_id=row.user_id,
                    bot_id=row.bot_id,
                    name=row.name,
                    task=row.task,
                    schedule=dict(row.schedule or {}),
                    options=dict(row.options or {}),
                    failures=row.failures or 0,
                    failed_at=row.failed_at,
                    created_at=row.created_at,
                    last_scheduled=last,
                    search_words=row.search_words or "",
                    ai_runs_per_day=row.ai_runs_per_day or ROUTINE_AI_RUNS_PER_DAY,
                    due_from=row.due_from,
                    kind=row.kind or "ai",
                )
            )
        return found
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the scheduled routines")
        return []


def _after_newest_run(routine_id: int, asked: datetime) -> datetime:
    """``asked``, or just after the routine's newest run when that is not before it.

    Windows reads the clock about every 15 ms, so two calls in one tick read
    the same time, and a run is unique on its routine and its time.
    """
    newest = (
        db_session.query(func.max(AgRoutineRun.scheduled_for))
        .filter(AgRoutineRun.routine_id == routine_id)
        .scalar()
    )
    if newest is None or newest < asked:
        return asked
    return newest + timedelta(microseconds=1)


def claim_routine_run(
    routine_id: int,
    user_id: str,
    scheduled_for: datetime,
    status: str,
    *,
    manual: bool = False,
    outcome: str | None = None,
    source: str | None = None,
    delivery: str | None = None,
    opening: str | None = None,
    ai: bool = True,
) -> int | None:
    """Record a routine's run for ``scheduled_for``.

    Only a schedule's run is held to its time; any other is recorded just after
    the routine's newest run when one already has that time. ``ai`` is whether
    it is a turn of the bot; see :class:`AgRoutineRun`.

    Returns:
        The run's id; None when that schedule time, or that ``delivery``, already has one.
    """
    if status not in ROUTINE_RUN_STATUSES:
        raise ValueError(f"Unknown routine run status {status!r}")
    source = source or ("manual" if manual else "schedule")
    if source not in ROUTINE_RUN_SOURCES:
        raise ValueError(f"Unknown routine run source {source!r}")
    try:
        if source != "schedule":
            scheduled_for = _after_newest_run(routine_id, scheduled_for)
        row = AgRoutineRun(
            routine_id=routine_id,
            user_id=user_id,
            scheduled_for=scheduled_for,
            status=status,
            manual=source == "manual",
            source=source,
            delivery=delivery[:80] if delivery else None,
            opening=opening,
            outcome=outcome[:300] if outcome else None,
            ai=ai,
        )
        db_session.add(row)
        db_session.commit()
        run_id = int(row.id)
    except IntegrityError:
        db_session.rollback()
        return None
    except Exception:
        db_session.rollback()
        logger.exception("Could not record a run of routine %s", routine_id)
        return None
    _trim_runs(routine_id)
    return run_id


def _trim_runs(routine_id: int) -> None:
    try:
        kept = (
            db_session.query(AgRoutineRun.id)
            .filter(AgRoutineRun.routine_id == routine_id)
            .order_by(AgRoutineRun.id.desc())
            .offset(ROUTINE_RUNS_KEPT)
            .limit(1)
            .scalar()
        )
        if kept is None:
            return
        now = datetime.now(UTC).replace(tzinfo=None)
        last_started = (
            db_session.query(func.max(AgRoutineRun.id))
            .filter(AgRoutineRun.routine_id == routine_id, AgRoutineRun.status == "started")
            .scalar()
        )
        counted_for_the_hour = and_(
            AgRoutineRun.status != "skipped",
            AgRoutineRun.source.in_(CALLED_SOURCES),
            AgRoutineRun.created_at >= now - CALL_LIMIT_WINDOW,
        )
        counted_for_the_day = and_(
            AgRoutineRun.status.in_(AI_RUN_STATUSES),
            AgRoutineRun.ai.is_not(False),
            AgRoutineRun.source != "manual",
            _started_or_made() >= now - AI_RUN_WINDOW,
        )
        db_session.query(AgRoutineRun).filter(
            AgRoutineRun.routine_id == routine_id,
            AgRoutineRun.id <= kept,
            AgRoutineRun.id != (last_started or 0),
            AgRoutineRun.status.notin_(OPEN_RUN_STATUSES),
            not_(or_(counted_for_the_hour, counted_for_the_day)),
        ).delete(synchronize_session=False)
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not trim the runs of routine %s", routine_id)


@dataclass(frozen=True, slots=True)
class RunReport:
    """What a code run or a check printed and did; see :class:`AgRoutineRun`."""

    output: str = ""
    errors: str = ""
    duration_ms: int | None = None
    orders: tuple[dict[str, Any], ...] = ()


def settle_routine_run(
    run_id: int,
    routine_id: int,
    status: str,
    *,
    conversation_id: int | None = None,
    outcome: str | None = None,
    started_at: datetime | None = None,
    report: RunReport | None = None,
) -> int:
    """Record how a run went, and keep its routine's count of failures in a row.

    Returns:
        The routine's failures in a row after it; 0 when it could not be read.
    """
    if status not in ROUTINE_RUN_STATUSES:
        raise ValueError(f"Unknown routine run status {status!r}")
    settled: dict[Any, Any] = {
        AgRoutineRun.status: status,
        AgRoutineRun.conversation_id: conversation_id,
        AgRoutineRun.outcome: outcome[:300] if outcome else None,
        AgRoutineRun.opening: None,
        AgRoutineRun.started_at: started_at,
    }
    if report is not None:
        settled.update(
            {
                AgRoutineRun.output: report.output or None,
                AgRoutineRun.errors: report.errors or None,
                AgRoutineRun.duration_ms: report.duration_ms,
                AgRoutineRun.orders: list(report.orders) or None,
            }
        )
    try:
        db_session.query(AgRoutineRun).filter(AgRoutineRun.id == run_id).update(
            settled, synchronize_session=False
        )
        failed = status == "failed"
        db_session.query(AgRoutine).filter(AgRoutine.id == routine_id).update(
            {
                AgRoutine.failures: (AgRoutine.failures + 1) if failed else 0,
                AgRoutine.failed_at: utcnow() if failed else None,
            },
            synchronize_session=False,
        )
        failures = db_session.query(AgRoutine.failures).filter(AgRoutine.id == routine_id).scalar()
        db_session.commit()
        return int(failures or 0)
    except Exception:
        db_session.rollback()
        logger.exception("Could not record how run %s went", run_id)
        return 0


def fold_quiet_run(run_id: int, routine_id: int) -> None:
    """Join a scheduled run that finished quietly to the quiet run just before it.

    A quiet run is ``ran`` with no chat and no order call. When the routine's
    run before this one is a scheduled quiet run with the same outcome, that
    row takes this one's time and what it printed, and counts one more time;
    this one goes. A check every minute that finds nothing adds one row, not
    hundreds.
    """
    try:
        run = db_session.query(AgRoutineRun).filter(AgRoutineRun.id == run_id).first()
        if run is None or not _quiet(run):
            db_session.rollback()
            return
        before = (
            db_session.query(AgRoutineRun)
            .filter(AgRoutineRun.routine_id == routine_id, AgRoutineRun.id < run_id)
            .order_by(AgRoutineRun.id.desc())
            .first()
        )
        if before is None or not _quiet(before) or before.outcome != run.outcome:
            db_session.rollback()
            return
        moved = {
            "scheduled_for": run.scheduled_for,
            "output": run.output,
            "errors": run.errors,
            "duration_ms": run.duration_ms,
        }
        db_session.delete(run)
        db_session.flush()
        before.first_for = before.first_for or before.scheduled_for
        before.times = (before.times or 1) + 1
        for field, value in moved.items():
            setattr(before, field, value)
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not join run %s to the one before it", run_id)


def _quiet(run: AgRoutineRun) -> bool:
    return (
        run.status == "ran"
        and run.source == "schedule"
        and run.conversation_id is None
        and not run.orders
    )


def wake_routine_run(run_id: int, report: RunReport) -> None:
    """Record that a check's run woke the bot, so the daily limit counts it, and what it found."""
    try:
        db_session.query(AgRoutineRun).filter(AgRoutineRun.id == run_id).update(
            {
                AgRoutineRun.ai: True,
                AgRoutineRun.output: report.output or None,
                AgRoutineRun.errors: report.errors or None,
                AgRoutineRun.duration_ms: report.duration_ms,
            },
            synchronize_session=False,
        )
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not mark run %s as a turn of the bot", run_id)


@dataclass(frozen=True, slots=True)
class RoutineWork:
    """What a code run or a check needs of its routine, read when it runs."""

    id: int
    user_id: str
    bot_id: int | None
    kind: str
    code: str
    check_spec: dict[str, Any]
    check_state: dict[str, Any]
    time_limit: int | None
    options: dict[str, Any]
    code_approved: bool


def routine_work(routine_id: int) -> RoutineWork | None:
    """A code or check routine as its run reads it; None when it is gone or unread."""
    try:
        row = db_session.query(AgRoutine).filter(AgRoutine.id == routine_id).first()
        if row is None:
            return None
        return RoutineWork(
            id=row.id,
            user_id=row.user_id,
            bot_id=row.bot_id,
            kind=row.kind or "ai",
            code=row.code or "",
            check_spec=dict(row.check_spec or {}),
            check_state=dict(row.check_state or {}),
            time_limit=row.time_limit,
            options=dict(row.options or {}),
            code_approved=_code_approved(row),
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read routine %s for its run", routine_id)
        return None


def save_check_state(routine_id: int, url: str, state: Mapping[str, Any]) -> None:
    """Keep what a routine's page said, while it still watches ``url``."""
    try:
        row = db_session.query(AgRoutine).filter(AgRoutine.id == routine_id).first()
        if row is None or (row.check_spec or {}).get("url") != url:
            db_session.rollback()
            return
        row.check_state = dict(state)
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not keep what the page of routine %s said", routine_id)


def release_routine_run(run_id: int) -> None:
    """Give back a run's time that could not start yet, so it is tried again."""
    try:
        db_session.query(AgRoutineRun).filter(
            AgRoutineRun.id == run_id, AgRoutineRun.status == "starting"
        ).delete(synchronize_session=False)
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not give back run %s", run_id)


_FINISH_TRIES = 3


def finish_once_routine(routine_id: int, ran: Mapping[str, Any]) -> bool:
    """Turn off a one-time routine once its time has had its run, while ``ran`` is still its schedule.

    A change that gives it a new time while that run starts is kept: the
    switch is written by a compare-and-set on ``updated_at`` with the schedule
    as read, and read again when a change lands in between.

    Returns:
        Whether it was turned off.
    """
    try:
        for _ in range(_FINISH_TRIES):
            row = db_session.query(AgRoutine).filter(AgRoutine.id == routine_id).first()
            if row is None or row.schedule != ran:
                db_session.rollback()
                return False
            turned_off = (
                db_session.query(AgRoutine)
                .filter(AgRoutine.id == routine_id, AgRoutine.updated_at == row.updated_at)
                .update({AgRoutine.enabled: False}, synchronize_session=False)
            )
            db_session.commit()
            if turned_off == 1:
                return True
        logger.warning("Routine %s kept changing, so its run left it on", routine_id)
        return False
    except Exception:
        db_session.rollback()
        logger.exception("Could not turn off routine %s", routine_id)
        return False


def spend_routine_run(routine_id: int) -> None:
    """Count down a routine's runs left after a scheduled run started; the last turns it off."""
    try:
        db_session.query(AgRoutine).filter(
            AgRoutine.id == routine_id, AgRoutine.runs_left > 0
        ).update({AgRoutine.runs_left: AgRoutine.runs_left - 1}, synchronize_session=False)
        db_session.query(AgRoutine).filter(
            AgRoutine.id == routine_id, AgRoutine.runs_left == 0
        ).update({AgRoutine.enabled: False}, synchronize_session=False)
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not count down the runs of routine %s", routine_id)


def skip_routine_time(
    routine_id: int, user_id: str, scheduled_for: datetime, outcome: str
) -> int | None:
    """Record a scheduled time that did not run, and why.

    When the routine's newest run is a scheduled time skipped for the same
    reason, this time joins it: a routine every minute behind a long run, or
    past its daily limit, adds one row and not hundreds.

    Returns:
        The run's id; None when the time could not be recorded.
    """
    outcome = outcome[:300]
    try:
        newest = (
            db_session.query(AgRoutineRun)
            .filter(AgRoutineRun.routine_id == routine_id)
            .order_by(AgRoutineRun.id.desc())
            .first()
        )
        joins = (
            newest is not None
            and newest.status == "skipped"
            and newest.source == "schedule"
            and newest.outcome == outcome
            and newest.scheduled_for < scheduled_for
        )
        if not joins:
            return claim_routine_run(routine_id, user_id, scheduled_for, "skipped", outcome=outcome)
        newest.first_for = newest.first_for or newest.scheduled_for
        newest.scheduled_for = scheduled_for
        newest.times = (newest.times or 1) + 1
        db_session.commit()
        return int(newest.id)
    except IntegrityError:
        db_session.rollback()
        return None
    except Exception:
        db_session.rollback()
        logger.exception("Could not record a skipped time of routine %s", routine_id)
        return None


def _started_or_made() -> Any:
    return func.coalesce(AgRoutineRun.started_at, AgRoutineRun.created_at)


def ai_runs_since(routine_id: int, since: datetime, *, waiting: bool = True) -> int | None:
    """How many AI runs of a routine count against the day that began at ``since``.

    A run counts on the day it started. With ``waiting``, so do the runs
    waiting or starting, whenever they came: each holds its place until it
    starts, and is then charged to the day it starts on. Run now never counts,
    nor does a run that is not a turn of the bot (``AgRoutineRun.ai``).

    Returns:
        The count; None when it could not be read.
    """
    started = and_(AgRoutineRun.status == "started", _started_or_made() >= since)
    counted = or_(started, AgRoutineRun.status.in_(OPEN_RUN_STATUSES)) if waiting else started
    try:
        return int(
            db_session.query(func.count(AgRoutineRun.id))
            .filter(
                AgRoutineRun.routine_id == routine_id,
                AgRoutineRun.source != "manual",
                AgRoutineRun.ai.is_not(False),
                counted,
            )
            .scalar()
            or 0
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not count the AI runs of routine %s", routine_id)
        return None


def mark_routine_capped(routine_id: int, day: str) -> bool:
    """Note that a routine reached its daily limit on ``day``; True only for the first note that day."""
    try:
        noted = (
            db_session.query(AgRoutine)
            .filter(
                AgRoutine.id == routine_id,
                or_(AgRoutine.capped_on.is_(None), AgRoutine.capped_on != day),
            )
            .update({AgRoutine.capped_on: day}, synchronize_session=False)
        )
        db_session.commit()
        return bool(noted)
    except Exception:
        db_session.rollback()
        logger.exception("Could not note the daily limit of routine %s", routine_id)
        return False


#: How a run reported: nothing new; waiting for its chat to be free; written; written
#: with a question; nothing to write.
RUN_REPORTS = ("quiet", "held", "posted", "asked", "none")
REPORT_CHARS = 8000


_special_chats = KeyedLocks(name="agent-special-chats")


def special_chat(
    user_id: str, bot_id: int | None, kind: str, title: str, routine_id: int | None = None
) -> int | None:
    """The bot's ``main`` chat, or a routine's ``results`` chat, made when it has none; its id.

    Finding and making it is one step per chat, so two callers never make two.
    """
    if kind not in ("main", "results"):
        raise ValueError(f"Not a chat a routine reports into: {kind!r}")
    with _special_chats.hold((user_id, bot_id, kind, routine_id)):
        return _find_or_make_chat(user_id, bot_id, kind, title, routine_id)


def _find_or_make_chat(
    user_id: str, bot_id: int | None, kind: str, title: str, routine_id: int | None
) -> int | None:
    try:
        query = db_session.query(AgConversation.id).filter(
            AgConversation.user_id == user_id,
            AgConversation.kind == kind,
            _same_bot(AgConversation.bot_id, bot_id),
        )
        if kind == "results":
            query = query.filter(AgConversation.routine_id == routine_id)
        found = query.order_by(AgConversation.id).first()
        if found is not None:
            db_session.rollback()
            return int(found[0])
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the %s chat of bot %s", kind, bot_id)
        return None
    made, _error = create_conversation(
        user_id, title=title[:300], bot_id=bot_id, kind=kind, routine_id=routine_id
    )
    return None if made is None else int(made["id"])


def mark_run_chat(conversation_id: int, routine_id: int) -> None:
    """Mark a chat as a routine run's own, which the sidebar leaves out."""
    try:
        db_session.query(AgConversation).filter(AgConversation.id == conversation_id).update(
            {AgConversation.kind: "run", AgConversation.routine_id: routine_id},
            synchronize_session=False,
        )
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not mark chat %s as a run's", conversation_id)


def run_of_chat(conversation_id: int) -> dict | None:
    """The routine run whose own chat this is, with its routine's name and options; None for none."""
    try:
        found = (
            db_session.query(AgRoutineRun, AgRoutine)
            .join(AgRoutine, AgRoutine.id == AgRoutineRun.routine_id)
            .filter(AgRoutineRun.conversation_id == conversation_id)
            .order_by(AgRoutineRun.id.desc())
            .first()
        )
        if found is None:
            db_session.rollback()
            return None
        run, routine = found
        return {
            **routine_run_to_dict(run),
            "user_id": run.user_id,
            "routine": routine_to_dict(routine),
        }
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the run of chat %s", conversation_id)
        return None


def record_run_report(
    run_id: int,
    report: str,
    *,
    text: str | None = None,
    question: str | None = None,
    report_to: int | None = None,
    finished_at: datetime | None = None,
) -> bool:
    """Record how a run reports, once: True only for the first end of its turn.

    ``question`` is what a ``NEEDS INPUT`` line asked, which its written report opens.
    """
    if report not in RUN_REPORTS:
        raise ValueError(f"Unknown run report {report!r}")
    try:
        changed = (
            db_session.query(AgRoutineRun)
            .filter(AgRoutineRun.id == run_id, AgRoutineRun.report.is_(None))
            .update(
                {
                    AgRoutineRun.report: report,
                    AgRoutineRun.report_text: text[:REPORT_CHARS] if text else None,
                    AgRoutineRun.report_question: question[:REPORT_CHARS] if question else None,
                    AgRoutineRun.report_to: report_to,
                    AgRoutineRun.finished_at: finished_at or utcnow(),
                },
                synchronize_session=False,
            )
        )
        db_session.commit()
        return bool(changed)
    except Exception:
        db_session.rollback()
        logger.exception("Could not record the report of run %s", run_id)
        return False


@dataclass(frozen=True)
class ComingQuestion:
    """A run's report question whose Inbox item is not open yet, and the bot that asks it."""

    bot_id: int | None


def coming_question(run_id: int, user_id: str) -> ComingQuestion | None:
    """The trader's run's report question still on its way: held for its chat, or written
    and its item not yet open; None for none or unreadable."""
    try:
        found = (
            db_session.query(AgRoutineRun.report, AgRoutineRun.report_question, AgRoutine.bot_id)
            .join(AgRoutine, AgRoutine.id == AgRoutineRun.routine_id)
            .filter(AgRoutineRun.id == run_id, AgRoutineRun.user_id == user_id)
            .first()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the question of run %s", run_id)
        return None
    if found is None or not found[1] or found[0] not in ("held", "posted"):
        return None
    return ComingQuestion(found[2])


def held_reports(conversation_id: int | None = None, limit: int = 50) -> list[dict]:
    """Reports waiting for their chat, in the order their runs finished."""
    try:
        query = (
            db_session.query(AgRoutineRun, AgRoutine)
            .join(AgRoutine, AgRoutine.id == AgRoutineRun.routine_id)
            .filter(AgRoutineRun.report == "held")
        )
        if conversation_id is not None:
            query = query.filter(AgRoutineRun.report_to == conversation_id)
        rows = query.order_by(AgRoutineRun.finished_at, AgRoutineRun.id).limit(limit).all()
        return [
            {
                **routine_run_to_dict(run),
                "user_id": run.user_id,
                "report_text": run.report_text,
                "report_question": run.report_question,
                "routine": routine_to_dict(routine),
            }
            for run, routine in rows
        ]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the held reports")
        return []


def mark_report_asked(run_id: int) -> None:
    """Mark a written report as one that asked, once its question's item is open."""
    try:
        db_session.query(AgRoutineRun).filter(
            AgRoutineRun.id == run_id, AgRoutineRun.report == "posted"
        ).update({AgRoutineRun.report: "asked"}, synchronize_session=False)
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not mark the report of run %s as asking", run_id)


def take_held_report(run_id: int, report: str) -> bool:
    """Move a held report to ``posted`` or ``asked`` before it is written: True for the taker."""
    if report not in ("posted", "asked", "none"):
        raise ValueError(f"Not a written report {report!r}")
    try:
        changed = (
            db_session.query(AgRoutineRun)
            .filter(AgRoutineRun.id == run_id, AgRoutineRun.report == "held")
            .update({AgRoutineRun.report: report}, synchronize_session=False)
        )
        db_session.commit()
        return bool(changed)
    except Exception:
        db_session.rollback()
        logger.exception("Could not take the report of run %s", run_id)
        return False


def retarget_held_report(run_id: int, conversation_id: int) -> bool:
    """Point a held report at another chat, as when its own was deleted: True when moved."""
    try:
        changed = (
            db_session.query(AgRoutineRun)
            .filter(AgRoutineRun.id == run_id, AgRoutineRun.report == "held")
            .update({AgRoutineRun.report_to: conversation_id}, synchronize_session=False)
        )
        db_session.commit()
        return bool(changed)
    except Exception:
        db_session.rollback()
        logger.exception("Could not move the report of run %s", run_id)
        return False


def report_written(run_id: int, message_id: int | None) -> None:
    """Keep the message a report was written as; None puts the report back to wait."""
    try:
        values: dict[Any, Any] = (
            {AgRoutineRun.report: "held"}
            if message_id is None
            else {AgRoutineRun.report_message: message_id}
        )
        db_session.query(AgRoutineRun).filter(AgRoutineRun.id == run_id).update(
            values, synchronize_session=False
        )
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not keep the message of run %s", run_id)


def reports_in(conversation_id: int, limit: int = 3, *, after_message: int = 0) -> list[dict]:
    """The newest reports written into a chat after the message ``after_message``,
    newest first, with their routine's name."""
    try:
        rows = (
            db_session.query(AgRoutineRun, AgRoutine.name)
            .join(AgRoutine, AgRoutine.id == AgRoutineRun.routine_id)
            .filter(
                AgRoutineRun.report_to == conversation_id,
                AgRoutineRun.report.in_(("posted", "asked")),
                AgRoutineRun.report_message.is_not(None),
                AgRoutineRun.report_message > after_message,
            )
            .order_by(AgRoutineRun.finished_at.desc(), AgRoutineRun.id.desc())
            .limit(limit)
            .all()
        )
        return [
            {
                "run_id": run.id,
                "routine": name,
                "text": run.report_text or "",
                "asked": run.report == "asked",
                "finished_at": run.finished_at,
            }
            for run, name in rows
        ]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the reports in chat %s", conversation_id)
        return []


def _in_order(order: Sequence[str]) -> Callable[[tuple[str, str]], tuple[int, str]]:
    rank = {channel: place for place, channel in enumerate(order)}
    return lambda entry: (rank.get(entry[0], len(rank)), entry[0])


def record_sent(
    run_id: int, routine_id: int, sent: Mapping[str, str], *, order: Sequence[str] = ()
) -> None:
    """Add how some "Also send to" channels took a run's report to what the run keeps.

    The routine's delivery error is then the run's failures in ``order``
    (channels it lacks last, by name), whichever channel finished first, unless
    a newer run of the routine has sends of its own: an older run's late
    failure never hides a newer one's success. A failed send is never a run
    failure. The caller holds the run's write, so two channels' outcomes are
    never added at once.
    """
    try:
        run = db_session.get(AgRoutineRun, run_id)
        merged = {**(run.sent or {}), **sent} if run is not None else dict(sent)
        if run is not None:
            run.sent = merged
        newer = (
            db_session.query(AgRoutineRun.sent)
            .filter(AgRoutineRun.routine_id == routine_id, AgRoutineRun.id > run_id)
            .all()
        )
        if not any(kept for (kept,) in newer):
            failures = [
                f"{channel}: {why}"
                for channel, why in sorted(merged.items(), key=_in_order(order))
                if why != "delivered"
            ]
            db_session.query(AgRoutine).filter(AgRoutine.id == routine_id).update(
                {
                    AgRoutine.delivery_error: "; ".join(failures)[:300] if failures else None,
                    AgRoutine.delivery_failed_at: utcnow() if failures else None,
                },
                synchronize_session=False,
            )
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not keep how run %s was sent", run_id)


def routine_runs(routine_id: int, user_id: str, limit: int = 50) -> list[dict] | None:
    """A routine's newest runs, newest first; None when the read failed."""
    try:
        rows = (
            db_session.query(AgRoutineRun)
            .filter(AgRoutineRun.routine_id == routine_id, AgRoutineRun.user_id == user_id)
            .order_by(AgRoutineRun.id.desc())
            .limit(limit)
            .all()
        )
        return [routine_run_to_dict(row) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the runs of routine %s", routine_id)
        return None


def fail_interrupted_routine_runs(outcome: str) -> int:
    """Fail every run a stop caught while starting; how many there were.

    A one-time routine whose time such a run took is turned off, as the run
    would have turned it off.
    """
    try:
        caught = {
            routine_id
            for (routine_id,) in db_session.query(AgRoutineRun.routine_id).filter(
                AgRoutineRun.status == "starting", AgRoutineRun.manual.is_(False)
            )
        }
        failed = (
            db_session.query(AgRoutineRun)
            .filter(AgRoutineRun.status == "starting")
            .update(
                {AgRoutineRun.status: "failed", AgRoutineRun.outcome: outcome[:300]},
                synchronize_session=False,
            )
        )
        for routine in db_session.query(AgRoutine).filter(AgRoutine.id.in_(caught)):
            if (routine.schedule or {}).get("kind") == "once":
                routine.enabled = False
        db_session.commit()
        return int(failed)
    except Exception:
        db_session.rollback()
        logger.exception("Could not fail the interrupted routine runs")
        return 0


@dataclass(frozen=True, slots=True)
class CalledRoutine:
    """A webhook or event routine, as a call or an event reads it."""

    id: int
    user_id: str
    bot_id: int | None
    name: str
    task: str
    trigger: str
    event: dict[str, Any]
    enabled: bool
    ai_runs_per_day: int = ROUTINE_AI_RUNS_PER_DAY
    kind: str = "ai"
    #: Its bot's automations are on and Pause all is off.
    automations_on: bool = True


def _called(row: AgRoutine) -> CalledRoutine:
    return CalledRoutine(
        id=row.id,
        user_id=row.user_id,
        bot_id=row.bot_id,
        name=row.name,
        task=row.task,
        trigger=row.trigger or "schedule",
        event=dict(row.event or {}),
        enabled=bool(row.enabled),
        ai_runs_per_day=row.ai_runs_per_day or ROUTINE_AI_RUNS_PER_DAY,
        kind=row.kind or "ai",
    )


def routine_last_chat(routine_id: int) -> int | None:
    """The chat of a routine's newest run that started, read now."""
    try:
        return _last_chat(routine_id)
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the last chat of routine %s", routine_id)
        return None


def routine_by_webhook(digest: str) -> CalledRoutine | None:
    """The webhook routine whose address token hashes to ``digest``, its bot not archived,
    with whether its bot's automations are on now."""
    try:
        row = (
            db_session.query(AgRoutine)
            .filter(
                AgRoutine.webhook_hash == digest,
                AgRoutine.trigger == "webhook",
                _live_bot(),
            )
            .first()
        )
        if row is None:
            return None
        return replace(_called(row), automations_on=automations_on_now(row.bot_id))
    except Exception:
        db_session.rollback()
        logger.exception("Could not read a webhook routine")
        return None


def event_routines(user_id: str, on: str) -> list[CalledRoutine]:
    """A trader's enabled event routines that wait for ``on``, their bots not archived and
    their automations on; none under Pause all or when a switch cannot be read."""
    try:
        rows = (
            db_session.query(AgRoutine)
            .filter(
                AgRoutine.user_id == user_id,
                AgRoutine.trigger == "event",
                AgRoutine.enabled.is_(True),
                _running_bot(),
            )
            .order_by(AgRoutine.id)
            .all()
        )
        return [_called(row) for row in rows if (row.event or {}).get("on") == on]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the event routines of one trader")
        return []


def set_routine_webhook(routine_id: int, user_id: str, digest: str) -> tuple[bool, str | None]:
    """Give a webhook routine a new address; the old one stops working at once."""
    try:
        row = _owned_routine(routine_id, user_id)
        if row is None:
            return False, ROUTINE_NOT_FOUND
        if (row.trigger or "schedule") != "webhook":
            return False, "Only a webhook routine has an address."
        row.webhook_hash = digest
        row.updated_at = utcnow()
        row.undo = None
        db_session.commit()
        return True, None
    except Exception:
        db_session.rollback()
        logger.exception("Could not replace the address of routine %s", routine_id)
        return False, "Could not replace the address"


def routine_runs_delivered_as(routine_id: int, prefix: str) -> list[tuple[int, str]]:
    """The newest runs whose delivery starts with ``prefix``, as ``(id, delivery)``."""
    try:
        rows = (
            db_session.query(AgRoutineRun.id, AgRoutineRun.delivery)
            .filter(
                AgRoutineRun.routine_id == routine_id,
                AgRoutineRun.delivery.startswith(prefix, autoescape=True),
            )
            .order_by(AgRoutineRun.id.desc())
            .limit(10)
            .all()
        )
        return [(int(row.id), str(row.delivery)) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the runs of routine %s", routine_id)
        return []


def routine_run_for_delivery(routine_id: int, delivery: str) -> int | None:
    """The run a call or event delivered as ``delivery`` already has, if any."""
    try:
        return (
            db_session.query(AgRoutineRun.id)
            .filter(AgRoutineRun.routine_id == routine_id, AgRoutineRun.delivery == delivery[:80])
            .scalar()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the runs of routine %s", routine_id)
        return None


def called_runs_since(routine_id: int, since: datetime) -> int:
    """How many calls or events a routine took on since ``since``, the skipped ones aside."""
    try:
        return int(
            db_session.query(func.count(AgRoutineRun.id))
            .filter(
                AgRoutineRun.routine_id == routine_id,
                AgRoutineRun.source.in_(CALLED_SOURCES),
                AgRoutineRun.status != "skipped",
                AgRoutineRun.created_at >= since,
            )
            .scalar()
            or 0
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not count the calls of routine %s", routine_id)
        return 0


def routine_run_open(routine_id: int) -> bool:
    """Whether a run of the routine waits for the clock or is starting now."""
    try:
        return (
            db_session.query(AgRoutineRun.id)
            .filter(
                AgRoutineRun.routine_id == routine_id,
                AgRoutineRun.status.in_(OPEN_RUN_STATUSES),
            )
            .first()
            is not None
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the open runs of routine %s", routine_id)
        return True


@dataclass(frozen=True, slots=True)
class WaitingRun:
    """A call or event's run the clock has yet to start, with its routine."""

    id: int
    routine_id: int
    user_id: str
    bot_id: int | None
    name: str
    task: str
    options: dict[str, Any]
    scheduled_for: datetime
    source: str
    opening: str
    created_at: datetime
    enabled: bool
    bot_live: bool
    #: The routine's own, never words from the call or event.
    search_words: str = ""
    ai_runs_per_day: int = ROUTINE_AI_RUNS_PER_DAY
    kind: str = "ai"
    #: Its bot's automations are on and Pause all is off.
    automations_on: bool = True


def waiting_routine_runs() -> list[WaitingRun]:
    """Every run waiting for the clock, oldest first."""
    try:
        rows = (
            db_session.query(AgRoutineRun, AgRoutine)
            .join(AgRoutine, AgRoutine.id == AgRoutineRun.routine_id)
            .filter(AgRoutineRun.status == "waiting")
            .order_by(AgRoutineRun.id)
            .all()
        )
        bot_ids = {routine.bot_id for _, routine in rows if routine.bot_id}
        archived = {
            bot_id
            for (bot_id,) in db_session.query(AgBot.id).filter(
                AgBot.id.in_(bot_ids), AgBot.archived.is_(True)
            )
        }
        switched_off = {
            bot_id
            for (bot_id,) in db_session.query(AgBot.id).filter(
                AgBot.id.in_(bot_ids), AgBot.automations_on.is_(False)
            )
        }
        paused_all = bool(rows) and _switch_now(SETTING_AUTOMATIONS_PAUSED, False)
        builtin_on = not rows or _builtin_automations_now()

        def automations_on(bot_id: int | None) -> bool:
            if paused_all:
                return False
            return builtin_on if bot_id is None else bot_id not in switched_off

        return [
            WaitingRun(
                id=run.id,
                routine_id=routine.id,
                user_id=routine.user_id,
                bot_id=routine.bot_id,
                name=routine.name,
                task=routine.task,
                options=dict(routine.options or {}),
                scheduled_for=run.scheduled_for,
                source=run.source or "webhook",
                opening=run.opening or "",
                created_at=run.created_at,
                enabled=bool(routine.enabled),
                bot_live=routine.bot_id not in archived,
                search_words=routine.search_words or "",
                ai_runs_per_day=routine.ai_runs_per_day or ROUTINE_AI_RUNS_PER_DAY,
                kind=routine.kind or "ai",
                automations_on=automations_on(routine.bot_id),
            )
            for run, routine in rows
        ]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the waiting routine runs")
        return []


def take_waiting_run(run_id: int) -> bool:
    """Claim a waiting run for starting; False when something else took it first."""
    try:
        taken = (
            db_session.query(AgRoutineRun)
            .filter(AgRoutineRun.id == run_id, AgRoutineRun.status == "waiting")
            .update({AgRoutineRun.status: "starting"}, synchronize_session=False)
        )
        db_session.commit()
        return taken == 1
    except Exception:
        db_session.rollback()
        logger.exception("Could not claim run %s", run_id)
        return False


def return_waiting_run(run_id: int) -> None:
    """Put a run that could not start yet back to wait for the next tick."""
    try:
        db_session.query(AgRoutineRun).filter(
            AgRoutineRun.id == run_id, AgRoutineRun.status == "starting"
        ).update({AgRoutineRun.status: "waiting"}, synchronize_session=False)
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not put run %s back to wait", run_id)


def take_queued(conversation_id: int, queued_id: int | None = None) -> dict | None:
    """Remove and return a waiting question, options included, or None.

    Takes ``queued_id`` when given, else the oldest. A question two callers
    reach at once goes to one of them: the delete that finds the row is the
    one that takes it.
    """
    try:
        while True:
            query = db_session.query(AgQueuedMessage).filter(
                AgQueuedMessage.conversation_id == conversation_id
            )
            if queued_id is not None:
                query = query.filter(AgQueuedMessage.id == queued_id)
            row = query.order_by(AgQueuedMessage.created_at, AgQueuedMessage.id).first()
            if row is None:
                return None
            taken = _taken_of(row)
            deleted = (
                db_session.query(AgQueuedMessage)
                .filter(AgQueuedMessage.id == row.id)
                .delete(synchronize_session=False)
            )
            db_session.commit()
            if deleted:
                return taken
    except Exception:
        db_session.rollback()
        logger.exception("Could not take a waiting question of conversation %s", conversation_id)
        return None


def _taken_of(row: AgQueuedMessage) -> dict:
    return {
        **queued_to_dict(row),
        "user_id": row.user_id,
        "options": dict(row.options or {}),
        "queued_at": row.created_at,
    }


def steer_queued(conversation_id: int, queued_ids: Sequence[int], group: str) -> list[dict] | None:
    """Mark waiting messages as steered into the running turn together, as ``group``.

    All or none: None when any of them no longer waits, is already being
    steered, or could not be marked. The rows stay until the turn takes them
    in (:func:`settle_steered`) or ends first (:func:`unsteer_queued`).

    Returns:
        The messages, options included, in the order they were queued.
    """
    ids = list(dict.fromkeys(queued_ids))
    if not ids:
        return None
    try:
        marked = (
            db_session.query(AgQueuedMessage)
            .filter(
                AgQueuedMessage.conversation_id == conversation_id,
                AgQueuedMessage.id.in_(ids),
                AgQueuedMessage.steer_group.is_(None),
            )
            .update({AgQueuedMessage.steer_group: group}, synchronize_session=False)
        )
        if marked != len(ids):
            db_session.rollback()
            return None
        db_session.commit()
        rows = _queued_in(conversation_id).filter(AgQueuedMessage.steer_group == group).all()
        return [_taken_of(row) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not steer waiting messages of conversation %s", conversation_id)
        return None


def unsteer_queued(conversation_id: int, group: str | None = None, held: str | None = None) -> int:
    """Put messages steered into a turn that did not take them in back to wait.

    One ``group``, or every steered message of the conversation when None. They
    keep their place, so they go first. ``held`` records why they wait.
    """
    try:
        query = db_session.query(AgQueuedMessage).filter(
            AgQueuedMessage.conversation_id == conversation_id,
            AgQueuedMessage.steer_group.is_not(None),
        )
        if group is not None:
            query = query.filter(AgQueuedMessage.steer_group == group)
        values: dict[Any, Any] = {AgQueuedMessage.steer_group: None}
        if held is not None:
            values[AgQueuedMessage.held] = held
        count = query.update(values, synchronize_session=False)
        db_session.commit()
        return int(count or 0)
    except Exception:
        db_session.rollback()
        logger.exception("Could not put back steered messages of conversation %s", conversation_id)
        return 0


def hold_queued(conversation_id: int, queued_ids: Sequence[int], held: str) -> None:
    """Record why waiting messages wait though they were sent to steer; one of :data:`QUEUE_HELD`."""
    if held not in QUEUE_HELD:
        return
    try:
        db_session.query(AgQueuedMessage).filter(
            AgQueuedMessage.conversation_id == conversation_id,
            AgQueuedMessage.id.in_(list(queued_ids)),
            AgQueuedMessage.steer_group.is_(None),
        ).update({AgQueuedMessage.held: held}, synchronize_session=False)
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception("Could not hold waiting messages of conversation %s", conversation_id)


def unsteer_all_queued() -> int:
    """At app start: every message steered into a turn that no longer runs waits again."""
    try:
        count = (
            db_session.query(AgQueuedMessage)
            .filter(AgQueuedMessage.steer_group.is_not(None))
            .update({AgQueuedMessage.steer_group: None}, synchronize_session=False)
        )
        db_session.commit()
        return int(count or 0)
    except Exception:
        db_session.rollback()
        logger.exception("Could not put back the steered messages")
        return 0


def settle_steered(conversation_id: int, content: str) -> list[int]:
    """Remove the steered messages the running turn just took in; their ids.

    The group whose text is ``content`` goes, else the oldest group: a turn
    takes in what it is sent in order.
    """
    try:
        rows = _queued_in(conversation_id).filter(AgQueuedMessage.steer_group.is_not(None)).all()
        groups: dict[str, list[AgQueuedMessage]] = {}
        for row in rows:
            groups.setdefault(str(row.steer_group), []).append(row)
        if not groups:
            return []
        chosen = next(
            (
                members
                for members in groups.values()
                if steer_text(str(member.content or "") for member in members) == content
            ),
            next(iter(groups.values())),
        )
        ids = [int(row.id) for row in chosen]
        db_session.query(AgQueuedMessage).filter(AgQueuedMessage.id.in_(ids)).delete(
            synchronize_session=False
        )
        db_session.commit()
        return ids
    except Exception:
        db_session.rollback()
        logger.exception("Could not settle steered messages of conversation %s", conversation_id)
        return []


def steer_text(contents: Iterable[str]) -> str:
    """The one message several queued ones make when sent together."""
    return "\n\n".join(contents)


def _coalesce_key(row: AgQueuedMessage) -> str | None:
    options = dict(row.options or {})
    if options.get("attachments"):
        return None
    chart = options.pop(QUEUED_CHART_FIELD, None)
    if isinstance(chart, dict):
        options[QUEUED_CHART_FIELD] = [chart.get(name) for name in _CHART_IDENTITY]
    return json.dumps(options, sort_keys=True, default=str)


def _close_after(rows: Sequence[AgQueuedMessage]) -> list[AgQueuedMessage]:
    """The first of ``rows`` and the ones right after it that go with it."""
    group = [rows[0]]
    key = _coalesce_key(rows[0])
    for row in rows[1:]:
        gap = (row.created_at - group[-1].created_at).total_seconds()
        if key is None or _coalesce_key(row) != key or not 0 <= gap <= QUEUE_COALESCE_SECONDS:
            break
        group.append(row)
    return group


def _alike(rows: Sequence[AgQueuedMessage]) -> list[AgQueuedMessage]:
    """The first of ``rows`` and every later one with its switches, however far apart."""
    key = _coalesce_key(rows[0])
    if key is None:
        return [rows[0]]
    return [row for row in rows if _coalesce_key(row) == key]


def take_queued_group(conversation_id: int) -> list[dict]:
    """Remove and return the messages that run as the conversation's next turn.

    Messages the trader stopped the turn to send go first, together however
    far apart when their switches match. Otherwise the oldest waiting message, and the ones queued after
    it with the same switches, each within :data:`QUEUE_COALESCE_SECONDS` of
    the one before. A message carrying files runs on its own. Steered messages
    are not taken.
    """
    try:
        rows = (
            _queued_in(conversation_id)
            .filter(AgQueuedMessage.steer_group.is_(None))
            .limit(MAX_QUEUED_PER_CONVERSATION)
            .all()
        )
        if not rows:
            return []
        restart = [row for row in rows if row.held == "restart"]
        group = _alike(restart) if restart else _close_after(rows)
        taken = [_taken_of(row) for row in group]
        deleted = (
            db_session.query(AgQueuedMessage)
            .filter(
                AgQueuedMessage.id.in_([row.id for row in group]),
                AgQueuedMessage.steer_group.is_(None),
            )
            .delete(synchronize_session=False)
        )
        if deleted != len(group):
            db_session.rollback()
            return []
        db_session.commit()
        return taken
    except Exception:
        db_session.rollback()
        logger.exception("Could not take waiting messages of conversation %s", conversation_id)
        return []


def restore_queued_group(taken: Sequence[Mapping[str, Any]]) -> None:
    """Put back messages :func:`take_queued_group` gave out that could not be sent, in place."""
    for item in taken:
        restore_queued(item)


def restore_queued(taken: Mapping[str, Any]) -> None:
    """Put back a question :func:`take_queued` gave out that could not be sent, in its place,
    unless its chat was deleted meanwhile."""
    try:
        if not _chat_held(taken["conversation_id"]):
            _gone(taken["conversation_id"], "waiting message")
            return
        db_session.add(
            AgQueuedMessage(
                conversation_id=taken["conversation_id"],
                user_id=taken["user_id"],
                content=taken["content"],
                options=dict(taken.get("options") or {}),
                held=taken.get("held"),
                created_at=taken["queued_at"],
            )
        )
        db_session.commit()
    except Exception:
        db_session.rollback()
        logger.exception(
            "Could not put back a waiting question of conversation %s", taken.get("conversation_id")
        )


# ---------------------------------------------------------------------------
# Audit
# ---------------------------------------------------------------------------


def _owner(conversation_id: object) -> tuple[str | None, int | None]:
    """The user and bot of a chat, for a row that has to outlive it; unknown when the chat is
    gone or cannot be read, since the row is written either way."""
    if not isinstance(conversation_id, int):
        return None, None
    try:
        row = db_session.get(AgConversation, conversation_id)
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the owner of conversation %s", conversation_id)
        return None, None
    if row is None:
        return None, None
    return row.user_id, row.bot_id


def _on_paper(phase: str) -> bool | None:
    """Whether a call writing a ``phase`` row runs against the sandbox; unknown when the mode
    cannot be read, since the row is written either way."""
    if phase not in ("attempt", "result"):
        return None
    from database.settings_db import get_analyze_mode

    try:
        return bool(get_analyze_mode())
    except Exception:
        logger.exception("Could not read the analyze mode for an audit row")
        return None


def touched_by_a_bot(user_id: str, orderid: str, since: datetime) -> bool:
    """Whether one of ``user_id``'s bots placed, changed or closed ``orderid`` since ``since``.

    Read from the audit trail's result rows. When it cannot be read the answer
    is True, so a bot's own order never starts a routine by mistake.
    """
    try:
        rows = (
            db_session.query(AgAudit.order_ids)
            .filter(
                AgAudit.user_id == user_id,
                AgAudit.phase == "result",
                AgAudit.ts >= since,
                AgAudit.order_ids.is_not(None),
                cast(AgAudit.order_ids, Text).contains(orderid, autoescape=True),
            )
            .all()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read which orders the bots of %s placed", user_id)
        return True
    return any(orderid in {str(placed) for placed in row.order_ids or ()} for row in rows)


def record_audit(
    phase: str,
    tool: str,
    conversation_id: int | None = None,
    run_id: str | None = None,
    args: dict[str, Any] | None = None,
    risk_verdict: str | None = None,
    ok: bool | None = None,
    response: Any = None,
    order_ids: list | None = None,
) -> int | None:
    """Append one row to the mutating-call audit trail.

    Two rows per mutating call, ``attempt`` before the service is reached and
    ``result`` after, plus one ``decision`` row per approval. Append-only:
    nothing in this module updates or deletes a row here.

    A write failure is logged and swallowed. This runs on the agent's real OS
    thread inside the tool body, and an audit row that cannot be written must
    never be the reason an approved order does not reach the broker. The
    consequence is recorded in the log rather than raised.

    Args:
        phase: One of ``AUDIT_PHASES``.
        tool: The tool that was called.
        conversation_id: The conversation the call belongs to, when known.
        run_id: The agno run id, matching the one the client received.
        args: The arguments the model supplied.
        risk_verdict: What ``services/agent/safety/risk.py`` decided.
        ok: Whether the call succeeded. None on an ``attempt`` row.
        response: The service response, JSON-safe.
        order_ids: Any broker order ids the call produced.

    Returns:
        The new row id, or None when the write failed.
    """
    user_id, bot_id = _owner(conversation_id)
    paper = _on_paper(phase)
    try:
        row = AgAudit(
            phase=phase,
            tool=tool,
            conversation_id=conversation_id,
            run_id=run_id,
            args=args,
            risk_verdict=risk_verdict,
            ok=ok,
            response=response,
            order_ids=order_ids,
            user_id=user_id,
            bot_id=bot_id,
            paper=paper,
        )
        db_session.add(row)
        db_session.commit()
        return row.id
    except Exception:
        db_session.rollback()
        logger.exception("Could not write the agent audit row for %s/%s", tool, phase)
        return None


@dataclass(frozen=True, slots=True)
class UsageTotals:
    """The ``ag_usage`` rows of one billing kind since a moment, added up.

    Attributes:
        rows: How many answers and summaries.
        unpriced: How many of them have no cost.
        input_tokens: Prompt tokens, cached ones included.
        output_tokens: Completion tokens.
        cost_usd: The sum of the costs that are known.
    """

    rows: int
    unpriced: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


@dataclass(frozen=True, slots=True)
class UsageRow:
    """One answer's or one summary's usage, as :func:`record_usage` books it.

    ``source`` is one of :data:`USAGE_SOURCES`, or None for not recorded.
    """

    kind: str
    billing: str
    model: str | None
    conversation_id: int | None
    run_id: str | None
    input_tokens: int
    output_tokens: int
    cached_tokens: int
    reasoning_tokens: int
    cost_usd: float | None
    source: str | None


def record_usage(usage: UsageRow) -> bool:
    """Append one row to the usage ledger; whether it was written.

    A failure is logged and swallowed: the answer it describes has already
    reached the operator, and losing it over a ledger row would be worse.
    """
    if usage.kind not in USAGE_KINDS:
        logger.warning("Not booking agent usage of unknown kind %r", usage.kind)
        return False
    user_id, bot_id = _owner(usage.conversation_id)
    source = usage.source
    if source is not None and source not in USAGE_SOURCES:
        logger.warning("Booking agent usage of unknown source %r as not recorded", source)
        source = None
    try:
        db_session.add(
            AgUsage(
                user_id=user_id,
                bot_id=bot_id,
                source=source,
                kind=usage.kind,
                billing=usage.billing[:16],
                model=usage.model[:200] if usage.model else None,
                conversation_id=usage.conversation_id,
                run_id=usage.run_id[:120] if usage.run_id else None,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cached_tokens=usage.cached_tokens,
                reasoning_tokens=usage.reasoning_tokens,
                cost_usd=usage.cost_usd,
            )
        )
        db_session.commit()
        return True
    except Exception:
        db_session.rollback()
        logger.exception("Could not book the agent usage of conversation %s", usage.conversation_id)
        return False


def usage_since(since: datetime) -> dict[str, UsageTotals] | None:
    """The ledger since ``since`` (naive UTC), by billing kind; None when it cannot be read."""
    try:
        rows = (
            db_session.query(
                AgUsage.billing,
                func.count(AgUsage.id),
                func.count(AgUsage.cost_usd),
                func.coalesce(func.sum(AgUsage.input_tokens), 0),
                func.coalesce(func.sum(AgUsage.output_tokens), 0),
                func.coalesce(func.sum(AgUsage.cost_usd), 0.0),
            )
            .filter(AgUsage.ts >= since)
            .group_by(AgUsage.billing)
            .all()
        )
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the agent usage ledger")
        return None
    return {
        billing: UsageTotals(
            rows=int(count),
            unpriced=int(count) - int(priced),
            input_tokens=int(input_tokens),
            output_tokens=int(output_tokens),
            cost_usd=float(cost),
        )
        for billing, count, priced, input_tokens, output_tokens, cost in rows
    }


@dataclass(frozen=True, slots=True)
class JournalCall:
    """One ``result`` or ``decision`` row of a bot's mutating tool calls."""

    id: int
    at: datetime
    phase: str
    tool: str
    args: Any
    risk_verdict: str | None
    ok: bool | None
    paper: bool | None
    order_ids: list | None
    conversation_id: int | None


@dataclass(frozen=True, slots=True)
class JournalReply:
    """One answer a bot gave, cut to :data:`JOURNAL_REPLY_CHARS`."""

    id: int
    at: datetime
    conversation_id: int
    title: str | None
    content: str
    tools: list | None


@dataclass(frozen=True, slots=True)
class JournalSpend:
    """A bot's ``ag_usage`` rows of one kind and billing, added up."""

    kind: str
    billing: str
    calls: int
    unpriced: int
    input_tokens: int
    output_tokens: int
    cost_usd: float


JOURNAL_REPLY_CHARS = 2000


def _of_bot(column: Any, bot_id: int | None) -> Any:
    return column.is_(None) if bot_id is None else column == bot_id


def journal_calls(
    user_id: str, bot_id: int | None, start: datetime, end: datetime, limit: int
) -> list[JournalCall]:
    """A bot's call outcomes and approval decisions in ``[start, end)`` (naive UTC), oldest
    first. ``bot_id`` None is the built-in bot."""
    rows = (
        db_session.query(AgAudit)
        .filter(
            AgAudit.user_id == user_id,
            _of_bot(AgAudit.bot_id, bot_id),
            AgAudit.phase.in_(("result", "decision")),
            AgAudit.ts >= start,
            AgAudit.ts < end,
        )
        .order_by(AgAudit.ts, AgAudit.id)
        .limit(limit)
        .all()
    )
    return [
        JournalCall(
            id=row.id,
            at=row.ts,
            phase=row.phase,
            tool=row.tool,
            args=row.args,
            risk_verdict=row.risk_verdict,
            ok=row.ok,
            paper=row.paper,
            order_ids=row.order_ids,
            conversation_id=row.conversation_id,
        )
        for row in rows
    ]


def journal_replies(
    user_id: str, bot_id: int | None, start: datetime, end: datetime, limit: int
) -> list[JournalReply]:
    """A bot's answers in ``[start, end)`` (naive UTC), oldest first."""
    rows = (
        db_session.query(
            AgMessage.id,
            AgMessage.created_at,
            AgMessage.conversation_id,
            AgConversation.title,
            func.substr(AgMessage.content, 1, JOURNAL_REPLY_CHARS),
            AgMessage.tools,
        )
        .join(AgConversation, AgConversation.id == AgMessage.conversation_id)
        .filter(
            AgConversation.user_id == user_id,
            _of_bot(AgConversation.bot_id, bot_id),
            AgMessage.role == "assistant",
            AgMessage.created_at >= start,
            AgMessage.created_at < end,
        )
        .order_by(AgMessage.created_at, AgMessage.id)
        .limit(limit)
        .all()
    )
    return [
        JournalReply(
            id=message_id,
            at=at,
            conversation_id=conversation_id,
            title=title,
            content=content or "",
            tools=tools,
        )
        for message_id, at, conversation_id, title, content, tools in rows
    ]


def journal_spend(
    user_id: str, bot_id: int | None, start: datetime, end: datetime
) -> list[JournalSpend]:
    """A bot's ``ag_usage`` in ``[start, end)`` (naive UTC), by kind and billing."""
    rows = (
        db_session.query(
            AgUsage.kind,
            AgUsage.billing,
            func.count(AgUsage.id),
            func.count(AgUsage.cost_usd),
            func.coalesce(func.sum(AgUsage.input_tokens), 0),
            func.coalesce(func.sum(AgUsage.output_tokens), 0),
            func.coalesce(func.sum(AgUsage.cost_usd), 0.0),
        )
        .filter(
            AgUsage.user_id == user_id,
            _of_bot(AgUsage.bot_id, bot_id),
            AgUsage.ts >= start,
            AgUsage.ts < end,
        )
        .group_by(AgUsage.kind, AgUsage.billing)
        .order_by(AgUsage.kind, AgUsage.billing)
        .all()
    )
    return [
        JournalSpend(
            kind=kind,
            billing=billing,
            calls=int(count),
            unpriced=int(count) - int(priced),
            input_tokens=int(input_tokens),
            output_tokens=int(output_tokens),
            cost_usd=float(cost),
        )
        for kind, billing, count, priced, input_tokens, output_tokens, cost in rows
    ]


def conversation_titles(user_id: str, ids: Iterable[int]) -> dict[int, str | None]:
    """The titles of those of ``ids`` that are still the user's chats."""
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    rows = (
        db_session.query(AgConversation.id, AgConversation.title)
        .filter(AgConversation.user_id == user_id, AgConversation.id.in_(wanted))
        .all()
    )
    return {int(conversation_id): title for conversation_id, title in rows}


def list_audit(
    conversation_id: int | None = None,
    run_id: str | None = None,
    tool: str | None = None,
    limit: int = 200,
) -> list[dict]:
    """The audit trail, newest first.

    Args:
        conversation_id: Restrict to one conversation.
        run_id: Restrict to one run.
        tool: Restrict to one tool.
        limit: Maximum rows to return.

    Returns:
        A list of audit dicts.
    """
    try:
        query = db_session.query(AgAudit)
        if conversation_id is not None:
            query = query.filter(AgAudit.conversation_id == conversation_id)
        if run_id is not None:
            query = query.filter(AgAudit.run_id == run_id)
        if tool:
            query = query.filter(AgAudit.tool == tool)
        rows = query.order_by(AgAudit.ts.desc(), AgAudit.id.desc()).limit(limit).all()
        return [audit_to_dict(row) for row in rows]
    except Exception:
        logger.exception("Could not list the agent audit trail")
        return []


# ---------------------------------------------------------------------------
# Engines
# ---------------------------------------------------------------------------

_ENGINE_KIND_SHAPE = re.compile(r"[a-z][a-z0-9_]{0,31}")


def engine_settings() -> dict[str, dict[str, Any]] | None:
    """Every saved engine row, by kind.

    Returns:
        ``{kind: {cli_path, enabled, confinement, confinement_reason,
        confined_fingerprint}}``, or
        None when the table cannot be read. A stored confinement outside
        ``ENGINE_CONFINEMENTS`` reads as ``untested``.
    """
    try:
        rows = db_session.query(AgEngine).all()
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the agent engine settings")
        return None
    return {
        row.kind: {
            "cli_path": row.cli_path or None,
            "enabled": bool(row.enabled),
            "confinement": (
                row.confinement if row.confinement in ENGINE_CONFINEMENTS else "untested"
            ),
            "confinement_reason": row.confinement_reason,
            "confined_fingerprint": row.confined_fingerprint or None,
        }
        for row in rows
    }


def set_engine_cli_path(kind: str, cli_path: str | None) -> tuple[bool, str | None]:
    """Save one engine's program path, or clear it with None.

    The caller has already checked the program with its version probe. A path
    that changes turns the engine off and clears a ``confined`` result,
    because that result was for the program at the old path.

    Security invariant: ``cannot_confine`` survives a path change. The path
    can name the same program again, so only a passing confinement Test
    clears it.

    Args:
        kind: An engine kind from ``services.agent.engines.spec.ENGINE_KINDS``.
        cli_path: An absolute path, or None for the automatic search.

    Returns:
        ``(True, None)`` once saved, else ``(False, sentence)``.
    """
    if not isinstance(kind, str) or not _ENGINE_KIND_SHAPE.fullmatch(kind):
        return False, "Unknown engine."
    if cli_path is not None and (
        not isinstance(cli_path, str)
        or not cli_path.strip()
        or len(cli_path) > MAX_ENGINE_CLI_PATH_CHARS
    ):
        return False, "Enter the full path to the program on the machine running OpenAlgo."
    value = cli_path.strip() if cli_path is not None else None

    for attempt in range(2):
        try:
            row = db_session.query(AgEngine).filter_by(kind=kind).first()
            if row is None:
                if value is None:
                    return True, None
                db_session.add(AgEngine(kind=kind, cli_path=value))
            elif row.cli_path == value:
                return True, None
            else:
                row.cli_path = value
                row.enabled = False
                if row.confinement != "cannot_confine":
                    row.confinement = "untested"
                    row.confinement_reason = None
                row.confined_fingerprint = None
                row.confined_at = None
            db_session.commit()
            return True, None
        except IntegrityError:
            db_session.rollback()
            if attempt:
                logger.exception("Could not save the program path for engine %s", kind)
        except Exception:
            db_session.rollback()
            logger.exception("Could not save the program path for engine %s", kind)
            break
    return False, "OpenAlgo could not save the program path. Try again."


SKILL_CHANGED = "The skill changed since it was read"
SKILLS_FULL = "This bot keeps as many skills as it may"
SKILL_STORED_OFF = "Saved off, like the skill of this name the bot deleted while it was off"
SKILL_CHANGE_NOT_FOUND = "That change is not in this bot's skill history"
SKILL_NOT_LATEST = "Only the latest change can be undone"
SKILL_ACTORS = ("bot", "person", "undo")
SKILL_CHANGES_KEPT = 200


@dataclass(frozen=True)
class LearnedSkill:
    """A learned skill as stored. ``revision`` 0 is a skill not stored yet."""

    name: str
    description: str
    body: str
    revision: int = 0
    enabled: bool = True


def _learned(row: AgSkill | None) -> LearnedSkill | None:
    if row is None:
        return None
    return LearnedSkill(
        name=row.name,
        description=row.description,
        body=row.body,
        revision=row.revision,
        enabled=row.enabled is not False,
    )


def set_learned_skill_enabled(user_id: str, bot_id: int, name: str, enabled: bool) -> bool | None:
    """Turn a learned skill on or off; None when it could not be written.

    Returns:
        True when the skill exists (and now holds ``enabled``), False when it does not.
    """
    try:
        changed = (
            db_session.query(AgSkill)
            .filter_by(user_id=user_id, bot_id=bot_id, name=name)
            .update({AgSkill.enabled: enabled}, synchronize_session=False)
        )
        db_session.commit()
        return bool(changed)
    except Exception:
        db_session.rollback()
        logger.exception("Could not switch skill %s of agent bot %s", name, bot_id)
        return None


def _skill_json(skill: LearnedSkill | None) -> str | None:
    """A skill as its history keeps it; ``enabled`` is kept only when the trader switched it off."""
    if skill is None:
        return None
    value: dict[str, Any] = {"description": skill.description, "body": skill.body}
    if not skill.enabled:
        value["enabled"] = False
    return json.dumps(value, sort_keys=True)


def _skill_text(skill: LearnedSkill | None) -> tuple[str, str] | None:
    return None if skill is None else (skill.description, skill.body)


def _bot_deleted_it_off(user_id: str, bot_id: int, written: LearnedSkill) -> bool:
    """Whether ``written`` is a skill the bot deleted while the trader had it off, made again:
    under its name, a near form of it (trade-plans for trade-plan), or its description."""
    deletes = (
        db_session.query(AgSkillChange.name, AgSkillChange.before)
        .filter_by(user_id=user_id, bot_id=bot_id, actor="bot")
        .filter(AgSkillChange.after.is_(None))
        .all()
    )
    named = {
        name
        for name, before in deletes
        if (deleted := _from_json(name, before)) is not None and _same_skill(written, deleted)
    }
    return any(_last_change_deleted_it_off(user_id, bot_id, name) for name in named)


def _same_skill(made: LearnedSkill, deleted: LearnedSkill) -> bool:
    return _folded_name(made.name) == _folded_name(deleted.name) or _folded_words(
        made.description
    ) == _folded_words(deleted.description)


def _folded_name(name: str) -> str:
    """``name`` without its hyphens or each part's one plural s: trade-plans and tradeplan read
    alike."""
    return "".join(part.removesuffix("s") for part in name.split("-"))


def _folded_words(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def _last_change_deleted_it_off(user_id: str, bot_id: int, name: str) -> bool:
    """Whether skill ``name``'s latest change is the bot deleting it while the trader had it off."""
    last = (
        db_session.query(AgSkillChange)
        .filter_by(user_id=user_id, bot_id=bot_id, name=name)
        .order_by(AgSkillChange.id.desc())
        .first()
    )
    if last is None or last.after is not None or last.actor != "bot":
        return False
    deleted = _from_json(name, last.before)
    return deleted is not None and not deleted.enabled


def list_learned_skills(user_id: str, bot_id: int) -> list[LearnedSkill] | None:
    """The bot's learned skills by name; None when unreadable."""
    try:
        rows = (
            db_session.query(AgSkill)
            .filter_by(user_id=user_id, bot_id=bot_id)
            .order_by(AgSkill.name)
            .all()
        )
        return [skill for skill in map(_learned, rows) if skill is not None]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the skills of agent bot %s", bot_id)
        return None


def _put_skill(
    user_id: str, bot_id: int, name: str, row: AgSkill | None, written: LearnedSkill | None
) -> bool:
    if written is None:
        if row is None:
            return False
        db_session.delete(row)
        return True
    if row is None:
        db_session.add(
            AgSkill(
                user_id=user_id,
                bot_id=bot_id,
                name=name,
                description=written.description,
                body=written.body,
                revision=1,
                enabled=written.enabled,
            )
        )
        return True
    stored = (
        db_session.query(AgSkill)
        .filter_by(id=row.id, revision=row.revision)
        .update(
            {
                AgSkill.description: written.description,
                AgSkill.body: written.body,
                AgSkill.revision: row.revision + 1,
                AgSkill.updated_at: utcnow(),
            },
            synchronize_session=False,
        )
    )
    return stored == 1


def _journal_skill(
    user_id: str,
    bot_id: int,
    name: str,
    *,
    actor: str,
    summary: str,
    before: str | None,
    after: str | None,
    conversation_id: int | None,
) -> None:
    db_session.add(
        AgSkillChange(
            user_id=user_id,
            bot_id=bot_id,
            actor=actor,
            conversation_id=conversation_id,
            name=name,
            summary=summary[:300],
            before=before,
            after=after,
        )
    )
    db_session.flush()
    stale = [
        change_id
        for (change_id,) in db_session.query(AgSkillChange.id)
        .filter_by(user_id=user_id, bot_id=bot_id)
        .order_by(AgSkillChange.id.desc())
        .offset(SKILL_CHANGES_KEPT)
    ]
    if stale:
        db_session.query(AgSkillChange).filter(AgSkillChange.id.in_(stale)).delete(
            synchronize_session=False
        )


def write_learned_skill(
    user_id: str,
    bot_id: int,
    name: str,
    written: LearnedSkill | None,
    *,
    expected_revision: int,
    actor: str,
    summary: str,
    conversation_id: int | None = None,
    most: int | None = None,
) -> tuple[bool, str | None]:
    """Store ``written`` as skill ``name``, or delete it when None, with its journal row.

    A skill the bot makes under the name of one it deleted while the trader had
    it off starts off too; after the trader's own delete it starts on.

    Args:
        expected_revision: The revision the write was made from; 0 for a new skill.
        most: The most skills the bot may keep, checked when this adds one.

    Returns:
        ``(stored, message)``: stored, :data:`SKILL_STORED_OFF` for a new skill
        that starts off; not stored, :data:`SKILL_CHANGED` when another write
        landed first, :data:`SKILLS_FULL` when a new skill would pass ``most``.
    """
    if actor not in SKILL_ACTORS:
        raise ValueError(f"Unknown skill actor {actor!r}")
    try:
        row = db_session.query(AgSkill).filter_by(user_id=user_id, bot_id=bot_id, name=name).first()
        if (row.revision if row is not None else 0) != expected_revision:
            return False, SKILL_CHANGED
        if row is None and written is not None and most is not None:
            kept = db_session.query(AgSkill).filter_by(user_id=user_id, bot_id=bot_id).count()
            if kept >= most:
                return False, SKILLS_FULL
        if (
            row is None
            and written is not None
            and actor == "bot"
            and _bot_deleted_it_off(user_id, bot_id, written)
        ):
            written = replace(written, enabled=False)
        before = _skill_json(_learned(row))
        if not _put_skill(user_id, bot_id, name, row, written):
            db_session.rollback()
            return False, SKILL_CHANGED
        _journal_skill(
            user_id,
            bot_id,
            name,
            actor=actor,
            summary=summary,
            before=before,
            after=_skill_json(written),
            conversation_id=conversation_id,
        )
        db_session.commit()
        starts_off = row is None and written is not None and not written.enabled
        return True, SKILL_STORED_OFF if starts_off else None
    except IntegrityError:
        db_session.rollback()
        return False, SKILL_CHANGED
    except Exception:
        db_session.rollback()
        logger.exception("Could not save a skill of agent bot %s", bot_id)
        return False, "Could not save the skill"


UPLOADED_SKILL_EXISTS = "A skill with this name is already uploaded"
UPLOADED_SKILL_NOT_FOUND = "No uploaded skill has this name"
SKILL_SWITCHES_BUSY = "The bots' skill switches kept changing, so nothing was saved"


@dataclass(frozen=True)
class UploadedPack:
    """A checked skill pack, ready to store: see ``services/agent/skills/uploads.py``."""

    name: str
    description: str
    files: Mapping[str, str]
    sha256: str
    size: int


def uploaded_skill_to_dict(row: AgUploadedSkill, *, files: bool = False) -> dict:
    """One uploaded skill as plain data; its texts only with ``files``."""
    stored = dict(row.files or {})
    found = {
        "name": row.name,
        "description": row.description,
        "sha256": row.sha256,
        "size": row.size,
        "source": row.source,
        "revision": row.revision,
        "uploaded_at": _iso(row.uploaded_at),
        "paths": sorted(stored),
    }
    if files:
        found["files"] = stored
    return found


def list_uploaded_skills(*, files: bool = False) -> list[dict] | None:
    """Every uploaded skill by name; None when unreadable."""
    try:
        rows = db_session.query(AgUploadedSkill).order_by(AgUploadedSkill.name).all()
        return [uploaded_skill_to_dict(row, files=files) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the uploaded agent skills")
        return None


def uploaded_skill_names() -> list[str] | None:
    """The names of the uploaded skills; None when unreadable."""
    try:
        return [
            str(name)
            for (name,) in db_session.query(AgUploadedSkill.name).order_by(AgUploadedSkill.name)
        ]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the names of the uploaded agent skills")
        return None


def uploaded_skills_named(names: Collection[str]) -> list[dict] | None:
    """The uploaded skills ``names``, with their texts; None when unreadable."""
    if not names:
        return []
    try:
        rows = (
            db_session.query(AgUploadedSkill)
            .filter(AgUploadedSkill.name.in_(sorted(names)))
            .order_by(AgUploadedSkill.name)
            .all()
        )
        return [uploaded_skill_to_dict(row, files=True) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the uploaded agent skills %s", sorted(names))
        return None


def get_uploaded_skill(name: str) -> dict | None:
    """One uploaded skill with its texts; None when there is none.

    Raises:
        SQLAlchemyError: The read failed.
    """
    try:
        row = db_session.query(AgUploadedSkill).filter_by(name=name).first()
    except SQLAlchemyError:
        db_session.rollback()
        raise
    return uploaded_skill_to_dict(row, files=True) if row is not None else None


def store_uploaded_skill(pack: UploadedPack, *, replacing: bool) -> tuple[dict | None, str | None]:
    """Add ``pack``, or replace the uploaded skill of its name, keeping every bot's switch.

    A new pack arrives off for every bot: its name is taken off every bot's
    switches in the same write, so a name a deleted skill left on is never on
    for it.

    Returns:
        ``(payload, error)``: :data:`UPLOADED_SKILL_EXISTS` for a new pack whose
        name is taken, :data:`UPLOADED_SKILL_NOT_FOUND` for a replace of none,
        :data:`SKILL_SWITCHES_BUSY` when nothing was saved.
    """
    try:
        if replacing:
            row = db_session.query(AgUploadedSkill).filter_by(name=pack.name).first()
            if row is None:
                return None, UPLOADED_SKILL_NOT_FOUND
            row.description = pack.description
            row.files = dict(pack.files)
            row.sha256 = pack.sha256
            row.size = pack.size
            row.revision = int(row.revision or 0) + 1
            row.uploaded_at = utcnow()
            db_session.commit()
            return uploaded_skill_to_dict(row), None
        added: list[AgUploadedSkill] = []

        def add() -> str | None:
            if db_session.query(AgUploadedSkill.id).filter_by(name=pack.name).first() is not None:
                return UPLOADED_SKILL_EXISTS
            added[:] = [
                AgUploadedSkill(
                    name=pack.name,
                    description=pack.description,
                    files=dict(pack.files),
                    sha256=pack.sha256,
                    size=pack.size,
                )
            ]
            db_session.add(added[0])
            return None

        refusal = _with_switches_everywhere(pack.name, None, add)
        if refusal is not None:
            return None, refusal
        return uploaded_skill_to_dict(added[0]), None
    except IntegrityError:
        db_session.rollback()
        return None, UPLOADED_SKILL_EXISTS
    except Exception:
        db_session.rollback()
        logger.exception("Could not store the uploaded skill %s", pack.name)
        return None, "Could not save the skill"


def delete_uploaded_skill(name: str) -> bool | None:
    """Delete an uploaded skill and turn it off for every bot, in one write.

    Returns:
        True when it was deleted, False when there was none, None when nothing
        was written: the store failed, or the bots' switches kept changing.
    """

    def delete() -> str | None:
        gone = (
            db_session.query(AgUploadedSkill).filter_by(name=name).delete(synchronize_session=False)
        )
        return None if gone else UPLOADED_SKILL_NOT_FOUND

    try:
        refusal = _with_switches_everywhere(name, None, delete)
    except Exception:
        logger.exception("Could not delete the uploaded skill %s", name)
        return None
    if refusal == UPLOADED_SKILL_NOT_FOUND:
        return False
    return True if refusal is None else None


def rename_uploaded_skill(name: str, renamed: UploadedPack) -> str | None:
    """Store uploaded skill ``name`` as ``renamed``, every bot's switch following it, in
    one write.

    Returns:
        None once renamed, else why not: :data:`UPLOADED_SKILL_NOT_FOUND`,
        :data:`UPLOADED_SKILL_EXISTS` for a new name taken, or
        :data:`SKILL_SWITCHES_BUSY`.

    Raises:
        SQLAlchemyError: The store failed; nothing was written.
    """

    def rename() -> str | None:
        if db_session.query(AgUploadedSkill.id).filter_by(name=renamed.name).first() is not None:
            return UPLOADED_SKILL_EXISTS
        moved = (
            db_session.query(AgUploadedSkill)
            .filter_by(name=name)
            .update(
                {
                    AgUploadedSkill.name: renamed.name,
                    AgUploadedSkill.description: renamed.description,
                    AgUploadedSkill.files: dict(renamed.files),
                    AgUploadedSkill.sha256: renamed.sha256,
                    AgUploadedSkill.size: renamed.size,
                    AgUploadedSkill.revision: AgUploadedSkill.revision + 1,
                },
                synchronize_session=False,
            )
        )
        return None if moved else UPLOADED_SKILL_NOT_FOUND

    return _with_switches_everywhere(name, renamed.name, rename)


#: Tries at a write over every bot's skill switches while the trader changes them too.
_SWITCH_ATTEMPTS = 5


def _with_switches_everywhere(
    name: str, new_name: str | None, write: Callable[[], str | None]
) -> str | None:
    """Make ``write`` and move skill ``name`` to ``new_name`` in every bot's switches (off
    for None), the built-in bot's too, in one commit.

    A bot whose switches change between their read and the write rolls the
    whole write back, and it is made again from a fresh read, so a switch the
    trader changes meanwhile is never overwritten.

    Args:
        write: The skill's own change; it returns why it cannot be made, which
            ends the write with nothing saved.

    Returns:
        None once committed, else ``write``'s reason or :data:`SKILL_SWITCHES_BUSY`.

    Raises:
        Exception: The store failed; nothing was written.
    """
    for _attempt in range(_SWITCH_ATTEMPTS):
        try:
            refusal = write()
            if refusal is not None:
                db_session.rollback()
                return refusal
            if _switches_moved(name, new_name):
                db_session.commit()
                return None
            db_session.rollback()
        except Exception:
            db_session.rollback()
            raise
    logger.warning("Nothing was saved for the skill %s: the bots' switches kept changing", name)
    return SKILL_SWITCHES_BUSY


def _moved(names: Sequence[str], name: str, new_name: str | None) -> list[str]:
    kept = [skill for skill in names if skill != name]
    if new_name is not None and new_name not in kept:
        kept.append(new_name)
    return kept


def _switches_moved(name: str, new_name: str | None) -> bool:
    """Move ``name`` to ``new_name`` (off for None) in every bot's switches, uncommitted,
    each row only as it was read.

    Returns:
        False when a bot was written since it was read.
    """
    settled = True
    for model in (AgBuiltinBot, AgBot):
        rows = db_session.query(model.id, model.skills, model.updated_at).filter(
            model.skills.is_not(None)
        )
        for row_id, skills, stamp in rows.all():
            if name not in (skills or []):
                continue
            written = (
                db_session.query(model)
                .filter(model.id == row_id, model.updated_at == stamp)
                .update(
                    {model.skills: _moved(skills, name, new_name), model.updated_at: utcnow()},
                    synchronize_session=False,
                )
            )
            settled = settled and written == 1
    return settled


def _json_names(raw: str | None) -> list[str]:
    try:
        value = json.loads(raw or "[]")
    except ValueError:
        return []
    return [str(item) for item in value] if isinstance(value, list) else []


def skill_changes(user_id: str, bot_id: int, limit: int = 50) -> list[dict] | None:
    """The bot's skill writes, newest first; None when unreadable."""
    try:
        rows = (
            db_session.query(AgSkillChange)
            .filter_by(user_id=user_id, bot_id=bot_id)
            .order_by(AgSkillChange.id.desc())
            .limit(limit)
            .all()
        )
        return [
            {
                "id": row.id,
                "at": row.at.replace(tzinfo=UTC).isoformat(),
                "actor": row.actor,
                "conversation_id": row.conversation_id,
                "name": row.name,
                "summary": row.summary,
            }
            for row in rows
        ]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the skill history of agent bot %s", bot_id)
        return None


def _from_json(name: str, text: object) -> LearnedSkill | None:
    """The skill a history row's ``before`` or ``after`` keeps; None for none."""
    if not isinstance(text, str):
        return None
    value = json.loads(text)
    return LearnedSkill(
        name=name,
        description=value["description"],
        body=value["body"],
        enabled=value.get("enabled") is not False,
    )


def undo_skill_change(user_id: str, bot_id: int, change_id: int) -> tuple[bool, str | None]:
    """Put the skill ``change_id`` wrote back as it was, when it is the bot's latest change.

    Returns:
        ``(undone, error)``: :data:`SKILL_CHANGE_NOT_FOUND`,
        :data:`SKILL_NOT_LATEST`, or :data:`SKILL_CHANGED` when the skill is
        no longer as that change left it.
    """
    try:
        latest = (
            db_session.query(AgSkillChange)
            .filter_by(user_id=user_id, bot_id=bot_id)
            .order_by(AgSkillChange.id.desc())
            .first()
        )
        if latest is None or latest.id != change_id:
            known = (
                db_session.query(AgSkillChange.id)
                .filter_by(id=change_id, user_id=user_id, bot_id=bot_id)
                .first()
            )
            return False, SKILL_NOT_LATEST if known is not None else SKILL_CHANGE_NOT_FOUND
        row = (
            db_session.query(AgSkill)
            .filter_by(user_id=user_id, bot_id=bot_id, name=latest.name)
            .first()
        )
        if _skill_text(_learned(row)) != _skill_text(_from_json(latest.name, latest.after)):
            return False, SKILL_CHANGED
        if not _put_skill(
            user_id, bot_id, latest.name, row, _from_json(latest.name, latest.before)
        ):
            db_session.rollback()
            return False, SKILL_CHANGED
        _journal_skill(
            user_id,
            bot_id,
            latest.name,
            actor="undo",
            summary=f"Undid: {latest.summary}",
            before=latest.after,
            after=latest.before,
            conversation_id=None,
        )
        db_session.commit()
        return True, None
    except IntegrityError:
        db_session.rollback()
        return False, SKILL_CHANGED
    except Exception:
        db_session.rollback()
        logger.exception("Could not undo a skill change of agent bot %s", bot_id)
        return False, "Could not undo the change"


# ---------------------------------------------------------------------------
# Chat apps
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChannelAccount:
    """The account a chat app message came from, as the app names it.

    ``reply_to`` is where the answer goes when that is not the paired chat: a
    Discord channel the trader picked, whose messages still belong to the
    pairing of their direct messages. Empty answers in ``chat_id``.
    """

    kind: str
    external_id: str
    chat_id: str
    label: str
    reply_to: str = ""


def channel_to_dict(row: AgChannel) -> dict:
    return {
        "kind": row.kind,
        "label": row.label,
        "bot_id": row.bot_id,
        "conversation_id": row.conversation_id,
        "trading": bool(row.trading),
        "enabled": bool(row.enabled),
        "created_at": _iso(row.created_at),
    }


def pair_channel(user_id: str, account: ChannelAccount) -> dict | None:
    """Pair ``account`` with the trader, replacing either side's earlier pairing.

    Returns:
        The pairing, or None when it could not be stored.
    """
    if account.kind not in CHANNEL_KINDS:
        raise ValueError(f"Unknown chat app {account.kind!r}")
    try:
        db_session.query(AgChannel).filter(
            AgChannel.kind == account.kind,
            or_(AgChannel.user_id == user_id, AgChannel.external_id == account.external_id),
        ).delete(synchronize_session=False)
        row = AgChannel(
            user_id=user_id,
            kind=account.kind,
            external_id=account.external_id,
            chat_id=account.chat_id,
            label=account.label[:120],
        )
        db_session.add(row)
        db_session.commit()
        return channel_to_dict(row)
    except Exception:
        db_session.rollback()
        logger.exception("Could not pair a %s account", account.kind)
        return None


def channels_of(user_id: str) -> list[dict] | None:
    """The trader's paired chat apps; None when the read failed."""
    try:
        rows = (
            db_session.query(AgChannel)
            .filter(AgChannel.user_id == user_id)
            .order_by(AgChannel.kind)
            .all()
        )
        return [channel_to_dict(row) for row in rows]
    except Exception:
        db_session.rollback()
        logger.exception("Could not read the chat apps of %s", user_id)
        return None


def channel_link(kind: str, external_id: str, chat_id: str) -> dict | None:
    """The pairing of an account in a chat app, in the chat it paired in, with its trader
    and the account itself.

    Raises:
        SQLAlchemyError: The read failed.
    """
    row = (
        db_session.query(AgChannel)
        .filter(
            AgChannel.kind == kind,
            AgChannel.external_id == external_id,
            AgChannel.chat_id == chat_id,
        )
        .first()
    )
    if row is None:
        return None
    account = {"external_id": str(row.external_id), "chat_id": str(row.chat_id)}
    return {**channel_to_dict(row), "user_id": str(row.user_id), **account}


def paired_chat(kind: str, external_id: str) -> str | None:
    """The chat an account in a chat app paired in, or None when it is not paired.

    Raises:
        SQLAlchemyError: The read failed.
    """
    row = (
        db_session.query(AgChannel.chat_id)
        .filter(AgChannel.kind == kind, AgChannel.external_id == external_id)
        .first()
    )
    return None if row is None else str(row.chat_id)


def account_of_trader(user_id: str, kind: str) -> ChannelAccount | None:
    """The trader's paired account in ``kind``, or None when they have none there.

    Raises:
        SQLAlchemyError: The read failed.
    """
    row = (
        db_session.query(AgChannel.external_id, AgChannel.chat_id, AgChannel.label)
        .filter(AgChannel.user_id == user_id, AgChannel.kind == kind)
        .first()
    )
    if row is None:
        return None
    return ChannelAccount(kind, str(row.external_id), str(row.chat_id), str(row.label))


def point_channel(user_id: str, kind: str, bot_id: int | None, conversation_id: int | None) -> bool:
    """Send the pairing's next message to ``bot_id``'s chat ``conversation_id``.

    None for ``conversation_id`` opens a new chat with the next message.
    Returns whether the trader had the pairing.

    Raises:
        SQLAlchemyError: The write failed.
    """
    try:
        changed = (
            db_session.query(AgChannel)
            .filter(AgChannel.user_id == user_id, AgChannel.kind == kind)
            .update(
                {AgChannel.bot_id: bot_id, AgChannel.conversation_id: conversation_id},
                synchronize_session=False,
            )
        )
        db_session.commit()
        return changed > 0
    except SQLAlchemyError:
        db_session.rollback()
        raise


def unpair_channel(user_id: str, kind: str) -> bool | None:
    """Remove the trader's pairing with ``kind``: whether there was one, None on failure."""
    try:
        removed = (
            db_session.query(AgChannel)
            .filter(AgChannel.user_id == user_id, AgChannel.kind == kind)
            .delete(synchronize_session=False)
        )
        db_session.commit()
        return removed > 0
    except Exception:
        db_session.rollback()
        logger.exception("Could not unpair %s for %s", kind, user_id)
        return None


def set_channel_trading(user_id: str, kind: str, trading: bool) -> bool | None:
    """Let the trader's pairing with ``kind`` trade, or not: whether there was one, None on failure."""
    try:
        changed = (
            db_session.query(AgChannel)
            .filter(AgChannel.user_id == user_id, AgChannel.kind == kind)
            .update({AgChannel.trading: trading}, synchronize_session=False)
        )
        db_session.commit()
        return changed > 0
    except Exception:
        db_session.rollback()
        logger.exception("Could not set trading on %s for %s", kind, user_id)
        return None


def set_channel_enabled(user_id: str, kind: str, enabled: bool) -> bool | None:
    """Let the trader's pairing with ``kind`` answer, or pause it: whether there was one,
    None on failure."""
    try:
        changed = (
            db_session.query(AgChannel)
            .filter(AgChannel.user_id == user_id, AgChannel.kind == kind)
            .update({AgChannel.enabled: enabled}, synchronize_session=False)
        )
        db_session.commit()
        return changed > 0
    except Exception:
        db_session.rollback()
        logger.exception("Could not switch %s for %s", kind, user_id)
        return None


def unpair_account(kind: str, external_id: str) -> str | None:
    """Remove an account's pairing, as asked from the app; the trader it had, or None.

    Raises:
        SQLAlchemyError: The write failed.
    """
    try:
        row = (
            db_session.query(AgChannel)
            .filter(AgChannel.kind == kind, AgChannel.external_id == external_id)
            .first()
        )
        if row is None:
            return None
        user_id = str(row.user_id)
        db_session.delete(row)
        db_session.commit()
        return user_id
    except SQLAlchemyError:
        db_session.rollback()
        raise
