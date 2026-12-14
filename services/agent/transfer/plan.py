"""What an import would add, merge and skip, worked out before anything is written.

The review shows a :class:`Plan`; the import works out the same plan again in its
own transaction and writes it, so what the trader read is what is stored, or,
when the agent changed in between, nothing is.

Security invariant: nothing from a file reaches a bot here (its prompt, tools,
connectors or switches) unless the trader saw that exact item on the review and
ticked it. Every bot of a file goes into a new bot, which never trades, unless
the trader chose a bot here for it.

Merge rules: a bot merged into one here keeps its own name, look, tools, model,
connectors and switches. Its notes gain only the file's entries the trader
ticked; the others go to its memory archive, which no turn reads unasked.
Something already here (the same fact, skill, routine, watch, call or chat) is
skipped, so a file merged twice into the same bot adds nothing the second time.
A skill whose name is taken by a different skill comes in under a new name. A
fact the trader told a bot to forget never comes back.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any
from urllib.parse import urlsplit

from database import agent_db, agent_transfer_db
from services.agent import bots, learned_skills, memory
from services.agent.mcp import registry, store
from services.agent.skills import registry as skill_registry
from services.agent.skills import uploads
from services.agent.skills.loader import SKILL_FILE
from services.agent.transfer import package, settings_policy, skill_packs
from services.agent.transfer.package import Connector, FileRefused, SkillPack

NEW = "new"
BUILTIN = "builtin"
Target = int | str
#: The fields a merge writes into a bot here, and only when the trader ticked them for it
#: after reading the file's exact text: a job and instructions.
TAKE_FIELDS = ("description", "instructions")
_TAKE_NAMES = {"description": "job", "instructions": "instructions"}
_COUNTED = ("facts", "skills", "routines", "watches", "calls", "chats")
_NAME_LINE = re.compile(r"(?m)^name:[^\n]*$")
_SHOWN_PROFILE = ("description", "instructions", "color", "face_color", "shape", "toolkits")


class ChoiceRefused(ValueError):
    """The trader's choices for an import cannot be used; ``str()`` says why."""


@dataclass
class BotPlan:
    """One bot of the file and what it brings to the bot it goes into.

    Attributes:
        target: :data:`NEW`, :data:`BUILTIN` or a bot's id here.
        values: A new bot's fields; None when it merges into one here.
        offered: The file's job and instructions a merge may write, each different from the
            bot's here; the review shows them word for word.
        fill: What the merge writes: ``offered`` when the trader ticked it, else nothing.
        notes: The entries written to the bot's notes, which every turn reads: all of the
            file's for a new bot, only those the trader ticked for a bot here.
        offered_notes: For a bot here, each of the file's entries it does not hold yet, as it
            would be written; the review shows each one, and an unticked one goes to the
            archive.
        archive: The entries written to the bot's memory archive, which no turn reads unasked.
        skills: Each learned skill under the name it takes here, with its name in the file.
        skipped: How many of each kind were already here, by kind.
        renamed: ``{"what", "from", "to"}`` for each thing that took a new name.
    """

    source: package.Bot
    target: Target
    target_name: str
    values: dict[str, Any] | None = None
    offered: dict[str, Any] = field(default_factory=dict)
    fill: dict[str, Any] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    offered_notes: list[str] = field(default_factory=list)
    archive: list[str] = field(default_factory=list)
    skills: list[tuple[package.LearnedSkill, str]] = field(default_factory=list)
    routines: list[package.Routine] = field(default_factory=list)
    watches: list[package.Watch] = field(default_factory=list)
    calls: list[package.Call] = field(default_factory=list)
    chats: list[package.Chat] = field(default_factory=list)
    skipped: dict[str, int] = field(default_factory=dict)
    renamed: list[dict[str, str]] = field(default_factory=list)
    said: list[str] = field(default_factory=list)

    @property
    def bot_id(self) -> int | None:
        """The bot here, None for the built-in bot; only for a merge."""
        return self.target if isinstance(self.target, int) else None

    @property
    def bot_key(self) -> int:
        return self.target if isinstance(self.target, int) else memory.BUILTIN_BOT

    def skip(self, what: str, count: int = 1) -> None:
        self.skipped[what] = self.skipped.get(what, 0) + count


