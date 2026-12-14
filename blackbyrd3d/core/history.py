"""Snapshot-based undo/redo.

Snapshots are shallow: SceneObject clones share the underlying immutable
TopoDS_Shape and cached mesh, so a checkpoint costs O(objects), not O(geometry).

The model and the sheets keep separate histories: undo on a sheet takes back
what was done on the paper, undo in a model view what was done to the model,
each without disturbing the other. Each stack keeps only its own part of the
scene, so stepping one back cannot revert the other.
"""

from __future__ import annotations

MAX_UNDO = 100

SCOPES = ("model", "paper")


class History:
    def __init__(self, scene, scope_of=None):
        self.scene = scene
        # Which history an edit belongs to when the caller does not say:
        # "model", "paper", or "all" where both are worked on. Without it
        # every step is taken for both, as one history.
        self.scope_of = scope_of
        # entries are (seq, label, snapshot); seq orders them across stacks
        self._stacks = {s: {"undo": [], "redo": []} for s in SCOPES}
        self._seq = 0
        # the session journal listens here: a checkpoint is what separates
        # an edit somebody made from geometry that merely changed
        self.on_checkpoint = None
        self.on_discard = None

    def _scopes(self, scope: str | None) -> tuple[str, ...]:
        if scope is None:
            scope = self.scope_of() if self.scope_of is not None else "all"
        if scope in ("all", "both"):
            return SCOPES
        return (scope,)

    def checkpoint(self, label: str = "", scope: str | None = None):
        """Record state before a mutating operation. `scope` "all" is for
        what changes model and sheets alike, such as New and Open."""
        if self.on_checkpoint is not None:
            self.on_checkpoint(label)
        self._seq += 1
        for s in self._scopes(scope):
            stack = self._stacks[s]
            stack["undo"].append((self._seq, label, self.scene.snapshot(s)))
            if len(stack["undo"]) > MAX_UNDO:
                stack["undo"].pop(0)
            stack["redo"].clear()

    def _latest(self, kind: str, scopes=SCOPES) -> list[str]:
        """The stacks whose top is the newest entry of `scopes`. A step taken
        for both, such as a change of units, goes back as one from either
        side while the other side has done nothing since."""
        tops = {s: self._stacks[s][kind][-1][0]
                for s in SCOPES if self._stacks[s][kind]}
        mine = [tops[s] for s in scopes if s in tops]
        if not mine:
            return []
        newest = max(mine)
        return [s for s, seq in tops.items() if seq == newest]

    def clear(self):
        """Forget every step: after Open or New there is nothing before
        the document to go back to."""
        for stack in self._stacks.values():
            stack["undo"].clear()
            stack["redo"].clear()

    def discard_checkpoint(self):
        """Drop the most recent checkpoint (cancelled/no-op command)."""
        scopes = self._latest("undo")
        for s in scopes:
            self._stacks[s]["undo"].pop()
        if scopes and self.on_discard is not None:
            self.on_discard()

    def revert_checkpoint(self):
        """Put the scene back as the most recent checkpoint had it and drop
        that checkpoint: an operation that changed things, then gave up."""
        scopes = self._latest("undo")
        for s in scopes:
            _seq, _label, snap = self._stacks[s]["undo"].pop()
            self.scene.restore(snap)
        if scopes and self.on_discard is not None:
            self.on_discard()

    def snapshots(self):
        """Every snapshot held, for edits that must follow through history."""
        for stack in self._stacks.values():
            for _seq, _label, snap in (*stack["undo"], *stack["redo"]):
                yield snap

    def _merged(self, kind: str) -> list:
        """Every step of both histories in order, a step taken for both once."""
        seen = {}
        for s in SCOPES:
            for entry in self._stacks[s][kind]:
                seen.setdefault(entry[0], entry)
        return [seen[k] for k in sorted(seen)]

    @property
    def _undo(self) -> list:
        return self._merged("undo")

    @property
    def _redo(self) -> list:
        return self._merged("redo")

    @property
    def can_undo(self) -> bool:
        return bool(self._latest("undo", self._scopes(None)))

    @property
    def can_redo(self) -> bool:
        return bool(self._latest("redo", self._scopes(None)))

    def _step(self, src: str, dst: str, scope: str | None) -> str | None:
        scopes = self._latest(src, self._scopes(scope))
        label = None
        self._seq += 1
        for s in scopes:
            _seq, label, snap = self._stacks[s][src].pop()
            self._stacks[s][dst].append(
                (self._seq, label, self.scene.snapshot(s)))
            self.scene.restore(snap)
        if not scopes:
            return None
        return label or "operation"

    def undo(self, scope: str | None = None) -> str | None:
        return self._step("undo", "redo", scope)

    def redo(self, scope: str | None = None) -> str | None:
        return self._step("redo", "undo", scope)


class ScopedHistory:
    """A History whose checkpoints always go to one scope: for panels that
    only ever edit the model, or only the sheets, whatever pane is active."""

    def __init__(self, history: History, scope: str):
        self._history = history
        self._scope = scope

    def checkpoint(self, label: str = "", scope: str | None = None):
        self._history.checkpoint(label, scope or self._scope)

    def __getattr__(self, name):
        return getattr(self._history, name)
