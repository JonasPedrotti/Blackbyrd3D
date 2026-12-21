"""Which views a clipping plane cuts.

A clipping plane cuts every view to begin with: each model pane and each
detail on every sheet. It can be switched off in any of them, the way
Rhino lets a clipping plane choose its views, so one model can give a
sheet a plan cut at sill height, a section cut down the middle and an
elevation not cut at all.

A plane's `clip_plane` setting keeps the views it is off in, `off_in`,
beside `enabled`, which still pauses it everywhere at once and leaves
those views as they were. A view is named by a key: a model pane's
(`Viewport.view_key`, "perspective", "top", "front" and "right" for the
four standard panes) or a detail's id.

A plane drawn now cuts only the view it was drawn in: its setting keeps
the views it is on in, `on_in`, instead, and the others are ticked on by
hand. A plane from a file before that carries `off_in` and goes on
cutting every view it is not switched off in, a view made after it too.

Hiding a plane, or its layer, only puts it out of sight, as in Rhino: it
goes on cutting, which is how a section is kept without the plane in the
way. Nothing on screen then shows why the model is missing a part, so
everything that lists the planes cutting a view names the hidden ones,
and hiding one that cuts says it still does.

A plane given a `thickness` keeps a slab of that thickness, centred on
it, and cuts away both sides: it makes two cuts, so a view takes two such
planes, or one of them and two plain ones, before the four run out.

A section is a plane whose setting says `section`: it has a view of its
own, looking square at it, which it always cuts. That view goes by the
plane's id (`section_key`), never written in the setting, so a copy of a
section has a view of its own too. A detail that shows a section keeps the
plane's id itself (`DetailView.section`), and is cut by it the same way.
"""

from __future__ import annotations

import math

import numpy as np


def cuts(clip_plane: dict | None, view: str | None = None) -> bool:
    """Whether a plane with this setting cuts `view`; with no view named,
    whether it cuts at all."""
    if not clip_plane or not clip_plane.get("enabled"):
        return False
    return view is None or chosen(clip_plane, view)


def chosen(clip_plane: dict, view: str) -> bool:
    """Whether `view` is one the plane is set to cut, paused or not."""
    if "on_in" in clip_plane:
        return view in clip_plane["on_in"]
    return view not in clip_plane.get("off_in", ())


def section_key(plane_id: str) -> str:
    """What the view of a section goes by, among the views a plane cuts."""
    return f"section:{plane_id}"


def is_section(obj) -> bool:
    return bool(obj is not None and obj.clip_plane
                and obj.clip_plane.get("section"))


def sections_of(scene) -> list:
    """Every section in the drawing, by name."""
    return sorted((o for o in scene.all() if is_section(o)),
                  key=lambda o: o.name.lower())


def section_choices(scene, taken=()) -> dict:
    """{label: section} for a list to pick a view from: the section's name,
    marked where the list or another section has it already."""
    out = {}
    used = {t.lower() for t in taken}
    for obj in sections_of(scene):
        label, n = obj.name, 1
        while label.lower() in used:
            n += 1
            label = f"{obj.name} (section{'' if n == 2 else f' {n - 1}'})"
        used.add(label.lower())
        out[label] = obj
    return out


def section_shown(scene, view: str | None) -> str | None:
    """The id of the section `view` is of: a section's own view, or a
    detail that shows one."""
    if view is None:
        return None
    if view.startswith("section:"):
        return view[len("section:"):]
    placing = scene.placing_detail
    if placing is not None and placing.id == view:
        return placing.section or None
    return next((d.section or None for lay in scene.layouts
                 for d in lay.details if d.id == view), None)


def owns(obj, view: str | None) -> bool:
    """Whether `view` is one of the section `obj` itself."""
    if not is_section(obj) or view is None:
        return False
    if obj._scene is None:
        return view == section_key(obj.id)
    return section_shown(obj._scene, view) == obj.id


def cuts_in(obj, view: str | None) -> bool:
    """`cuts` for a plane object, which knows its own section view."""
    if owns(obj, view):
        return bool(obj.clip_plane.get("enabled"))
    return cuts(obj.clip_plane, view)


