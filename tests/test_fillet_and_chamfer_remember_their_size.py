"""Fillet and Chamfer open on the size used last, whether that was on curves
or on solids, until the program is started again."""
import pytest

from blackbyrd3d.core import geometry as g

BOTH = pytest.mark.parametrize("command", ["fillet", "chamfer"])


def _box(scene):
    return scene.add(g.make_box((0, 0, 0), 10, 10, 10))


def _rect(scene):
    return scene.add(g.make_rectangle((0.0, 0.0, 0.0), (10.0, 10.0, 0.0)))


def _work_on_an_edge(proc, box, command, size):
    proc.run(command)
    proc.click_edge(box.id, 0)
    proc.provide_text("")
    proc.provide_text(size)
    assert not proc.busy


def _work_on_a_corner(proc, rect, command, size=""):
    proc.run(command)
    if command == "fillet" and size:
        proc.provide_text(size)
    proc.click_object(rect.id, at=(8.0, 0.0, 0.0))
    proc.click_object(rect.id, at=(10.0, 2.0, 0.0))
    if command == "chamfer":
        proc.provide_text(size)
    assert not proc.busy


@BOTH
def test_from_one_solid_to_the_next(env, command):
    scene, _sel, _hist, _ctx, proc = env
    first, second = _box(scene), _box(scene)
    _work_on_an_edge(proc, first, command, "2")
    _work_on_an_edge(proc, second, command, "")
    assert g.volume(scene.get(second.id).shape) == pytest.approx(
        g.volume(scene.get(first.id).shape))
    assert g.volume(scene.get(second.id).shape) < 999


@BOTH
def test_from_a_solid_to_curves(env, command):
    scene, _sel, _hist, _ctx, proc = env
    box, rect = _box(scene), _rect(scene)
    _work_on_an_edge(proc, box, command, "2")
    _work_on_a_corner(proc, rect, command)
    assert len(g.edges_of(scene.get(rect.id).shape)) == 5


@BOTH
def test_from_curves_to_a_solid(env, command):
    scene, _sel, _hist, _ctx, proc = env
    box, rect = _box(scene), _rect(scene)
    _work_on_a_corner(proc, rect, command, "2")
    _work_on_an_edge(proc, box, command, "")
    assert g.volume(scene.get(box.id).shape) < 999


@pytest.mark.parametrize("command", ["filletedge", "chamferedge"])
def test_a_whole_solid_shows_the_size_and_enter_takes_it(env, command):
    scene, sel, _hist, _ctx, proc = env
    first, second = _box(scene), _box(scene)
    _work_on_an_edge(proc, first, command, "2")
    sel.set([second.id])
    proc.run(command)
    assert proc.prompt_text().endswith("<2>")
    proc.provide_text("")
    assert not proc.busy
    assert len(g.faces_of(scene.get(second.id).shape)) == 26


@BOTH
def test_zero_is_not_remembered_on_a_solid(env, command):
    scene, _sel, _hist, _ctx, proc = env
    box = _box(scene)
    _work_on_an_edge(proc, box, command, "2")
    _work_on_an_edge(proc, box, command, "0")
    proc.run(command)
    proc.click_edge(box.id, 0)
    proc.provide_text("")
    assert "<2>" in proc.prompt_text()


def test_two_chamfer_distances_are_remembered_for_curves(env):
    scene, _sel, _hist, _ctx, proc = env
    _work_on_a_corner(proc, _rect(scene), "chamfer", "1,2")
    rect = _rect(scene)
    proc.run("chamfer")
    proc.click_object(rect.id, at=(8.0, 0.0, 0.0))
    proc.click_object(rect.id, at=(10.0, 2.0, 0.0))
    assert proc.request.default == "1,2"
    proc.cancel()
    _work_on_an_edge(proc, _box(scene), "chamfer", "")


def test_a_radius_typed_before_the_edge_click_is_offered(env):
    scene, _sel, _hist, _ctx, proc = env
    proc.run("fillet")
    proc.provide_text("3")
    proc.click_edge(_box(scene).id, 0)
    proc.provide_text("")
    assert proc.request.default == "3"
