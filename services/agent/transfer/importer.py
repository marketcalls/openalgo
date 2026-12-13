"""Writing an import: every row of a plan in one transaction, then one commit.

SECURITY: what is written can do nothing on its own. A new bot never trades
and has no skill on; a learned skill starts off; a routine starts paused with
its trading off and no address; a watch starts paused; a custom connector
starts off with no key and must be tested; an imported call is a journal line,
never an audit row the risk checks read.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from database import agent_db, agent_transfer_db
from database.agent_db import (
    AgBot,
    AgBuiltinBot,
    AgConversation,
    AgImportedCall,
    AgMcpServer,
    AgMessage,
    AgRoutine,
    AgSetting,
    AgSkill,
    AgSkillChange,
    AgTransfer,
    AgUploadedSkill,
    AgWatch,
)
from services.agent import events as agent_events
from services.agent import memory
from services.agent import settings as agent_settings
from services.agent.mcp import registry, store
from services.agent.safety.audit import redact
from services.agent.skills import uploads
from services.agent.transfer import package, plan
from services.agent.transfer.package import masked
from utils.logging import get_logger

logger = get_logger(__name__)

KINDS = ("facts", "archive", "skills", "routines", "watches", "calls", "chats")
CHANGED = "Your agent changed while importing. Nothing was imported; try again."
FAILED = "The import could not be saved. Nothing was imported; try again."


class ImportFailed(RuntimeError):
    """Nothing was imported; ``str()`` says why."""


class _Moved(Exception):
    """Something the plan read changed before it was written."""


@dataclass(frozen=True)
class Done:
    """What an import added, by bot, for the result the trader reads."""

    bots: list[dict[str, Any]]
    packs: list[str]
    connectors: list[str]
    settings: list[str]


def _summary(label: str) -> str:
    return f"Imported from {label}"[:300]


def _put_setting(key: str, text: str) -> None:
    row: Any = agent_db.db_session.query(AgSetting).filter_by(key=key).first()
    if row is None:
        agent_db.db_session.add(AgSetting(key=key, value=text))
    else:
        row.value = text


def _settings(work: plan.Plan) -> list[str]:
    written = []
    for key, value in work.offered_settings().items():
        _put_setting(key, agent_settings.stored_text(key, value))
        written.append(key)
    return written


def _packs(packs: Sequence[package.SkillPack]) -> None:
    for pack in packs:
        size = sum(len(text.encode("utf-8")) for text in pack.files.values())
        agent_db.db_session.add(
            AgUploadedSkill(
                name=pack.name,
                description=pack.description,
                files=dict(pack.files),
                sha256=uploads.digest(pack.files),
                size=size,
            )
        )


def _connectors(work: plan.Plan, label: str) -> list[str]:
    now = agent_db.utcnow()
    added = []
    for connector in work.connectors:
        key = store.free_key(connector.title or connector.key)
        method = connector.auth_method if connector.auth_method in store.AUTH_METHODS else None
        agent_db.db_session.add(
            AgMcpServer(
                key=key,
                source=registry.SOURCE_CUSTOM,
                title=(connector.title or key)[: store.MAX_TITLE_CHARS],
                url=connector.url,
                description=(connector.description or _summary(label))[
                    : store.MAX_DESCRIPTION_CHARS
                ],
                use_for=connector.use_for[: store.MAX_USE_FOR_CHARS],
                enabled=False,
                header_names=[],
                trusted_tools=[],
                tool_permissions={},
                auth_method=method,
                config_rev=0,
                created_at=now,
                updated_at=now,
            )
        )
        agent_db.db_session.flush()
        work.connector_keys[connector.key] = key
        added.append(connector.title or key)
    return added


def _fill_builtin(fill: Mapping[str, Any], keys: Mapping[str, str]) -> None:
    """Set ``fill`` on the built-in bot's row, inside the import's transaction."""
    values = {name: value for name, value in fill.items() if name in agent_db.BUILTIN_BOT_FIELDS}
    if not values:
        return
    if values.get("connectors") is not None:
        values["connectors"] = sorted({keys[key] for key in values["connectors"] if key in keys})
    changed = (
        agent_db.db_session.query(AgBuiltinBot)
        .filter(AgBuiltinBot.id == agent_db.BUILTIN_BOT_ROW)
        .update({getattr(AgBuiltinBot, name): value for name, value in values.items()})
    )
    if changed != 1:
        raise _Moved


def _bot_row(user_id: str, bot: plan.BotPlan, keys: Mapping[str, str]) -> int | None:
    """The bot the plan writes into, made or filled; its id, None for the built-in bot."""
    if bot.values is not None:
        values = dict(bot.values)
        allowed = bot.source.profile.get("connectors")
        if allowed is not None:
            values["connectors"] = sorted({keys[key] for key in allowed if key in keys})
        row = AgBot(
            user_id=user_id, **{k: v for k, v in values.items() if k in agent_db.BOT_FIELDS}
        )
        agent_db.db_session.add(row)
        agent_db.db_session.flush()
        bot.target = int(row.id)
        return int(row.id)
    if bot.bot_id is None:
        _fill_builtin(bot.fill, keys)
        return None
    if bot.fill:
        changed = (
            agent_db.db_session.query(AgBot)
            .filter(AgBot.id == bot.bot_id, AgBot.user_id == user_id)
            .update({getattr(AgBot, name): value for name, value in bot.fill.items()})
        )
        if changed != 1:
            raise _Moved
    return bot.bot_id


def _memory(user_id: str, bot: plan.BotPlan, label: str) -> None:
    if not (bot.notes or bot.archive):
        return
    state = agent_db.read_memory(user_id, bot.bot_key)
    if state is None:
        raise _Moved
    notes = [line for line in state.notes.splitlines() if line.strip()]
    archive = [line for line in state.archive.splitlines() if line.strip()] + bot.archive
    for line in bot.notes:
        if memory.fits("\n".join([*notes, line])):
            notes.append(line)
        else:
            archive.append(line)
    while archive and memory.byte_size("\n".join(archive)) > memory.MAX_ARCHIVE_BYTES:
        archive.pop(0)
    written = agent_db.MemoryState(
        notes="\n".join(notes), archive="\n".join(archive), forgotten=state.forgotten
    )
    stored = agent_db.stage_memory_write(
        user_id,
        bot.bot_key,
        written,
        expected_revision=state.revision,
        actor="person",
        summary=_summary(label),
    )
    if stored is None:
        raise _Moved


def _skill_json(skill: package.LearnedSkill) -> str:
    return json.dumps({"description": skill.description, "body": skill.body}, sort_keys=True)


def _skills(user_id: str, bot: plan.BotPlan, label: str, now: datetime) -> None:
    session = agent_db.db_session
    for skill, _original in bot.skills:
        session.add(
            AgSkill(
                user_id=user_id,
                bot_id=bot.bot_key,
                name=skill.name,
                description=skill.description,
                body=skill.body,
                revision=1,
                enabled=False,
            )
        )
        rows = [
            (change.at, change.actor, change.summary, change.before, change.after)
            for change in skill.history
        ]
        rows.append((now, "person", _summary(label), None, _skill_json(skill)))
        for at, actor, summary, before, after in rows:
            session.add(
                AgSkillChange(
                    user_id=user_id,
                    bot_id=bot.bot_key,
                    at=at,
                    actor=actor,
                    name=skill.name,
                    summary=summary[:300],
                    before=before,
                    after=after,
                )
            )
    if bot.skills:
        session.flush()
        _prune_skill_changes(user_id, bot.bot_key)


def _prune_skill_changes(user_id: str, bot_key: int) -> None:
    stale = [
        change_id
        for (change_id,) in agent_db.db_session.query(AgSkillChange.id)
        .filter_by(user_id=user_id, bot_id=bot_key)
        .order_by(AgSkillChange.id.desc())
        .offset(agent_db.SKILL_CHANGES_KEPT)
    ]
    if stale:
        agent_db.db_session.query(AgSkillChange).filter(AgSkillChange.id.in_(stale)).delete(
            synchronize_session=False
        )


def _routines(user_id: str, bot: plan.BotPlan, bot_id: int | None) -> None:
    for routine in bot.routines:
        values = routine.values
        agent_db.db_session.add(
            AgRoutine(
                user_id=user_id,
                bot_id=bot_id,
                name=values["name"],
                task=values["task"],
                search_words=None,
                trigger=values.get("trigger", "schedule"),
                schedule=dict(values.get("schedule") or {}),
                event=dict(values["event"]) if values.get("event") else None,
                webhook_hash=None,
                enabled=False,
                options=dict(values.get("options") or {}) or None,
                kind=values.get("kind", "ai"),
                code=values.get("code"),
                check_spec=values.get("check_spec"),
                time_limit=values.get("time_limit"),
                approved_code=None,
                ai_runs_per_day=values.get("ai_runs_per_day", agent_db.ROUTINE_AI_RUNS_PER_DAY),
                runs_left=values.get("runs_left"),
            )
        )


def _main_chat(user_id: str, bot: plan.BotPlan, bot_id: int | None) -> int:
    found = agent_transfer_db.main_chat_id(user_id, bot_id)
    if found is not None:
        return found
    row = AgConversation(
        user_id=user_id, title=bot.target_name[:300], surface="chat", bot_id=bot_id, kind="main"
    )
    agent_db.db_session.add(row)
    agent_db.db_session.flush()
    return int(row.id)


def _watches(user_id: str, bot: plan.BotPlan, bot_id: int | None) -> int | None:
    if not bot.watches:
        return None
    chat = _main_chat(user_id, bot, bot_id)
    for watch in bot.watches:
        agent_db.db_session.add(
            AgWatch(
                user_id=user_id,
                bot_id=bot_id,
                conversation_id=chat,
                symbol=watch.symbol,
                exchange=watch.exchange,
                condition=watch.condition,
                level=watch.level,
                note=watch.note,
                status="paused",
                expires_at=watch.expires_at,
            )
        )
    return chat


def _calls(user_id: str, bot: plan.BotPlan, bot_id: int | None, transfer_id: int) -> None:
    agent_db.db_session.add_all(
        AgImportedCall(
            user_id=user_id,
            bot_id=bot_id,
            at=call.at,
            tool=call.tool,
            line=call.line,
            outcome=call.outcome,
            paper=call.paper,
            order_ids=list(call.order_ids) or None,
            chat=call.chat,
            transfer_id=transfer_id,
        )
        for call in bot.calls
    )


def _tools(tools: list[Any] | None) -> list[Any] | None:
    if not tools:
        return None
    cleaned = redact(tools)
    return json.loads(masked(json.dumps(cleaned, ensure_ascii=False)))


def _chats(user_id: str, bot: plan.BotPlan, bot_id: int | None) -> None:
    session = agent_db.db_session
    for chat in bot.chats:
        last = chat.messages[-1].created_at if chat.messages else chat.created_at
        row: Any = AgConversation(
            user_id=user_id,
            title=chat.title,
            surface="chat",
            bot_id=bot_id,
            created_at=chat.created_at,
            updated_at=last,
        )
        session.add(row)
        session.flush()
        messages = [
            AgMessage(
                conversation_id=row.id,
                role=message.role,
                content=message.content,
                tools=_tools(message.tools),
                origin=message.origin,
                created_at=message.created_at,
            )
            for message in chat.messages
        ]
        session.add_all(messages)
        session.flush()
        row.noticed_through = messages[-1].id if messages else None


def _ledger(user_id: str, work: plan.Plan) -> AgTransfer:
    pkg = work.package
    row = agent_transfer_db.transfer_of(user_id, pkg.sha256)
    if row is None:
        row = AgTransfer(user_id=user_id, sha256=pkg.sha256, kind=pkg.kind, label=pkg.label[:120])
        agent_db.db_session.add(row)
        agent_db.db_session.flush()
    return row


def _counts(bot: plan.BotPlan) -> dict[str, int]:
    found: tuple[Sequence[object], ...] = (
        bot.notes,
        bot.archive,
        bot.skills,
        bot.routines,
        bot.watches,
        bot.calls,
        bot.chats,
    )
    return {what: len(items) for what, items in zip(KINDS, found, strict=True)}


def _bot(user_id: str, bot: plan.BotPlan, work: plan.Plan, ledger: AgTransfer) -> dict[str, Any]:
    label = work.package.label
    made = bot.values is not None
    bot_id = _bot_row(user_id, bot, work.connector_keys)
    _memory(user_id, bot, label)
    _skills(user_id, bot, label, agent_db.utcnow())
    _routines(user_id, bot, bot_id)
    watch_chat = _watches(user_id, bot, bot_id)
    _calls(user_id, bot, bot_id, int(ledger.id))
    _chats(user_id, bot, bot_id)
    return {
        "key": bot.source.key,
        "bot_id": bot_id,
        "name": bot.target_name,
        "new": made,
        "counts": _counts(bot),
        "watch_chat": watch_chat,
        "renamed": bot.renamed,
    }


def _write(user_id: str, work: plan.Plan) -> Done:
    written_settings = _settings(work)
    _packs(work.packs)
    connectors = _connectors(work, work.package.label)
    ledger = _ledger(user_id, work)
    bots = [_bot(user_id, bot, work, ledger) for bot in work.bots]
    ledger.bots = {
        **dict(ledger.bots or {}),
        **{entry["key"]: entry["bot_id"] or memory.BUILTIN_BOT for entry in bots},
    }
    ledger.counts = {what: sum(entry["counts"][what] for entry in bots) for what in KINDS}
    ledger.imported_at = agent_db.utcnow()
    return Done(
        bots,
        [pack.name for pack in work.packs],
        connectors,
        written_settings,
    )


def _announce(done: Done) -> None:
    if done.settings:
        agent_db.forget_cached_settings(done.settings)
        agent_settings.invalidate_cache()
    if done.connectors:
        registry.invalidate()
    agent_events.bots_changed()
    if any(entry["counts"]["routines"] for entry in done.bots):
        agent_events.routines_changed()
    for entry in done.bots:
        if entry["watch_chat"] is not None:
            agent_events.watches_changed(entry["watch_chat"])


def run(user_id: str, work: plan.Plan) -> Done:
    """Write ``work`` in one transaction.

    Raises:
        ImportFailed: Nothing was written; the message says why.
    """
    session = agent_db.db_session
    try:
        session.rollback()
        agent_db.builtin_bot()
        done = _write(user_id, work)
        session.commit()
    except (_Moved, IntegrityError):
        session.rollback()
        raise ImportFailed(CHANGED) from None
    except SQLAlchemyError:
        session.rollback()
        logger.exception("Could not write an agent import for %s", user_id)
        raise ImportFailed(FAILED) from None
    _announce(done)
    return done


def result(done: Done, work: plan.Plan, today: date) -> dict[str, Any]:
    """What the trader reads after the import."""
    return {
        "label": work.package.label,
        "imported_on": today.isoformat(),
        "bots": done.bots,
        "packs": done.packs,
        "connectors": done.connectors,
        "settings": done.settings,
        "notes": work.said,
    }
