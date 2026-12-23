"""What the names of a view's program stand for, followed without drawing the view.

A name stands for its statement, a field or an index for an entry of a written
value, and the variable of an ``@Each`` for one item of its list: :class:`Loops`
replaces a loop over a written list by what it draws for each item, so a check
sees the same parts with and without a loop.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from services.agent import openui_lang
from services.agent.openui_lang import Node, Program, Statement

__all__ = [
    "MAX_PATH",
    "MAX_STEPS",
    "Budget",
    "Loops",
    "TooLarge",
    "index_key",
    "resolved",
    "reused_loop_variable",
    "settled",
]

#: Nodes one program's check may visit. A view of the longest markup visits a
#: tenth of this; a list reused by hundreds of parts would multiply without end.
MAX_STEPS = 300_000
#: How many fields and indexes into one value are followed.
MAX_PATH = 32
#: The most nodes the loops of one program are written out to.
MAX_WRITTEN_OUT = 30_000


class TooLarge(Exception):
    """The program reuses its lists and names more than one check may follow."""


@dataclass
class Budget:
    """The steps left to one check."""

    left: int = MAX_STEPS

    def spend(self, steps: int = 1) -> None:
        self.left -= steps
        if self.left < 0:
            raise TooLarge


def index_key(index: Node) -> str | None:
    """The entry a written index names, or None when only the drawn view knows it."""
    value = index.value if isinstance(index, openui_lang.Lit) else None
    return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) else None


def resolved(program: Program, node: Node) -> Node:
    """The expression a name stands for, or ``node`` itself."""
    for _step in range(openui_lang.LITERAL_CHAIN):
        if not isinstance(node, openui_lang.Ref) or node.name not in program.statements:
            break
        node = program.statements[node.name].value
    return node


def settled(program: Program, budget: Budget, node: Node, depth: int = 0) -> Node:
    """The expression a name, or a field or an index of a written value, stands for.

    ``node`` itself when only the drawn view knows it.
    """
    budget.spend()
    node = resolved(program, node)
    if depth > MAX_PATH or not isinstance(node, openui_lang.Member | openui_lang.Index):
        return node
    holder = settled(program, budget, node.target, depth + 1)
    key = node.field if isinstance(node, openui_lang.Member) else index_key(node.index)
    found: Node | None = None
    if isinstance(holder, openui_lang.Obj):
        budget.spend(len(holder.entries))
        found = dict(holder.entries).get(key) if key is not None else None
    elif isinstance(holder, openui_lang.Arr) and isinstance(node, openui_lang.Member):
        budget.spend(len(holder.items))
        return openui_lang.Arr(tuple(openui_lang.Member(item, node.field) for item in holder.items))
    elif isinstance(holder, openui_lang.Arr) and key is not None and key.isdecimal():
        found = holder.items[int(key)] if int(key) < len(holder.items) else None
    return node if found is None else settled(program, budget, found, depth + 1)


@dataclass
class _LoopVariables:
    """The variables of the ``@Each`` calls an expression draws, through the names it reads."""

    program: Program
    budget: Budget
    _named: dict[str, frozenset[str]] = field(default_factory=dict)

    def inside(self, node: Node, bound: frozenset[str] = frozenset()) -> frozenset[str]:
        """Those of ``node``, in which ``bound`` are the variables of the loops around it."""
        found: set[str] = set()
        for part in openui_lang.walk(node):
            self.budget.spend()
            variable = (
                openui_lang.loop_variable(part) if isinstance(part, openui_lang.Call) else None
            )
            if variable is not None:
                found.add(variable)
        for name in set(openui_lang.free_names(node, bound)):
            found |= self.named(name)
        return frozenset(found)

    def named(self, name: str) -> frozenset[str]:
        if name not in self._named:
            # A name that reads itself draws nothing, so an empty answer only ends the walk.
            self._named[name] = frozenset()
            statement = self.program.statements.get(name)
            if statement is not None and statement.kind == "value":
                self._named[name] = self.inside(statement.value)
        return self._named[name]


def reused_loop_variable(program: Program, budget: Budget) -> str | None:
    """A variable that an ``@Each`` shares with one inside it, where only the outer item is seen."""
    variables = _LoopVariables(program, budget)
    for _statement, call in program.calls():
        variable = openui_lang.loop_variable(call)
        if variable is not None and variable in variables.inside(
            call.args[2], frozenset({variable})
        ):
            return variable
    return None


@dataclass(frozen=True)
class _Around:
    """The loops around a node: what each variable stands for, and those its statement names.

    lang-core 1.3 puts an item into the whole of its loop's template first, so
    in loops that share a variable the item of the outermost one is drawn. A
    name is a variable only inside a loop of its own statement.
    """

    items: Mapping[str, Node] = field(default_factory=dict)
    variables: frozenset[str] = frozenset()
    #: The names written out to reach the node.
    names: frozenset[str] = frozenset()

    def inside(self, variable: str, item: Node) -> _Around:
        """Around what a loop over ``variable`` draws of ``item``."""
        items = {variable: item, **self.items}
        return replace(self, items=items, variables=self.variables | {variable})


@dataclass
class Loops:
    """A program without its ``@Each`` calls over written lists, which :attr:`out` holds.

    Such a call becomes the list of what it draws for each item. The variable of
    any other loop becomes a name of its own that stands for one item of its
    list.

    Raises:
        TooLarge: The program takes more steps than ``budget`` has left.
    """

    source: Program
    budget: Budget
    out: Program = field(init=False)
    _variables: _LoopVariables = field(init=False)
    _left: int = MAX_WRITTEN_OUT
    _visited: set[str] = field(default_factory=set)
    _complete: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.out = replace(self.source, statements=dict(self.source.statements))
        self._variables = _LoopVariables(self.source, self.budget)
        for name in self.source.statements:
            self._statement(name)

    def written_out(self, node: Node) -> Node:
        """``node``, an expression of the program, without its loops."""
        return self._node(node, _Around())

    def _statement(self, name: str) -> None:
        if name in self._visited:
            return
        self._visited.add(name)
        statement = self.source.statements[name]
        value = self._node(statement.value, _Around())
        if value is not statement.value:
            self.out.statements[name] = replace(statement, value=value)

    def _node(self, node: Node, around: _Around) -> Node:
        """``node`` with the loop variables around it replaced by what they stand for."""
        self.budget.spend()
        if isinstance(node, openui_lang.Ref):
            return self._name(node, around)
        variable = openui_lang.loop_variable(node) if isinstance(node, openui_lang.Call) else None
        if variable is not None and isinstance(node, openui_lang.Call):
            return self._loop(node, variable, around)
        return openui_lang.rebuilt(node, lambda part: self._node(part, around))

    def _name(self, node: openui_lang.Ref, around: _Around) -> Node:
        statement = self.source.statements.get(node.name)
        if node.name in around.variables:
            # A list that reads its own loop's variable finds an answer of that name, or nothing.
            is_read = statement is not None and statement.kind == "query"
            return around.items.get(node.name, node if is_read else openui_lang.Lit(None))
        if statement is None or not around.items or node.name in around.names:
            return node
        if self._variables.named(node.name).isdisjoint(around.items):
            return node
        within = replace(around, variables=frozenset(), names=around.names | {node.name})
        return self._node(statement.value, within)

    def _loop(self, node: openui_lang.Call, variable: str, around: _Around) -> Node:
        listed = self._node(node.args[0], replace(around, variables=around.variables | {variable}))
        drawn, items = node.args[2], self._items(listed)
        if items is not None:
            nodes = len(items) * sum(1 for _part in openui_lang.walk(drawn))
            if nodes <= self._left:
                self._left -= nodes
                each = (self._node(drawn, around.inside(variable, item)) for item in items)
                return openui_lang.Arr(tuple(each))
        own = f"{variable}#{len(self.out.statements)}"
        one_item = openui_lang.Call("First", (listed,), at=True)
        self.out.statements[own] = Statement(own, one_item, "value")
        item = self._node(drawn, around.inside(variable, openui_lang.Ref(own)))
        return replace(node, args=(listed, openui_lang.Lit(own), item))

    def _items(self, listed: Node) -> tuple[Node, ...] | None:
        """The items of a written list, whose own loops are written out first."""
        names: list[str] = []
        pending = [listed]
        while pending:
            for part in openui_lang.walk(pending.pop()):
                self.budget.spend()
                if not isinstance(part, openui_lang.Ref) or part.name in self._complete:
                    continue
                if part.name in self.source.statements and part.name not in names:
                    names.append(part.name)
                    pending.append(self.source.statements[part.name].value)
        for name in reversed(names):
            self._statement(name)
        self._complete.update(names)
        found = settled(self.out, self.budget, listed)
        return found.items if isinstance(found, openui_lang.Arr) else None
