"""Moving the agent: export it as one file, and import one, behind the admin login.

``/agent/api/transfer``:

- ``GET summary``: what an export would hold, counted; ``?bot=`` for one bot's chats.
- ``GET export``: the file; ``?bot=`` for one bot, ``?memory=0`` without its memory
  and journal, ``?chats=1`` with its chats.
- ``POST check``: what importing the body would add, merge and skip. Nothing is stored.
- ``POST import``: the same, stored in one transaction.
- ``GET prompt``: the prompt that asks another assistant for its export.

The body of ``check`` and ``import`` is the file itself, named by ``?file=``, or,
with ``?folder=1``, ``{"files": [{"path", "text"}]}`` for a folder of skills. The
trader's choices come in ``?choices=``, the JSON :func:`plan.planned` reads.
The body is read raw rather than as a form, so CSRF protection never parses an
upload before its size is checked.
"""

from __future__ import annotations

import io
import json
from datetime import UTC, datetime
from typing import Any

from flask import Blueprint, Response, jsonify, request, send_file, session
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import RequestEntityTooLarge

from blueprints.agent import AGENT_RATE_LIMIT
from database import agent_db, agent_transfer_db
from limiter import limiter
from services.agent import bots, journal, memory
from services.agent.transfer import archive, assistant, exporter, importer, intake, plan
from services.agent.transfer.package import FileRefused, Package
from utils.logging import get_logger
from utils.session import check_session_validity

logger = get_logger(__name__)

agent_transfer_bp = Blueprint("agent_transfer_bp", __name__, url_prefix="/agent/api/transfer")

#: An import reads and checks a whole file, so it gets its own, tighter budget.
TRANSFER_RATE_LIMIT = "20 per minute"
#: A folder is sent as JSON text, a third larger than its files at most.
MAX_FOLDER_BODY = archive.MAX_UPLOAD_BYTES + archive.MAX_UPLOAD_BYTES // 2
MAX_CHOICES_CHARS = 20_000

_api_limit = limiter.shared_limit(AGENT_RATE_LIMIT, scope="agent_api")
_transfer_limit = limiter.shared_limit(TRANSFER_RATE_LIMIT, scope="agent_transfer")

Reply = tuple[Response, int]


def _ok(payload: dict[str, Any], code: int = 200) -> Reply:
    return jsonify({"status": "success", **payload}), code


def _error(message: str, code: int) -> Reply:
    return jsonify({"status": "error", "message": message}), code


def _user() -> str | None:
    found = session.get("user")
    return str(found) if found else None


def _bot_key(user_id: str, raw: str | None) -> int | None:
    """``raw`` as a bot of ``user_id``: 0 for ``builtin``; None when it names none."""
    if raw == "builtin":
        return memory.BUILTIN_BOT
    if raw and raw.isdigit() and bots.by_id(int(raw), user_id) is not None:
        return int(raw)
    return None


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


@agent_transfer_bp.route("/summary", methods=["GET"])
@check_session_validity
@_api_limit
def summary() -> Reply:
    """What an export would hold, counted; ``?bot=`` adds that bot's chats alone."""
    user_id = _user()
    if not user_id:
        return _error("Not authenticated", 401)
    try:
        found = exporter.summary(user_id)
        ref = request.args.get("bot")
        if ref is not None:
            bot_key = _bot_key(user_id, ref)
            if bot_key is None:
                return _error(agent_db.BOT_NOT_FOUND, 404)
            bot_id = None if bot_key == memory.BUILTIN_BOT else bot_key
            totals = agent_transfer_db.chat_totals(user_id, bot_id, every_bot=False)
            found["bot_chats"] = {
                "count": totals.chats,
                "messages": totals.messages,
                "bytes": totals.bytes,
            }
    except (exporter.ExportFailed, SQLAlchemyError):
        logger.exception("Could not count what an agent export holds")
        return _error("Could not read the agent's store. Try again.", 500)
    return _ok({"data": found})