@dataclass(frozen=True)
class Ticked:
    """What the trader ticked for one bot of the file that merges into a bot here.

    Attributes:
        take: The file's job and instructions, as the review showed them.
        notes: The file's notes for its notes, each by the text the review showed.
    """

    take: bool = False
    notes: Collection[str] = ()


NOTHING_TICKED = Ticked()


@dataclass(frozen=True)
class ConnectorOffer:
    """One of the trader's connectors that a file's connector is, offered unticked."""

    key: str
    here: str
    title: str
    host: str
    taken: bool


@dataclass
class Plan:
    """A whole import.

    Attributes:
        connector_keys: Each connector key in the file, as the key it has here: a connector
            the import adds, or one of the trader's that the trader ticked.
        connector_offers: Each of the trader's connectors a file's connector is, which a new
            bot of the file gets only when ticked.
        settings: The file's settings that differ from these, offered or not.
        apply_settings: Whether the offered ones are applied.
        earlier: The id of the earlier import of this same file, if any.
        blocked: Why these choices cannot be imported as they stand; the review still
            shows them, so the trader can choose again.
    """

    package: package.Package
    bots: list[BotPlan]
    packs: list[SkillPack] = field(default_factory=list)
    packs_skipped: list[str] = field(default_factory=list)
    packs_renamed: list[dict[str, str]] = field(default_factory=list)
    connectors: list[Connector] = field(default_factory=list)
    connector_keys: dict[str, str] = field(default_factory=dict)
    connector_offers: list[ConnectorOffer] = field(default_factory=list)
    settings: list[settings_policy.SettingChoice] = field(default_factory=list)
    apply_settings: bool = False
    earlier: int | None = None
    said: list[str] = field(default_factory=list)
    blocked: str | None = None

    def offered_settings(self) -> dict[str, Any]:
        if not self.apply_settings:
            return {}
        return {choice.key: choice.value for choice in self.settings if choice.offered}


@dataclass(frozen=True)
class Here:
    """What the agent holds now, read once for a plan."""

    user_id: str
    bots: list[dict[str, Any]]
    builtin: dict[str, Any]
    today: date
    now: datetime
    earlier_bots: dict[str, int] = field(default_factory=dict)
    earlier: int | None = None


def _bot_named(here: Here, bot_id: int) -> dict[str, Any] | None:
    return next((row for row in here.bots if row["id"] == bot_id), None)


def earlier_target(bot: package.Bot, here: Here) -> Target | None:
    """The bot an earlier import of this same file put ``bot`` into, if it is still here."""
    earlier = here.earlier_bots.get(bot.key)
    if earlier == memory.BUILTIN_BOT:
        return BUILTIN
    if earlier is not None and _bot_named(here, earlier) is not None:
        return earlier
    return None


def _chosen(raw: Any, here: Here) -> Target:
    if raw in (NEW, BUILTIN):
        return str(raw)
    if isinstance(raw, bool) or not isinstance(raw, int) or _bot_named(here, raw) is None:
        raise ChoiceRefused("Choose a bot you have, the built-in bot, or a new bot.")
    return raw


@dataclass(frozen=True)
class Targets:
    """Where each bot of the file goes, by its key, and why that cannot be imported, if so."""

    found: dict[str, Target]
    blocked: str | None


def _defaults(pkg: package.Package, chosen: Mapping[str, Target]) -> dict[str, Target]:
    """Each bot the trader left to the default: a new bot, which never trades.

    Security invariant: no bot of a file goes into a bot here unless the trader chose it, by
    name, an earlier import or anything else, since a bot here may place orders and reads its
    notes every turn.
    """
    return {bot.key: NEW for bot in pkg.bots if bot.key not in chosen}


