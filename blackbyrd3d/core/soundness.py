"""Whether an edit left broken geometry in the drawing.

Every command and every gumball drag is checked when it ends: what it made
or remade must be sound (see geometry.defect). If not, the caller puts the
drawing back as it was and says why.
"""

from __future__ import annotations

from OCP.TopLoc import TopLoc_Location

from . import geometry


def shapes_of(scene) -> dict:
    """What each object holds now, to tell later what an edit changed."""
    return {i: o._shape for i, o in scene.objects.items()}


def _geometry_hash(shape) -> int:
    """The same for a shape wherever it stands."""
    return hash(shape.Located(TopLoc_Location()))


def unsound_change(scene, before: dict, used=()) -> tuple[str, str] | None:
    """(name, what is wrong) for the first object made or changed since
    `before` (from shapes_of) into broken geometry, else None.

    A result is let be when what it came from was broken already, its own
    old shape, an object that went, or one of `used`, the objects the edit
    was given: that is not this edit's doing, and refusing would only
    leave it unfixable."""
    objects = scene.objects
    gone = set(before) - set(objects)
    held = by_id = None
    for oid, obj in objects.items():
        shape, old = obj._shape, before.get(oid)
        if shape is old or not isinstance(shape, geometry.TopoDS_Shape):
            continue
        if isinstance(old, geometry.TopoDS_Shape) and shape.IsPartner(old):
            continue                            # moved, not remade
        if old is None:
            came = obj.__dict__.get("_came")    # see Scene.copy
            if came is not None and came[0] is shape:
                if by_id is None:
                    by_id = {id(s): s for s in before.values()}
                source = by_id.get(came[1])
                if source is not None and shape.IsPartner(source):
                    continue
            if held is None:
                held = {_geometry_hash(s): s for s in before.values()
                        if isinstance(s, geometry.TopoDS_Shape)}
            source = held.get(_geometry_hash(shape))
            if source is not None and shape.IsPartner(source):
                continue                        # a copy of what was there
        why = geometry.defect(shape)
        if why is None:
            continue
        sources = (set(used) | gone | {oid}) & set(before)
        if any(isinstance(before[i], geometry.TopoDS_Shape)
               and geometry.defect(before[i]) for i in sources):
            continue
        return obj.name, why
    return None