def chosen_in(obj, view: str) -> bool:
    return owns(obj, view) or chosen(obj.clip_plane, view)


# What is drawn in a section stays in it; a solid or a surface made there
# is a part of the model like any other.
_DRAWN_KINDS = ("curve", "hatch", "point")


def is_drawing(shape) -> bool:
    from .dimension import DimensionShape
    from .geometry import shape_kind
    from .level import LevelShape
    from .text_object import TextShape
    return isinstance(shape, (TextShape, DimensionShape, LevelShape)) \
        or shape_kind(shape) in _DRAWN_KINDS


def drawn_elsewhere(scene, obj, view: str | None) -> bool:
    """Whether `obj` is drawn in a section `view` does not show. One whose
    section is gone is an object like any other."""
    if obj.in_section is None or view is None:
        return False
    section = scene.objects.get(obj.in_section)
    return is_section(section) and not chosen_in(section, view)


def foreign_to(scene, view: str | None) -> frozenset:
    """The ids of what is drawn in sections `view` does not show."""
    if view is None:
        return frozenset()
    held = {o.in_section for o in scene.objects.values()} - {None}
    away = {i for i in held if is_section(scene.objects.get(i))
            and not chosen_in(scene.objects[i], view)}
    return frozenset(o.id for o in scene.objects.values()
                     if o.in_section in away) if away else frozenset()


def facing(normal) -> tuple[float, float]:
    """(azimuth, elevation) of an eye that a normal points at; straight up
    or down it is turned the way Top and Bottom are."""
    x, y, z = (float(c) for c in normal)
    flat = math.hypot(x, y)
    if flat < 1e-9:
        return math.radians(-90.0), math.copysign(math.pi / 2, z)
    return math.atan2(y, x), math.atan2(z, flat)


def seen_in_plan(fwd, normal) -> bool:
    """Whether a view along `fwd` shows a section as the line it was drawn
    as: from above for one that stands, from any side for a level one."""
    if abs(float(fwd @ normal)) > 1e-4:
        return False
    up = np.array([0.0, 0.0, 1.0]) - normal * normal[2]
    size = float(np.linalg.norm(up))
    return size <= 1e-3 or abs(float(fwd @ up)) / size > 0.9999


def section_bounds(scene, section) -> tuple | None:
    """The box round what a section can show: the model and its own
    drawing, without the clipping planes, and in a plan the lines of the
    other sections."""
    away = foreign_to(scene, section_key(section.id))
    boxes = [o.bbox() for o in scene.visible_objects()
             if not o.clip_plane and o.id not in away]
    if not boxes:
        return None
    boxes = np.asarray(boxes, float)
    lo, hi = boxes[:, 0].min(axis=0), boxes[:, 1].max(axis=0)
    if is_level(section):
        for o in sections_of(scene):
            if not hidden(scene, o) and not is_level(o):
                a, b = np.asarray(o.bbox(), float)
                lo[:2], hi[:2] = (np.minimum(lo, a)[:2],
                                  np.maximum(hi, b)[:2])
    return lo, hi


def is_level(section) -> bool:
    """Whether a section cuts flat, which makes a floor plan."""
    at = plane_of(section)
    return at is not None and abs(at[1][2]) > 0.9999


def plane_of(obj):
    """(middle, normal) of a clipping plane, or None where its geometry
    cannot be read."""
    from . import geometry as g
    try:
        face = next(iter(g.faces_of(obj.shape)))
        try:
            n = np.asarray(g.face_normal(face), float)
        except g.GeometryError:
            # A plane an earlier build turned to NURBS by scaling it, saved
            # that way: still flat, so it still cuts, read off the surface
            # itself rather than dropped.
            n = np.asarray(g.face_point_normal(face)[1], float)
        return tuple(np.asarray(g.centroid(obj.shape), float)), tuple(n)
    except Exception:                                      # noqa: BLE001
        return None