def _blocked(found: Mapping[str, Target], here: Here) -> str | None:
    merged = [target for target in found.values() if target != NEW]
    if len(merged) != len(set(merged)):
        return "Two bots of the file go into the same bot. Choose another for one."
    added = sum(1 for target in found.values() if target == NEW)
    if added and len(here.bots) + added > bots.MAX_BOTS:
        return (
            f"You have {len(here.bots)} bots and OpenAlgo keeps at most {bots.MAX_BOTS}. "
            "Merge some of the file's bots into yours, or delete bots you no longer use."
        )
    return None


def targets(pkg: package.Package, choices: Mapping[str, Any], here: Here) -> Targets:
    """Where each bot of the file goes: the trader's choice, else a default no other takes.

    Raises:
        ChoiceRefused: A choice names no bot.
    """
    chosen = {
        bot.key: _chosen(choices[bot.key], here)
        for bot in pkg.bots
        if choices.get(bot.key) is not None
    }
    found = {**chosen, **_defaults(pkg, chosen)}
    ordered = {bot.key: found[bot.key] for bot in pkg.bots}
    return Targets(ordered, _blocked(ordered, here))


def _new_values(bot: package.Bot, connector_keys: Mapping[str, str]) -> dict[str, Any]:
    """A new bot's fields: the file's profile, never trading, no skill on, no model."""
    values = {name: bot.profile.get(name) for name in agent_db.BOT_FIELDS if name in bot.profile}
    values.update(
        may_trade=False,
        paper=bot.switches.get("paper") is True,
        skills=[],
        model_id=None,
        reasoning_effort=None,
        archived=False,
        automations_on=True,
    )
    allowed = bot.profile.get("connectors")
    if allowed is not None:
        values["connectors"] = sorted(
            {connector_keys[key] for key in allowed if key in connector_keys}
        )
    return values


def _words(text: Any) -> str:
    return " ".join(str(text or "").split())


def _offered(bot: package.Bot, row: Mapping[str, Any]) -> dict[str, Any]:
    """The file's job and instructions that differ from the bot's here."""
    return {
        name: bot.profile[name]
        for name in TAKE_FIELDS
        if _words(bot.profile.get(name)) and _words(bot.profile.get(name)) != _words(row.get(name))
    }


def _profile_lines(plan: BotPlan, today: date) -> list[str]:
    """The file's job and instructions as archive entries, for a bot here that keeps its own."""
    kept = [name for name in plan.offered if name not in plan.fill]
    if not kept:
        return []
    named = " and ".join(_TAKE_NAMES[name] for name in kept)
    plan.said.append(f"It keeps its own {named}; the file's are in its memory archive.")
    lines = []
    for name in kept:
        source = memory.imported_source(f"{_TAKE_NAMES[name]} of {plan.source.name}")
        lines += [
            f"- {today.isoformat()} · {source} · {memory.clean(line)}"
            for line in memory.note_lines(str(plan.offered[name]))
            if line.strip()
        ]
    return lines


def _memory(
    plan: BotPlan,
    state: agent_db.MemoryState,
    today: date,
    where: str,
    ticked: Collection[str] = (),
) -> None:
    """The file's notes and archive, each line marked as imported from ``where``.

    A new bot's notes are the file's. For a bot here, each new note is offered, and only a
    ``ticked`` one, by the text the review showed, goes into its notes; the rest go to its
    archive.
    """
    phrases = memory.forgotten(state)
    lines = [line for line in memory.note_lines(f"{state.notes}\n{state.archive}") if line.strip()]
    known = [memory.fact_of(line) for line in lines]
    unticked: list[str] = []
    for line in plan.source.notes:
        fact = memory.fact_of(line)
        if memory.names_forgotten(line, phrases) or any(memory.same_fact(fact, k) for k in known):
            plan.skip("facts")
            continue
        known.append(fact)
        entry = memory.imported_line(line, where, today)
        if plan.target == NEW:
            plan.notes.append(entry)
            continue
        plan.offered_notes.append(entry)
        (plan.notes if entry in ticked else unticked).append(entry)
    plan.archive += unticked
    archived = [memory.imported_line(line, where, today) for line in plan.source.archive]
    for line in [*archived, *_profile_lines(plan, today)]:
        fact = memory.fact_of(line)
        if memory.names_forgotten(line, phrases) or any(memory.same_fact(fact, k) for k in known):
            continue
        known.append(fact)
        plan.archive.append(line)


