"""Ungroup opens a block only when nothing but blocks is selected.

A block picked beside other objects stays closed, so ungrouping a
selection never explodes a block by accident. Explodeblock opens the
blocks it is given and leaves plain groups alone.
"""

from __future__ import annotations

from blackbyrd3d.core import geometry as g


def _crate(scene, proc, x, name):
    proc.ctx.selection.clear()
    a = scene.add(g.make_box((x, 0, 0), 1, 1, 1), name=f"{name} A")
    b = scene.add(g.make_box((x + 2, 0, 0), 1, 1, 1), name=f"{name} B")
    proc.run("block")
    proc.click_object(a.id)
    proc.click_object(b.id)
    proc.finish_selection()
    proc.provide_text(f"{x},0,0")
    proc.provide_form({"name": name})
    return a, b


def _group(scene, proc, x):
    proc.ctx.selection.clear()
    c = scene.add(g.make_box((x, 0, 0), 1, 1, 1), name="C")
    d = scene.add(g.make_box((x + 2, 0, 0), 1, 1, 1), name="D")
    proc.run("group")
    proc.click_object(c.id)
    proc.click_object(d.id)
    proc.finish_selection()
    return c, d


def _run(proc, command, *objs):
    proc.ctx.selection.clear()
    proc.run(command)
    for o in objs:
        proc.click_object(o.id)
    proc.finish_selection()


def test_only_blocks_selected_are_exploded(env):
    scene, sel, _hist, _ctx, proc = env
    a, b = _crate(scene, proc, 0, "Crate")
    sel.clear()
    _run(proc, "ungroup", a)
    for o in (a, b):
        now = scene.get(o.id)
        assert now.group_id is None and now.block_id is None


def test_a_block_beside_a_group_stays_closed(env):
    scene, sel, _hist, _ctx, proc = env
    a, b = _crate(scene, proc, 0, "Crate")
    c, d = _group(scene, proc, 10)
    sel.clear()
    _run(proc, "ungroup", a, c)
    assert scene.get(a.id).group_id and scene.get(a.id).block_id
    assert scene.get(c.id).group_id is None


def test_a_block_beside_a_loose_object_stays_closed(env):
    scene, sel, _hist, _ctx, proc = env
    a, b = _crate(scene, proc, 0, "Crate")
    loose = scene.add(g.make_box((20, 0, 0), 1, 1, 1))
    sel.clear()
    _run(proc, "ungroup", a, loose)
    assert scene.get(a.id).group_id and scene.get(a.id).block_id


def test_explodeblock_leaves_plain_groups_alone(env):
    scene, sel, _hist, _ctx, proc = env
    a, b = _crate(scene, proc, 0, "Crate")
    c, d = _group(scene, proc, 10)
    sel.clear()
    _run(proc, "explodeblock", a, c)
    assert scene.get(a.id).group_id is None
    assert scene.get(a.id).block_id is None
    assert scene.get(c.id).group_id is not None


def test_a_group_of_blocks_is_a_group_not_a_block(env):
    """Two crates grouped: ungroup takes the group off, the crates stay."""
    scene, sel, _hist, _ctx, proc = env
    a, b = _crate(scene, proc, 0, "Crate")
    sel.clear()
    proc.run("insert")
    proc.provide_text("Crate")
    proc.provide_text("0,5,0")
    second = sel.objects()
    _run(proc, "group", a, b, *second)
    assert scene.placed_block(scene.all()) is None
    sel.clear()
    _run(proc, "ungroup", a)
    assert all(o.block_id for o in scene.all())
    assert len({o.group_id for o in scene.all()}) == 2


def test_exploding_an_assembly_keeps_its_sub_assemblies(env):
    """The top's own parts leave it; a sub-assembly stays a block."""
    from blackbyrd3d.core.scene import GROUP_SEP
    scene, sel, _hist, _ctx, proc = env
    scene.block_defs.update({"top": {"name": "Valve", "shapes": []},
                             "sub": {"name": "Flange", "shapes": []}})
    body = scene.add(g.make_box((0, 0, 0), 1, 1, 1), name="Body")
    body.group_id, body.block_id = "v", "top"
    part = scene.add(g.make_box((3, 0, 0), 1, 1, 1), name="Flange part")
    part.group_id, part.block_id = "v" + GROUP_SEP + "f", "sub"
    _run(proc, "ungroup", body)
    assert scene.get(body.id).block_id is None
    assert scene.get(part.id).group_id == "f"
    assert scene.get(part.id).block_id == "sub"
    assert scene.placed_block([scene.get(part.id)]) == "sub"
