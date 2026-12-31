"""What changed in a bot, field by field, so the trader can see how their bot
came to be as it is and put earlier instructions back.

Security invariant: every value is kept with secrets masked, and an earlier
version of the instructions is offered back only when masking left it whole,
so the editor never puts a redaction mark where a key was.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from database import agent_db
from services.agent import memory

ONE_LINE = 200
RESTORABLE = "instructions"
QUOTED = frozenset({"name", "description"})

#: Every field the history keeps, in the editor's order. Position is left out:
#: it is the sidebar order, changed by dragging.
LABELS = {
    "name": "Name",
    "description": "Description",
    "instructions": "Instructions",
    "color": "Colour",
    "face_color": "Face",
    "shape": "Shape",
    "model_id": "Model",
    "reasoning_effort": "Reasoning",
    "toolkits": "Tools",
    "connectors": "External data",
    "skills": "Skills",
    "may_trade": "Trading",
    "paper": "Paper trading",
    "archived": "Archived",
    "automations_on": "Automations",
}
UNSET = {
    "description": "none",
    "face_color": "cut out",
    "shape": "candle",
    "model_id": "the default model",
    "reasoning_effort": "the model's own",
    "toolkits": "all",
    "connectors": "all",
}


def _value(field: str, value: Any) -> str:
    if value is None or value == "":
        return UNSET.get(field, "none")
    if isinstance(value, bool):
        return "on" if value else "off"
    if field == "model_id":
        row = agent_db.get_model(int(value))
        return agent_db.shown_name(row) if row is not None else f"model {value}"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value) or "none"
    text = " ".join(str(value).split())[:ONE_LINE]
    return f'"{text}"' if field in QUOTED else text


def _instructions(before: str | None, after: str | None) -> agent_db.BotChange:
    old, new = before or "", after or ""
    kept_old = memory.mask(old)
    return agent_db.BotChange(
        field=RESTORABLE,
        summary=f"{LABELS[RESTORABLE]}: {len(old):,} to {len(new):,} characters",
        before=kept_old,
        after=memory.mask(new),
        restorable=kept_old == old,
    )


def _archive(before: bool, after: bool) -> agent_db.BotChange:
    shown = {True: "archived", False: "in the sidebar"}
    return agent_db.BotChange(
        "archived", "Archived" if after else "Restored", shown[before], shown[after]
    )


def changes(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[agent_db.BotChange]:
    """The fields that differ between two states of a bot, in the editor's order."""
    found: list[agent_db.BotChange] = []
    for field, label in LABELS.items():
        old, new = before.get(field), after.get(field)
        if old == new or (field == "skills" and not old and not new):
            continue
        if field == RESTORABLE:
            found.append(_instructions(old, new))
            continue
        if field == "archived":
            found.append(_archive(bool(old), bool(new)))
            continue
        shown_old, shown_new = memory.mask(_value(field, old)), memory.mask(_value(field, new))
        found.append(
            agent_db.BotChange(field, f"{label}: {shown_old} to {shown_new}", shown_old, shown_new)
        )
    return found