def free_name(name: str, taken: Iterable[str], fold: bool = True) -> str:
    """``name``, or ``name-2``, ``name-3`` ... when it is taken, as a skill name allows."""
    used = {learned_skills.folded(item) if fold else item for item in taken}

    def free(candidate: str) -> bool:
        return (learned_skills.folded(candidate) if fold else candidate) not in used

    if free(name):
        return name
    for number in range(2, 1000):
        candidate = f"{name[: learned_skills.MAX_NAME_CHARS - 4]}-{number}"
        if free(candidate):
            return candidate
    raise FileRefused(f"No free name was left for the skill {name}.")


def _skills(plan: BotPlan, stored: Sequence[agent_db.LearnedSkill]) -> None:
    names = [skill.name for skill in stored]
    for skill in plan.source.skills:
        if any(o.description == skill.description and o.body == skill.body for o in stored):
            plan.skip("skills")
            continue
        if len(names) >= learned_skills.MAX_SKILLS:
            plan.said.append(
                f"The skill {skill.name} was left out: a bot keeps at most "
                f"{learned_skills.MAX_SKILLS} skills."
            )
            continue
        name = free_name(skill.name, names)
        if name != skill.name:
            plan.renamed.append({"what": "skill", "from": skill.name, "to": name})
        names.append(name)
        plan.skills.append((replace(skill, name=name), skill.name))


def _routine_key(values: Mapping[str, Any]) -> tuple[Any, ...]:
    return (
        values.get("name"),
        values.get("task"),
        values.get("trigger"),
        repr(values.get("schedule")),
        repr(values.get("event")),
    )


def _routines(plan: BotPlan, stored: Sequence[Mapping[str, Any]]) -> None:
    known = {_routine_key(routine) for routine in stored}
    room = agent_db.ROUTINES_PER_BOT - len(stored)
    for routine in plan.source.routines:
        key = _routine_key(routine.values)
        if key in known:
            plan.skip("routines")
            continue
        if room <= 0:
            plan.said.append(
                f'The routine "{routine.name}" was left out: a bot has at most '
                f"{agent_db.ROUTINES_PER_BOT} routines."
            )
            continue
        known.add(key)
        room -= 1
        plan.routines.append(routine)


def _watches(plan: BotPlan, stored: Sequence[Mapping[str, Any]]) -> None:
    known = {(w["symbol"], w["exchange"], w["condition"], float(w["level"])) for w in stored}
    room = agent_db.WATCHES_PER_CHAT - len(stored)
    for watch in plan.source.watches:
        key = (watch.symbol, watch.exchange, watch.condition, watch.level)
        if key in known:
            plan.skip("watches")
            continue
        if room <= 0:
            plan.said.append(
                f"The watch on {watch.symbol} was left out: a chat holds at most "
                f"{agent_db.WATCHES_PER_CHAT} watches."
            )
            continue
        known.add(key)
        room -= 1
        plan.watches.append(watch)


def _calls_and_chats(plan: BotPlan, user_id: str, merging: bool) -> None:
    calls = agent_transfer_db.call_keys(user_id, plan.bot_id) if merging else set()
    for call in plan.source.calls:
        if (call.at, call.tool) in calls:
            plan.skip("calls")
            continue
        calls.add((call.at, call.tool))
        plan.calls.append(call)
    chats = agent_transfer_db.chat_keys(user_id, plan.bot_id) if merging else set()
    for chat in plan.source.chats:
        if (chat.title, chat.created_at) in chats:
            plan.skip("chats")
            continue
        chats.add((chat.title, chat.created_at))
        plan.chats.append(chat)