def lies_in(obj, middle, normal) -> bool:
    """Whether all of an object lies in a plane."""
    mesh = obj.mesh
    pts = np.concatenate([np.asarray(a, float).reshape(-1, 3) for a in (
        mesh.vertices, mesh.edge_segments, mesh.points)])
    if not len(pts):
        return False
    size = float(np.linalg.norm(np.ptp(pts, axis=0)))
    off = np.abs((pts - np.asarray(middle, float)) @ np.asarray(normal, float))
    return float(off.max()) <= 1e-5 + 1e-6 * size


def claim(scene, ids, section_id: str) -> list:
    """Make what was just drawn in a section's plane the section's own.
    Returns the ids it took."""
    section = scene.objects.get(section_id)
    at = plane_of(section) if is_section(section) else None
    if at is None:
        return []
    took = []
    for i in ids:
        obj = scene.objects.get(i)
        if (obj is not None and obj.in_section is None
                and not obj.clip_plane and is_drawing(obj.shape)
                and lies_in(obj, *at)):
            took.append(i)
    if took:
        scene.update_many(took, in_section=section_id)
        _turn_figures(scene, took, at[1])
    return took


def _turn_figures(scene, ids, normal) -> None:
    """Have the dimensions among a section's drawings read from the side it
    is seen from."""
    for i in ids:
        obj = scene.objects[i]
        if hasattr(obj.shape, "read_from"):
            shape = obj.shape.read_from(normal)
            if shape is not obj.shape:
                scene.replace_shape(i, shape)


def plane_to_plane(was, now) -> np.ndarray:
    """The 4x4 that carries what is drawn in one plane into another, up
    staying up. Between two that face the same way it goes straight across,
    so a section slid along itself leaves its drawing over the model."""
    (m0, n0), (m1, n1) = [[np.asarray(v, float) for v in at]
                          for at in (was, now)]
    out = np.eye(4)
    if np.allclose(n0, n1, atol=1e-9):
        out[:3, 3] = n1 * float(n1 @ (m1 - m0))
        return out

    def frame(n):
        x = np.array([-n[1], n[0], 0.0])
        x = x / np.linalg.norm(x) if np.linalg.norm(x) > 1e-9 \
            else np.array([1.0, 0.0, 0.0])
        return np.stack([x, np.cross(n, x), n], axis=1)
    out[:3, :3] = frame(n1) @ frame(n0).T
    out[:3, 3] = m1 - out[:3, :3] @ m0
    return out


def carry_drawings(scene, old, new) -> None:
    """Bring what is drawn in a section along to where it has gone. What
    lies there already was moved with it, or needs no moving."""
    was, now = plane_of(old), plane_of(new)
    if was is None or now is None:
        return
    ids = [o.id for o in scene.objects.values()
           if o.in_section == new.id and not lies_in(o, *now)]
    if ids:
        scene.move(ids, plane_to_plane(was, now))
    _turn_figures(scene, [o.id for o in scene.objects.values()
                          if o.in_section == new.id], now[1])


def next_section_name(scene, elevation: bool = False) -> str:
    """A-A, B-B and on past Z-Z to AA-AA; "Elevation 1" and on for one
    that stands clear of the model."""
    taken = {o.name.lower() for o in sections_of(scene)}
    n = 0
    while True:
        n += 1
        if elevation:
            name = f"Elevation {n}"
        else:
            letters, k = "", n
            while k:
                k, r = divmod(k - 1, 26)
                letters = chr(65 + r) + letters
            name = f"{letters}-{letters}"
        if name.lower() not in taken:
            return name


def thickness(clip_plane: dict | None) -> float:
    """How thick a slab the plane keeps, half on either side of it; 0 for
    a plane that cuts away one side."""
    try:
        return max(float((clip_plane or {}).get("thickness") or 0.0), 0.0)
    except (TypeError, ValueError):
        return 0.0


def sides(clip_plane: dict | None, origin, normal) -> list:
    """(origin, normal) for each cut the plane makes: its own, or with a
    thickness the two faces of its slab, each facing away from it."""
    half = thickness(clip_plane) / 2.0
    if not half:
        return [(tuple(origin), tuple(normal))]
    length = sum(c * c for c in normal) ** 0.5 or 1.0
    n = [c / length for c in normal]
    return [(tuple(o + c * s * half for o, c in zip(origin, n)),
             tuple(c * s for c in n)) for s in (1.0, -1.0)]


