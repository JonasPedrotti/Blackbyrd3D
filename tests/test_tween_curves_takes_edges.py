"""TweenCurves takes edges as well as curves: held with Ctrl+Shift before
the command, or clicked at its prompts."""
import math

from blackbyrd3d.core import geometry as g


def _edge(shape, *ends):
    for i, e in enumerate(g.edges_of(shape)):
        have = g.curve_endpoints(e)
        if all(min(math.dist(p, q) for q in have) < 1e-3 for p in ends):
            return i
    raise AssertionError("no such edge")


BOTTOM = ((0, 0, 0), (10, 0, 0))
TOP = ((0, 0, 10), (10, 0, 10))


def _made(scene, before):
    return [o for o in scene.all() if o.id not in before]


def _mid_at(curve, z):
    ends = g.curve_endpoints(curve)
    assert all(abs(p[2] - z) < 1e-3 for p in ends)


def test_held_edges_are_tweened(env):
    scene, sel, _hist, _ctx, proc = env
    box = scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    sel.set_subobjects([(box.id, "edge", _edge(box.shape, *BOTTOM)),
                        (box.id, "edge", _edge(box.shape, *TOP))])
    before = {o.id for o in scene.all()}
    proc.run("tweencurves")
    proc.provide_text("1")
    assert not proc.busy
    made = _made(scene, before)
    assert len(made) == 1 and made[0].kind == "curve"
    _mid_at(made[0].shape, 5)


def test_clicked_edge_and_curve_are_tweened(env):
    scene, _sel, _hist, _ctx, proc = env
    box = scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    line = scene.add(g.make_line((0, 0, 20), (10, 0, 20)))
    before = {o.id for o in scene.all()}
    proc.run("tweencurves")
    proc.click_edge(box.id, _edge(box.shape, *TOP))
    proc.click_object(line.id)
    proc.provide_text("1")
    assert not proc.busy
    made = _made(scene, before)
    assert len(made) == 1
    _mid_at(made[0].shape, 15)


def test_a_typed_count_shows_a_faint_preview(env):
    scene, sel, _hist, _ctx, proc = env
    a = scene.add(g.make_line((0, 0, 0), (10, 0, 0)))
    b = scene.add(g.make_line((0, 0, 10), (10, 0, 10)))
    sel.set([a.id, b.id])
    proc.run("tweencurves")
    assert proc.request.ghost_faint
    ghost = proc.preview_shape("3")
    assert len(g.edges_of(ghost)) == 3
    assert proc.preview_shape("x") is None


def test_both_picks_stay_selected_while_counting(env):
    scene, sel, _hist, _ctx, proc = env
    box = scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    line = scene.add(g.make_line((0, 0, 20), (10, 0, 20)))
    top = _edge(box.shape, *TOP)
    proc.run("tweencurves")
    proc.click_edge(box.id, top)
    assert (box.id, "edge", top) in sel.subobjects
    proc.click_object(line.id)
    assert sel.ids == [line.id]
    assert (box.id, "edge", top) in sel.subobjects


def test_tweens_land_on_the_current_layer(env):
    scene, sel, _hist, _ctx, proc = env
    other = scene.layers.create("Parents")
    a = scene.add(g.make_line((0, 0, 0), (10, 0, 0)), layer_id=other.id)
    b = scene.add(g.make_line((0, 0, 10), (10, 0, 10)), layer_id=other.id)
    sel.set([a.id, b.id])
    proc.run("tweencurves")
    proc.provide_text("2")
    made = [o for o in scene.all() if o.id not in (a.id, b.id)]
    assert len(made) == 2
    assert all(o.layer_id == scene.layers.current_id for o in made)
    assert scene.layers.current_id != other.id


def test_the_count_is_remembered(env):
    from blackbyrd3d.commands import curves
    scene, sel, _hist, _ctx, proc = env
    a = scene.add(g.make_line((0, 0, 0), (10, 0, 0)))
    b = scene.add(g.make_line((0, 0, 10), (10, 0, 10)))
    try:
        sel.set([a.id, b.id])
        proc.run("tweencurves")
        proc.provide_text("4")
        sel.set([a.id, b.id])
        proc.run("tweencurves")
        assert proc.request.default == 4
        before = len(scene.all())
        proc.provide_text("")
        assert len(scene.all()) == before + 4
    finally:
        curves._TWEEN_STICKY.update(n=1, Group="No")


def test_group_option_is_off_by_default_and_remembered(env):
    from blackbyrd3d.commands import curves
    scene, sel, _hist, _ctx, proc = env
    a = scene.add(g.make_line((0, 0, 0), (10, 0, 0)))
    b = scene.add(g.make_line((0, 0, 10), (10, 0, 10)))

    def tween(*answers):
        before = {o.id for o in scene.all()}
        sel.set([a.id, b.id])
        proc.run("tweencurves")
        for text in answers:
            proc.provide_text(text)
        assert not proc.busy
        return [o for o in scene.all() if o.id not in before]

    try:
        made = tween("2")
        assert all(o.group_id is None for o in made)
        made = tween("Group", "2")
        assert made[0].group_id and made[0].group_id == made[1].group_id
        made = tween("2")
        assert made[0].group_id and made[0].group_id == made[1].group_id
    finally:
        curves._TWEEN_STICKY.update(n=1, Group="No")