def bot_plan(
    bot: package.Bot,
    target: Target,
    here: Here,
    connector_keys: Mapping[str, str],
    *,
    where: str,
    ticked: Ticked = NOTHING_TICKED,
) -> BotPlan:
    """What ``bot`` of the file ``where`` brings to ``target``, with what the trader ticked
    for the bot it merges into.

    Raises:
        SQLAlchemyError: The agent's store could not be read.
    """
    if target == NEW:
        plan = BotPlan(bot, NEW, bot.name, values=_new_values(bot, connector_keys))
        _memory(plan, agent_db.MemoryState(), here.today, where)
        _skills(plan, [])
        _routines(plan, [])
        _watches(plan, [])
        _calls_and_chats(plan, here.user_id, merging=False)
        return plan
    row = here.builtin if target == BUILTIN else _bot_named(here, int(target))
    if row is None:
        raise ChoiceRefused("Choose a bot you have, the built-in bot, or a new bot.")
    offered = _offered(bot, row)
    plan = BotPlan(
        bot,
        BUILTIN if target == BUILTIN else int(target),
        str(row["name"]),
        offered=offered,
        fill=dict(offered) if ticked.take else {},
    )
    state = agent_db.read_memory(here.user_id, plan.bot_key)
    stored_skills = agent_db.list_learned_skills(here.user_id, plan.bot_key)
    stored_routines = agent_db.list_routines(here.user_id, plan.bot_id)
    stored_watches = agent_db.active_watches_of(here.user_id, plan.bot_id)
    if None in (state, stored_skills, stored_routines, stored_watches):
        raise FileRefused("The agent's store could not be read. Try again.")
    assert state is not None and stored_skills is not None
    assert stored_routines is not None and stored_watches is not None
    _memory(plan, state, here.today, where, ticked.notes)
    _skills(plan, stored_skills)
    _routines(plan, stored_routines)
    _watches(plan, stored_watches)
    _calls_and_chats(plan, here.user_id, merging=True)
    return plan


def _content(files: Mapping[str, str]) -> str:
    """A pack's digest as if it had no name, which finds one imported before under another."""
    text = files.get(SKILL_FILE, "")
    return uploads.digest({**files, SKILL_FILE: _NAME_LINE.sub("name:", text, count=1)})


def _packs(plan: Plan, stored: Sequence[Mapping[str, Any]]) -> None:
    names = [str(pack["name"]) for pack in stored]
    contents = {_content(pack.get("files") or {}) for pack in stored}
    builtin = set(skill_registry.builtin_names())
    for pack in plan.package.packs:
        content = _content(pack.files)
        if content in contents:
            plan.packs_skipped.append(pack.name)
            continue
        name = free_name(pack.name, [*names, *builtin], fold=False)
        if name != pack.name:
            plan.packs_renamed.append({"what": "uploaded skill", "from": pack.name, "to": name})
            pack = skill_packs.renamed(pack, name)
        names.append(name)
        contents.add(content)
        plan.packs.append(pack)


def _normal_url(url: str) -> str:
    """An address as a file holds it, so a file's address still finds the connector here."""
    return (package.portable_address(url).url or url).strip().rstrip("/").lower()


def _known(connector: Connector, places: Mapping[str, list[tuple[str, str]]]) -> str | None:
    """The connector here a file's connector is: on its host, the one of its key or title; and
    when the file holds its whole address, the first there."""
    here = places.get(_normal_url(connector.url), []) if connector.url else []
    title = connector.title.casefold().strip()
    same = [key for key, named in here if key == connector.key or (title and named == title)]
    if same:
        return same[0]
    return here[0][0] if here and not connector.address_hidden else None


def _host(url: str) -> str:
    return urlsplit(url).hostname or ""


def _offer(plan: Plan, connector: Connector, row: store.ConnectorRow, ticked: bool) -> None:
    """Offer the trader's own connector ``row`` for the file's ``connector``.

    Security invariant: a connector here holds the trader's address and key, so no bot of a
    file gets one unless the trader ticked it on the review, which names it and its host.
    """
    plan.connector_offers.append(
        ConnectorOffer(connector.key, row.key, row.title or row.key, _host(row.url), ticked)
    )
    if ticked:
        plan.connector_keys[connector.key] = row.key