def drawn_in(view: str) -> dict:
    """The setting of a plane just drawn in `view`: it cuts that one."""
    return {"enabled": True, "on_in": [view]}


def switched(clip_plane: dict, view: str, on: bool) -> dict:
    """The setting with the plane switched on or off in `view`, as a new
    dict: the scene's undo holds the old one.

    A plane on in every view again carries no list, so a file with no
    plane switched off anywhere is written the way it was before.
    """
    out = dict(clip_plane)
    if "on_in" in out:
        keys = [key for key in out["on_in"] if key != view]
        out["on_in"] = keys + [view] if on else keys
        return out
    off = [key for key in out.get("off_in", ()) if key != view]
    if not on:
        off.append(view)
    if off:
        out["off_in"] = off
    else:
        out.pop("off_in", None)
    return out


def switch(scene, plane_id: str, view: str, on: bool, before=None) -> bool:
    """Switch one plane on or off in one view. Returns whether anything
    changed; `before` is called first when something will, which is where
    a caller takes its undo checkpoint."""
    obj = scene.get(plane_id)
    if obj is None or not obj.clip_plane or owns(obj, view):
        return False
    new = switched(obj.clip_plane, view, on)
    if new == obj.clip_plane:
        return False
    if before is not None:
        before()
    scene.update(plane_id, clip_plane=new)
    return True


def carry_views(scene, pairs) -> None:
    """Switch planes off in new views wherever they are off in the views
    those were copied from: `pairs` is (old key, new key). A duplicated
    sheet's details are cut as the originals were, not by every plane."""
    for obj in scene.all():
        cp = obj.clip_plane
        if cp and "on_in" in cp:
            on = list(cp["on_in"])
            added = [new for old, new in pairs if old in on and new not in on]
            if added:
                scene.update(obj.id, clip_plane={**cp, "on_in": on + added})
            continue
        off = list((cp or {}).get("off_in", ()))
        added = [new for old, new in pairs if old in off and new not in off]
        if added:
            scene.update(obj.id, clip_plane={**cp, "off_in": off + added})


def planes_of(scene) -> list:
    """Every clipping plane in the drawing, hidden ones too: a hidden plane
    cuts as well as one in sight."""
    return [obj for obj in scene.all() if obj.clip_plane]


def hidden(scene, obj) -> bool:
    """Whether a plane is out of sight: hidden itself, or on a layer that
    is off or under one that is."""
    return not (obj.visible and scene.layers.is_visible(obj.layer_id))


def label(scene, obj) -> str:
    """A plane as a list of planes names it, paused or hidden said."""
    notes = [word for word, applies in (
        ("paused", not obj.clip_plane.get("enabled")),
        ("hidden", hidden(scene, obj))) if applies]
    return f"{obj.name} ({', '.join(notes)})" if notes else obj.name


def in_sight(scene) -> set:
    """The planes in sight, by id: taken before a change that hides
    things, for `hidden_since` after it."""
    return {obj.id for obj in planes_of(scene) if not hidden(scene, obj)}


def hidden_since(scene, was_in_sight: set) -> list:
    """The planes of `was_in_sight` out of sight now."""
    return [obj for obj in planes_of(scene)
            if obj.id in was_in_sight and hidden(scene, obj)]


def still_cuts(planes) -> str:
    """What to say of planes just put out of sight that still cut, or ""
    when none do."""
    names = [obj.name for obj in planes if cuts(obj.clip_plane)]
    if not names:
        return ""
    if len(names) == 1:
        return (f"{names[0]} still cuts while hidden; "
                "'disableclippingplane' pauses it.")
    shown = names if len(names) <= 4 else [*names[:3],
                                           f"{len(names) - 3} more"]
    listed = ", ".join(shown[:-1]) + " and " + shown[-1]
    return (f"{listed} still cut while hidden; "
            "'disableclippingplane' pauses them.")
