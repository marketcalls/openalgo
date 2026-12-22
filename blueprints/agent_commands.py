"""The routes behind a bot's Commands and Approvals pages and a chat's own approval level.

``/agent/api/commands``:

- ``GET|PUT /bots/<bot>``: the command switch, the bot's approval level and its
  working folder (``builtin`` for the built-in bot, which the /trading panel
  runs).
- ``GET|POST /bots/<bot>/rules``, ``DELETE /bots/<bot>/rules/<id>``: saved
  commands.
- ``GET /bots/<bot>/runs``: the record of every command the bot ran.
- ``GET|PUT /conversations/<id>/level``: a chat's own approval level, ``null``
  to follow its bot.

Security invariants
-------------------

* **Only the signed-in trader's bots and chats.** Another trader's bot or chat
  answers 404 exactly like a missing one.
* **Exact JSON types.** ``on`` is a JSON boolean, ``level`` one of the level
  names, ``folder`` a string or null; anything else is a 400, so a string
  ``"false"`` cannot turn commands on.
* **No command setting or approval level travels any other way.** A bot file,
  the bot PATCH route and every tool cannot carry these fields, so only the
  signed-in trader raises a level, never text a bot read or relayed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from flask import Blueprint, Response, jsonify, request, session
from flask.typing import ResponseReturnValue
from sqlalchemy.exc import SQLAlchemyError

from database import agent_commands_db
from database.agent_db import COMMAND_LEVELS
from limiter import limiter
from services.agent import approval_levels, bots, memory, turn_context
from services.agent import events as agent_events
from services.agent.commands import rules, settings
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

__all__ = ["COMMANDS_RATE_LIMIT", "agent_commands_bp"]

agent_commands_bp = Blueprint("agent_commands_bp", __name__, url_prefix="/agent/api/commands")

COMMANDS_RATE_LIMIT = "120 per minute"
MAX_BODY_BYTES = 64 * 1024
RUNS_SHOWN = 100
BOT_NOT_FOUND = "Bot not found"
CHAT_NOT_FOUND = "Conversation not found"

_limit = limiter.shared_limit(COMMANDS_RATE_LIMIT, scope="agent_commands")


def _ok(data: Any, code: int = 200) -> tuple[Response, int]:
    return jsonify({"status": "success", "data": data}), code


def _error(message: str, code: int) -> tuple[Response, int]:
    return jsonify({"status": "error", "message": message}), code


def _body() -> dict[str, Any] | tuple[Response, int]:
    """The request's JSON object, or the error response to send instead."""
    declared = request.content_length
    if declared is not None and declared > MAX_BODY_BYTES:
        return _error("The request body is too large", 413)
    request.max_content_length = MAX_BODY_BYTES
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        return _error("The request body must be a JSON object", 400)
    return payload


@dataclass(frozen=True)
class _Owner:
    """The signed-in trader and one of their bots, ``bot_id`` None for the built-in bot."""

    username: str
    bot_id: int | None


def _owner(bot_ref: str) -> _Owner | tuple[Response, int]:
    username = session.get("user")
    if not username:
        return _error("Not authenticated", 401)
    if bot_ref == settings.BUILTIN_REF:
        return _Owner(str(username), None)
    if not bot_ref.isdigit() or bots.by_id(int(bot_ref), username) is None:
        return _error(BOT_NOT_FOUND, 404)
    return _Owner(str(username), int(bot_ref))


def _changed(username: str, bot_id: int | None) -> None:
    turn_context.release(username, memory.owner_bot(bot_id))
    agent_events.bots_changed()


@agent_commands_bp.route("/bots/<bot_ref>", methods=["GET"])
@check_session_validity
@_limit
def get_settings(bot_ref: str) -> ResponseReturnValue:
    """A bot's command switch, level, folder, warning and this computer's notes."""
    owner = _owner(bot_ref)
    if not isinstance(owner, _Owner):
        return owner
    username, bot_id = owner.username, owner.bot_id
    try:
        return _ok(settings.view(bot_id, username))
    except agent_commands_db.BotNotFound:
        return _error(BOT_NOT_FOUND, 404)


@agent_commands_bp.route("/bots/<bot_ref>", methods=["PUT"])
@check_session_validity
@_limit
def put_settings(bot_ref: str) -> ResponseReturnValue:
    """Change any of ``on``, ``level`` and ``folder``; Full access in a container also
    needs ``full_access_confirmed``."""
    owner = _owner(bot_ref)
    if not isinstance(owner, _Owner):
        return owner
    username, bot_id = owner.username, owner.bot_id
    body = _body()
    if not isinstance(body, dict):
        return body
    try:
        shown = settings.update(bot_id, username, body)
    except ValueError as exc:
        return _error(str(exc), 400)
    except settings.FullAccessUnconfirmed as unconfirmed:
        return _error(str(unconfirmed), 409)
    except agent_commands_db.BotNotFound:
        return _error(BOT_NOT_FOUND, 404)
    except OSError:
        return _error("Could not save the command settings", 500)
    _changed(username, bot_id)
    return _ok(shown)


@agent_commands_bp.route("/bots/<bot_ref>/rules", methods=["GET"])
@check_session_validity
@_limit
def get_rules(bot_ref: str) -> ResponseReturnValue:
    """A bot's saved commands, oldest first."""
    owner = _owner(bot_ref)
    if not isinstance(owner, _Owner):
        return owner
    username, bot_id = owner.username, owner.bot_id
    try:
        found = agent_commands_db.list_rules(username, bot_id)
    except SQLAlchemyError:
        logger.exception("Could not read the saved commands of agent bot %s", bot_ref)
        return _error("Could not read the saved commands", 500)
    return _ok([rules.to_dict(rule) for rule in found])


