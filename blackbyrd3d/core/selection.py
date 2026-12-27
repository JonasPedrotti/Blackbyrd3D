"""Selection state, decoupled from UI."""

from __future__ import annotations

import numpy as np

from .scene import SceneObject


class SelectionManager:
    def __init__(self, scene):
        self.scene = scene
        self._ids: list[str] = []      # ordered
        self._pruned = None             # see ids
        # The same ids again, for asking. The draw loop asks once per object
        # in the drawing, so reading the list instead cost objects x
        # selection: 190 ms of every frame on a big file with all of it
        # selected. Order matters elsewhere, hence both.
        self._index: set[str] = set()
        self.generation = 0             # bumped whenever _ids is written
        self.measured: dict = {}        # what the gumballs measured of it
        self.previous_ids: list[str] = []   # last non-empty selection
        self.subobjects: list = []     # [(obj_id, "edge"|"face", index)]
        # Points of point clouds, picked with Ctrl+Shift and a band: per
        # cloud the shape they index and a sorted array of indices. A
        # scan has millions of points, too many for `subobjects`.
        self._cloud_points: dict[str, tuple] = {}
        # The object a live gumball drag is rebuilding, or None. Shared
        # here rather than kept on a pane's gumball because every pane
        # draws the sub-object highlight, and mid-drag the picked indices
        # point into topology that replace_shape has already replaced.
        self.rebuilding: str | None = None
        # True while Properties is showing something other than these
        # objects, a picked layer say: they stay selected, and every pane
        # draws them dimmed, so full gold still means "what Properties is
        # editing". Shared here for the reason `rebuilding` is.
        self.held = False
        # Where the gumball was relocated to, as (ids, point), for these
        # objects only: picking something else puts it back. Shared for
        # the reason `rebuilding` is.
        self.gumball_pivot = None
        self._listeners: list = []
        self.filter_kinds: set = set()   # e.g. {"curve"}; empty = any
        self.filter_active = False       # F6-style master toggle

    def filter_allows(self, kind: str) -> bool:
        """May viewport picking select objects of this kind?"""
        if not self.filter_active or not self.filter_kinds:
            return True
        return kind in self.filter_kinds

    def add_listener(self, fn):
        self._listeners.append(fn)

    def _notify(self):
        for fn in self._listeners:
            fn()

    def _assign(self, ids):
        """The one place the selection is written, so the two views of it
        cannot drift apart."""
        self._ids = list(ids)
        self._pruned = None
        self._index = set(self._ids)
        self.generation += 1
        if (self.gumball_pivot is not None
                and self.gumball_pivot[0] != frozenset(self._ids)):
            self.gumball_pivot = None

    @property
    def ids(self) -> list[str]:
        # prune stale ids lazily, once per change of what there is: a frame
        # asks several times over
        objects = self.scene.objects
        state = (SceneObject.structure_epoch, id(objects), len(objects))
        if self._pruned != state:
            live = [i for i in self._ids if i in objects]
            if len(live) != len(self._ids):
                self._assign(live)
            self._pruned = state
        return list(self._ids)

    def objects(self) -> list:
        return [self.scene.objects[i] for i in self.ids]

    def is_selected(self, obj_id: str) -> bool:
        return obj_id in self._index

    def set(self, ids: list[str], keep_subobjects: bool = False):
        """Pick exactly these objects. With `keep_subobjects` the parts
        held on other objects stay held, for Shift and Ctrl clicks that
        add or take away whole objects."""
        if self._ids:
            self.previous_ids = list(self._ids)
        self._assign(i for i in ids if i in self.scene.objects)
        if keep_subobjects:
            self.subobjects = [e for e in self.subobjects
                               if e[0] not in self._index]
            self._cloud_points = {k: v for k, v in self._cloud_points.items()
                                  if k not in self._index}
        else:
            self.subobjects = []
            self._cloud_points = {}
        self._notify()

    def set_held(self, held: bool):
        """Draw the selection dimmed, or at full strength again."""
        held = bool(held)
        if held != self.held:
            self.held = held
            self._notify()

    def toggle_subobject(self, obj_id: str, kind: str, index: int):
        entry = (obj_id, kind, index)
        if entry in self.subobjects:
            self.subobjects.remove(entry)
        else:
            self.subobjects.append(entry)
        self._notify()

    def set_subobjects(self, entries):
        """Hold exactly these sub-objects, in one go.

        Toggling them in one at a time tells everyone listening once per
        entry, and a band dragged round a dense curve catches hundreds of
        control points.
        """
        self.subobjects = list(dict.fromkeys(entries))
        self._notify()

    @property
    def cloud_points(self) -> dict[str, np.ndarray]:
        """Picked cloud points by object id, for clouds still holding the
        shape the indices were taken from."""
        live = {}
        for oid, (shape, idx) in list(self._cloud_points.items()):
            obj = self.scene.objects.get(oid)
            if obj is None or obj.shape is not shape:
                del self._cloud_points[oid]
            else:
                live[oid] = idx
        return live

    def add_cloud_points(self, picks: dict):
        """Add {obj_id: indices} to the picked cloud points."""
        changed = False
        for oid, idx in picks.items():
            obj = self.scene.objects.get(oid)
            idx = np.asarray(idx, np.int64)
            if obj is None or not len(idx):
                continue
            held = self.cloud_points.get(oid)
            if held is not None:
                idx = np.concatenate([held, idx])
            self._cloud_points[oid] = (obj.shape, np.unique(idx))
            changed = True
        if changed:
            self._notify()

    def clear_cloud_points(self):
        if self._cloud_points:
            self._cloud_points = {}
            self._notify()

    def subobjects_of(self, obj_id: str, kind: str) -> list[int]:
        return [i for (oid, k, i) in self.subobjects
                if oid == obj_id and k == kind]

    def toggle(self, obj_id: str):
        self._pruned = None
        if obj_id in self._index:
            self._ids.remove(obj_id)
            self._index.discard(obj_id)
        else:
            self._ids.append(obj_id)
            self._index.add(obj_id)
        self._notify()

    def select_all(self):
        self._assign(o.id for o in self.scene.selectable_objects())
        self._notify()

    def clear(self):
        if self._ids or self.subobjects or self._cloud_points:
            if self._ids:
                self.previous_ids = list(self._ids)
            self._assign(())
            self.subobjects = []
            self._cloud_points = {}
            self._notify()