def _connectors(
    plan: Plan, rows: Sequence[store.ConnectorRow], ticked: Collection[str] = ()
) -> None:
    places: dict[str, list[tuple[str, str]]] = {}
    for row in rows:
        if row.source == registry.SOURCE_CUSTOM:
            places.setdefault(_normal_url(row.url), []).append(
                (row.key, row.title.casefold().strip())
            )
    by_key = {row.key: row for row in rows}
    room = store.MAX_CUSTOM - sum(len(found) for found in places.values())
    for connector in plan.package.connectors:
        if connector.source != registry.SOURCE_CUSTOM:
            if connector.key in by_key:
                _offer(plan, connector, by_key[connector.key], connector.key in ticked)
            else:
                plan.said.append(
                    f"The connector {connector.title or connector.key} comes with a module "
                    "this OpenAlgo does not have, so it was left out."
                )
            continue
        known = _known(connector, places)
        if known is not None:
            _offer(plan, connector, by_key[known], connector.key in ticked)
            continue
        if not _usable_url(connector.url) or room <= 0:
            plan.said.append(
                f"The connector {connector.title or connector.key} was left out: "
                + ("its address cannot be used here." if room > 0 else "you have 20 already.")
            )
            continue
        room -= 1
        places.setdefault(_normal_url(connector.url), []).append(
            (connector.key, connector.title.casefold().strip())
        )
        plan.connectors.append(connector)
        if connector.address_hidden:
            plan.said.append(
                f"The connector {connector.title or connector.key} comes off, its address "
                "missing its values: give it the real address before you test it."
            )


def _usable_url(url: str) -> bool:
    try:
        store.check_url(url)
    except store.StoreError:
        return False
    return url.startswith("https://")


def here_now(user_id: str, sha256: str, today: date, now: datetime) -> Here:
    """What the agent holds now, for a plan.

    Raises:
        SQLAlchemyError: The store could not be read.
    """
    earlier = agent_transfer_db.transfer_of(user_id, sha256)
    return Here(
        user_id=user_id,
        bots=agent_db.list_bots(user_id),
        builtin=agent_db.bot_to_dict(agent_db.builtin_bot()),
        today=today,
        now=now,
        earlier_bots=dict(earlier.bots or {}) if earlier is not None else {},
        earlier=earlier.id if earlier is not None else None,
    )


def _ticked_notes(raw: Any) -> dict[str, frozenset[str]]:
    """The file's notes the trader ticked, by bot key, as the review showed them."""
    raw = raw or {}
    if not isinstance(raw, dict) or any(
        not isinstance(lines, list) or any(not isinstance(line, str) for line in lines)
        for lines in raw.values()
    ):
        raise ChoiceRefused("notes is a list of the ticked lines for each bot of the file.")
    return {str(key): frozenset(lines) for key, lines in raw.items()}


def _ticked_connectors(raw: Any) -> frozenset[str]:
    """The file's connectors for which the trader ticked one of theirs."""
    raw = raw or {}
    if not isinstance(raw, dict) or any(not isinstance(v, bool) for v in raw.values()):
        raise ChoiceRefused("connectors is true or false for each connector of the file.")
    return frozenset(str(key) for key, taken in raw.items() if taken)