@agent_commands_bp.route("/bots/<bot_ref>/rules", methods=["POST"])
@check_session_validity
@_limit
def post_rule(bot_ref: str) -> ResponseReturnValue:
    """Save one exact command: ``{engine, folder, command}``."""
    owner = _owner(bot_ref)
    if not isinstance(owner, _Owner):
        return owner
    username, bot_id = owner.username, owner.bot_id
    body = _body()
    if not isinstance(body, dict):
        return body
    try:
        engine, folder, command = rules.checked(body)
        saved = rules.save(username, bot_id, engine, folder, command)
    except ValueError as exc:
        return _error(str(exc), 400)
    except SQLAlchemyError:
        logger.exception("Could not save a command for agent bot %s", bot_ref)
        return _error("Could not save the command", 500)
    return _ok(rules.to_dict(saved), 201)


@agent_commands_bp.route("/bots/<bot_ref>/rules/<int:rule_id>", methods=["DELETE"])
@check_session_validity
@_limit
def delete_rule(bot_ref: str, rule_id: int) -> ResponseReturnValue:
    """Forget one saved command."""
    owner = _owner(bot_ref)
    if not isinstance(owner, _Owner):
        return owner
    username, bot_id = owner.username, owner.bot_id
    try:
        removed = agent_commands_db.remove_rule(username, bot_id, rule_id)
    except SQLAlchemyError:
        logger.exception("Could not remove a saved command of agent bot %s", bot_ref)
        return _error("Could not remove the saved command", 500)
    if not removed:
        return _error("That command is not saved for this bot", 404)
    return _ok({"id": rule_id})


@agent_commands_bp.route("/bots/<bot_ref>/runs", methods=["GET"])
@check_session_validity
@_limit
def get_runs(bot_ref: str) -> ResponseReturnValue:
    """The bot's latest commands, newest first."""
    owner = _owner(bot_ref)
    if not isinstance(owner, _Owner):
        return owner
    username, bot_id = owner.username, owner.bot_id
    try:
        found = agent_commands_db.list_runs(username, bot_id, RUNS_SHOWN)
    except SQLAlchemyError:
        logger.exception("Could not read the command record of agent bot %s", bot_ref)
        return _error("Could not read the command record", 500)
    return _ok(found)


@agent_commands_bp.route("/conversations/<int:conversation_id>/level", methods=["GET"])
@check_session_validity
@_limit
def get_conversation_level(conversation_id: int) -> ResponseReturnValue:
    """A chat's own approval level, and its bot's that it follows when it has none."""
    username = session.get("user")
    if not username:
        return _error("Not authenticated", 401)
    try:
        found = agent_commands_db.chat_level(conversation_id, username)
        if found is None:
            return _error(CHAT_NOT_FOUND, 404)
        bot = agent_commands_db.stored_commands(found.bot_id, username)
    except (SQLAlchemyError, agent_commands_db.BotNotFound):
        logger.exception("Could not read the command level of chat %s", conversation_id)
        return _error("Could not read the chat's command level", 500)
    own = found.approval if found.approval is not None else found.level
    chat = approval_levels.resolve(bot.approval, bot.level, found.approval, found.level)
    return _ok(
        {
            "conversation_id": conversation_id,
            "level": own,
            "label": chat.label,
            "command_level": found.level,
            "bot_on": bot.on,
            "bot_level": approval_levels.resolve(bot.approval, bot.level).level,
            "bot_label": approval_levels.resolve(bot.approval, bot.level).label,
            "full_access_confirmation": settings.full_access_confirmation(),
        }
    )


@agent_commands_bp.route("/conversations/<int:conversation_id>/level", methods=["PUT"])
@check_session_validity
@_limit
def put_conversation_level(conversation_id: int) -> ResponseReturnValue:
    """A chat's own approval level, ``{"level": null}`` to follow its bot.

    It applies from the chat's next approval decision, a turn already working
    included.
    """
    username = session.get("user")
    if not username:
        return _error("Not authenticated", 401)
    body = _body()
    if not isinstance(body, dict):
        return body
    if "level" not in body or set(body) - {"level", settings.CONFIRMED_FIELD}:
        return _error(
            f'The body must be {{"level": ...}}, with "{settings.CONFIRMED_FIELD}": true '
            "to confirm Full access in a container, and nothing else",
            400,
        )
    level = body["level"]
    if level is not None and level not in COMMAND_LEVELS:
        return _error(f"level must be null or one of {', '.join(COMMAND_LEVELS)}", 400)
    try:
        found = settings.set_chat_level(
            conversation_id, username, level, confirmed_full=settings.confirmed(body)
        )
    except ValueError as invalid:
        return _error(str(invalid), 400)
    except settings.FullAccessUnconfirmed as unconfirmed:
        return _error(str(unconfirmed), 409)
    except SQLAlchemyError:
        logger.exception("Could not save the command level of chat %s", conversation_id)
        return _error("Could not save the chat's command level", 500)
    if not found:
        return _error(CHAT_NOT_FOUND, 404)
    return _ok({"conversation_id": conversation_id, "level": level, "command_level": level})
