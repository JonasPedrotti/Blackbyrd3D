"""List Item, Remove Item, Merge and Weave."""

from __future__ import annotations

from . import COMPONENTS, Component, Result
from ..kinds import WyrmError, Port
from ..tree import Tree


def _list_item(L, i):
    if not L:
        raise WyrmError("The list is empty")
    # a fraction is rounded to the nearest place; past either end the
    # index wraps round, so -1 is the last, as in Grasshopper
    return L[int(round(i)) % len(L)]


COMPONENTS["list_item"] = Component(
    "list_item", "List Item", "List",
    inputs=(Port("L", "any", access="list", label="List",
                 description="The list to take an item from"),
            Port("i", "number", 0.0, label="Index",
                 description="Which item: 0 is the first, -1 the last")),
    outputs=(Port("Item", "any", label="Item",
                  description="The item taken"),),
    icon="listitem", solve=_list_item,
    description="The item at index i of list L, counting from 0; -1 is "
                "the last, and an index past the end wraps round")


def _remove_item(L, i):
    # the places to take out, rounded and wrapped round as List Item's are
    gone = {int(round(index)) % len(L) for index in i} if L else set()
    return [item for place, item in enumerate(L) if place not in gone]


COMPONENTS["remove_item"] = Component(
    "remove_item", "Remove Item", "List",
    inputs=(Port("L", "any", access="list", label="List",
                 description="The list to take items out of"),
            Port("i", "number", access="list", label="Index",
                 description="Which items to take out: 0 is the first, "
                             "-1 the last")),
    outputs=(Port("L", "any", access="list", label="List",
                  description="The list without them"),),
    icon="listremove", solve=_remove_item,
    description="List L without the items at the indices i, as Cull Index "
                "does in Grasshopper; -1 is the last")


# Merge and Weave take as many lists as are wired in: two inputs to begin
# with, and always one free one after the last that is taken
_MOST = 32


def _streams(names, kind, said):
    return tuple(Port(name, kind, optional=True, label=f"{said} {name}",
                      description=f"{said} {name}; left empty, it is "
                                  "not counted")
                 for name in names)


def _taken(graph, node, name) -> bool:
    return (node.internal(name) is not None
            or any(w.target == node.id and w.input == name
                   for w in graph.wires))


def _growing(first):
    def wants(graph, node, results):
        comp = COMPONENTS[node.key]
        streams = _data_ports(comp)
        last = max((i for i, p in enumerate(streams)
                    if _taken(graph, node, p.name)), default=-1)
        shown = {p.name for p in streams[:max(first, last + 2)]}
        return [p.name for p in comp.extra if p.name in shown]
    return wants


def _data_ports(comp):
    return [p for p in comp.inputs + comp.extra if p.name != "P"]


def _incoming(graph, node, results):
    """The streams taken, each as (its place among the inputs, its tree)."""
    out = []
    for i, port in enumerate(_data_ports(COMPONENTS[node.key])):
        if _taken(graph, node, port.name):
            tree, _wired = graph.input_values(node.id, port, results)
            out.append((i, tree))
    return out


def _merge(graph, node, scene, results) -> Result:
    streams = _incoming(graph, node, results)
    if not streams:
        return Result({"R": Tree()}, "warning", "Connect D1 and D2")
    merged = Tree()
    for _i, tree in streams:
        merged = merged.merged(tree)
    return Result({"R": merged})


_MERGE_NAMES = [f"D{i}" for i in range(1, _MOST + 1)]
COMPONENTS["merge"] = Component(
    "merge", "Merge", "List",
    inputs=_streams(_MERGE_NAMES[:2], "any", "Stream"),
    extra=_streams(_MERGE_NAMES[2:], "any", "Stream"),
    wants_extra=_growing(2),
    outputs=(Port("R", "any", access="list", label="Result",
                  description="The streams in one, a branch under the "
                              "same path taking each one's items in "
                              "turn"),),
    icon="merge", made=_merge,
    description="Several streams in one: where they share a branch, D1's "
                "items come first, then D2's and so on. A new input comes "
                "in as soon as the last one is taken")


def _weave(graph, node, scene, results) -> Result:
    streams = _incoming(graph, node, results)
    if not streams:
        return Result({"W": Tree()}, "warning", "Connect 0 and 1")
    pattern_port = COMPONENTS[node.key].inputs[0]
    pattern, _wired = graph.input_values(node.id, pattern_port, results)
    try:
        order = [int(round(float(v))) for v in pattern.items
                 if v is not None]
    except (TypeError, ValueError):
        return Result({"W": Tree()}, "error", "Weave P takes numbers")
    if not order:
        order = [i for i, _tree in streams]
    taken = dict(streams)
    paths = list(dict.fromkeys(path for _i, tree in streams
                               for path in tree.branches))
    woven = Tree()
    for path in paths:
        queues = {i: list(tree.branches.get(path, ()))
                  for i, tree in taken.items()}
        items = []
        while any(queues.get(i) for i in order):
            for i in order:
                if queues.get(i):
                    items.append(queues[i].pop(0))
        woven.branches[path] = items
    return Result({"W": woven})


_WEAVE_NAMES = [str(i) for i in range(_MOST)]
COMPONENTS["weave"] = Component(
    "weave", "Weave", "List",
    inputs=(Port("P", "number", access="list", optional=True,
                 label="Pattern",
                 description="Which stream each item comes from, in turn, "
                             "as 0, 1, 1; each one taken once if left "
                             "empty"),)
           + _streams(_WEAVE_NAMES[:2], "any", "Stream"),
    extra=_streams(_WEAVE_NAMES[2:], "any", "Stream"),
    wants_extra=_growing(2),
    outputs=(Port("W", "any", access="list", label="Weave",
                  description="The streams' items woven into one list"),),
    icon="weave", made=_weave,
    description="The items of several streams woven into one list, in the "
                "order the pattern P names them; a stream run out is "
                "passed over. A new input comes in as soon as the last "
                "one is taken")