def planned(pkg: package.Package, choices: Mapping[str, Any], here: Here) -> Plan:
    """The whole import of ``pkg`` with the trader's ``choices``.

    Raises:
        ChoiceRefused: A choice cannot be used.
        FileRefused: The store could not be read.
        SQLAlchemyError: A read failed.
    """
    raw_bots = choices.get("bots") or {}
    if not isinstance(raw_bots, dict):
        raise ChoiceRefused("bots is a choice for each bot of the file.")
    take = choices.get("take") or {}
    if not isinstance(take, dict) or any(not isinstance(v, bool) for v in take.values()):
        raise ChoiceRefused("take is true or false for each bot of the file.")
    apply_settings = choices.get("settings", False)
    if not isinstance(apply_settings, bool):
        raise ChoiceRefused("settings is true or false.")
    notes = _ticked_notes(choices.get("notes"))
    plan = Plan(pkg, [], apply_settings=apply_settings, earlier=here.earlier)
    plan.said += list(pkg.left_out)
    _connectors(plan, store.read_rows(), _ticked_connectors(choices.get("connectors")))
    stored_packs = agent_db.list_uploaded_skills(files=True)
    if stored_packs is None:
        raise FileRefused("The agent's store could not be read. Try again.")
    _packs(plan, stored_packs)
    chosen = targets(pkg, raw_bots, here)
    plan.blocked = chosen.blocked
    plan.bots = [
        bot_plan(
            bot,
            chosen.found[bot.key],
            here,
            plan.connector_keys,
            where=pkg.label,
            ticked=Ticked(take.get(bot.key) is True, notes.get(bot.key, ())),
        )
        for bot in pkg.bots
    ]
    plan.settings = settings_policy.choices(pkg.settings)
    return plan


def _counts(bot: BotPlan) -> dict[str, dict[str, int]]:
    added = {
        "facts": len(bot.notes),
        "skills": len(bot.skills),
        "routines": len(bot.routines),
        "watches": len(bot.watches),
        "calls": len(bot.calls),
        "chats": len(bot.chats),
    }
    return {what: {"added": added[what], "skipped": bot.skipped.get(what, 0)} for what in _COUNTED}


def _bot_view(bot: BotPlan, here: Here) -> dict[str, Any]:
    options: list[dict[str, Any]] = [
        {"value": NEW, "label": "A new bot"},
        {"value": BUILTIN, "label": str(here.builtin["name"])},
        *({"value": row["id"], "label": str(row["name"])} for row in here.bots),
    ]
    return {
        "key": bot.source.key,
        "name": bot.source.name,
        "builtin": bot.source.builtin,
        "profile": {name: bot.source.profile.get(name) for name in _SHOWN_PROFILE},
        "target": bot.target,
        "target_name": bot.target_name,
        "targets": options,
        "offers": [name for name in TAKE_FIELDS if name in bot.offered],
        "fills": [name for name in TAKE_FIELDS if name in bot.fill],
        "note_offers": bot.offered_notes,
        "note_takes": [line for line in bot.offered_notes if line in bot.notes],
        "earlier": earlier_target(bot.source, here),
        "switches": bot.source.switches,
        "counts": _counts(bot),
        "archive_lines": len(bot.archive),
        "renamed": bot.renamed,
        "notes": bot.said,
    }


def nothing_new(plan: Plan) -> bool:
    """Whether the import would add nothing at all."""
    return not (
        plan.packs
        or plan.connectors
        or plan.offered_settings()
        or any(
            bot.target == NEW
            or bot.fill
            or bot.notes
            or bot.archive
            or bot.skills
            or bot.routines
            or bot.watches
            or bot.calls
            or bot.chats
            for bot in plan.bots
        )
    )


def view(plan: Plan, here: Here) -> dict[str, Any]:
    """The review the trader reads before importing."""
    pkg = plan.package
    return {
        "kind": pkg.kind,
        "label": pkg.label,
        "exported_at": pkg.exported_at,
        "openalgo_version": pkg.openalgo_version,
        "imported_before": plan.earlier is not None,
        "bots": [_bot_view(bot, here) for bot in plan.bots],
        "packs": {
            "added": [pack.name for pack in plan.packs],
            "skipped": plan.packs_skipped,
            "renamed": plan.packs_renamed,
        },
        "connectors": {
            "added": [c.title or c.key for c in plan.connectors],
            "offered": [
                {"key": offer.key, "title": offer.title, "host": offer.host, "taken": offer.taken}
                for offer in plan.connector_offers
            ],
        },
        "settings": [
            {
                "key": choice.key,
                "value": choice.shown,
                "here": choice.here,
                "offered": choice.offered,
                "reason": choice.reason,
            }
            for choice in plan.settings
        ],
        "notes": plan.said,
        "nothing_new": nothing_new(plan),
        "blocked": plan.blocked,
    }