@agent_transfer_bp.route("/export", methods=["GET"])
@check_session_validity
@_api_limit
def export() -> Reply | Response:
    """The agent file to download."""
    user_id = _user()
    if not user_id:
        return _error("Not authenticated", 401)
    ref = request.args.get("bot")
    bot_key = None if ref is None else _bot_key(user_id, ref)
    if ref is not None and bot_key is None:
        return _error(agent_db.BOT_NOT_FOUND, 404)
    scope = exporter.Scope(
        bot_key=bot_key,
        memory=request.args.get("memory", "1") == "1",
        chats=request.args.get("chats") == "1",
    )
    try:
        made = exporter.export(user_id, scope)
    except LookupError:
        return _error(agent_db.BOT_NOT_FOUND, 404)
    except exporter.ExportFailed as failure:
        logger.exception("Could not export the agent of %s", user_id)
        return _error(str(failure), 500)
    response = send_file(
        io.BytesIO(made.data),
        mimetype="application/zip",
        as_attachment=True,
        download_name=made.file_name,
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@agent_transfer_bp.route("/prompt", methods=["GET"])
@check_session_validity
@_api_limit
def prompt() -> Reply:
    """The prompt to paste into another assistant."""
    if not _user():
        return _error("Not authenticated", 401)
    return _ok({"data": {"prompt": assistant.PROMPT, "format": assistant.FORMAT}})


def _too_large(limit: int) -> FileRefused:
    return FileRefused(f"An import is at most {limit // (1024 * 1024)} MB.")


def _body(limit: int) -> bytes:
    declared = request.content_length
    if declared is not None and declared > limit:
        raise _too_large(limit)
    request.max_content_length = limit
    try:
        return request.get_data(cache=False)
    except RequestEntityTooLarge:
        raise _too_large(limit) from None


def _folder(raw: bytes) -> list[tuple[str, bytes]]:
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise FileRefused("The folder could not be read. Choose it again.") from None
    files = body.get("files") if isinstance(body, dict) else None
    if not isinstance(files, list) or len(files) > archive.MAX_ENTRIES:
        raise FileRefused("The folder could not be read. Choose it again.")
    found = []
    for entry in files:
        path = entry.get("path") if isinstance(entry, dict) else None
        text = entry.get("text") if isinstance(entry, dict) else None
        if not isinstance(path, str) or not isinstance(text, str):
            raise FileRefused("The folder could not be read. Choose it again.")
        found.append((path, text.encode("utf-8")))
    return found


def _upload() -> Package:
    """The body read and checked.

    Raises:
        FileRefused: It cannot be imported; the message says why.
    """
    folder = request.args.get("folder") == "1"
    raw = _body(MAX_FOLDER_BODY if folder else archive.MAX_UPLOAD_BYTES)
    files = _folder(raw) if folder else [(request.args.get("file", "")[:300], raw)]
    return intake.package_of(files, now=_now(), today=journal.today())


def _choices() -> dict[str, Any]:
    raw = request.args.get("choices") or "{}"
    if len(raw) > MAX_CHOICES_CHARS:
        raise plan.ChoiceRefused("The choices are too long.")
    try:
        found = json.loads(raw)
    except json.JSONDecodeError:
        raise plan.ChoiceRefused("The choices could not be read.") from None
    if not isinstance(found, dict):
        raise plan.ChoiceRefused("The choices could not be read.")
    bots_raw = found.get("bots")
    if isinstance(bots_raw, dict):
        found["bots"] = {str(key): value for key, value in bots_raw.items()}
    return found


def _planned(user_id: str) -> tuple[plan.Plan, plan.Here]:
    """The upload's plan with the trader's choices.

    Raises:
        FileRefused: The upload cannot be imported.
        ChoiceRefused: A choice cannot be used.
        SQLAlchemyError: The store could not be read.
    """
    pkg = _upload()
    here = plan.here_now(user_id, pkg.sha256, journal.today(), _now())
    return plan.planned(pkg, _choices(), here), here


@agent_transfer_bp.route("/check", methods=["POST"])
@check_session_validity
@_transfer_limit
def check() -> Reply:
    """What importing the body would add, merge and skip. Nothing is stored."""
    user_id = _user()
    if not user_id:
        return _error("Not authenticated", 401)
    try:
        work, here = _planned(user_id)
    except (FileRefused, plan.ChoiceRefused) as refusal:
        return _error(str(refusal), 400)
    except SQLAlchemyError:
        logger.exception("Could not plan an agent import for %s", user_id)
        return _error("Could not read the agent's store. Try again.", 500)
    finally:
        agent_db.db_session.rollback()
    return _ok({"data": plan.view(work, here)})


@agent_transfer_bp.route("/import", methods=["POST"])
@check_session_validity
@_transfer_limit
def import_file() -> Reply:
    """Import the body with the trader's choices, all in one transaction."""
    user_id = _user()
    if not user_id:
        return _error("Not authenticated", 401)
    try:
        work, _here = _planned(user_id)
        if work.blocked:
            raise plan.ChoiceRefused(work.blocked)
        done = importer.run(user_id, work)
    except (FileRefused, plan.ChoiceRefused) as refusal:
        agent_db.db_session.rollback()
        return _error(str(refusal), 400)
    except importer.ImportFailed as failure:
        return _error(str(failure), 409)
    except SQLAlchemyError:
        agent_db.db_session.rollback()
        logger.exception("Could not plan an agent import for %s", user_id)
        return _error("Could not read the agent's store. Try again.", 500)
    logger.info("An agent file was imported (%s)", work.package.kind)
    return _ok({"data": importer.result(done, work, journal.today())}, 201)
