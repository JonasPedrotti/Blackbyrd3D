"""Alike objects share a draw call, and nothing about them shows it.

Four thousand chamfered cubes took 210 ms a frame on an Intel laptop GPU, and
140 of that was Python asking for each object to be drawn. So neighbouring
objects that look the same go up as one mesh and are drawn in one call.

The danger in that is a batch that goes on drawing what used to be true, so
most of this is about what must not be merged, and about a batch noticing
when something has changed. Like test_viewport_perf these count GL calls. A
batched frame and an object-at-a-time frame were compared pixel by pixel on a
real GPU when this was written, which no test here can do.
"""

import gc
import weakref

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.mesh import MeshShape
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.core.tessellate import merged, tessellate
from blackbyrd3d.ui import gpu_share
from blackbyrd3d.ui import viewport as vp_mod

class _GLRecorder:
    """Stands in for the OpenGL module and counts draws, like the one in
    test_viewport_perf."""

    def __init__(self):
        self.calls = {}
        self._consts = {}

    def __getattr__(self, name):
        if name.startswith("GL_"):
            return self._consts.setdefault(name, 0x2000 + len(self._consts))

        def fn(*a, **k):
            self.calls[name] = self.calls.get(name, 0) + 1
            return 0
        return fn

    @property
    def draws(self) -> int:
        return (self.calls.get("glDrawArrays", 0)
                + self.calls.get("glDrawElements", 0))


@pytest.fixture
def gl(monkeypatch):
    rec = _GLRecorder()
    monkeypatch.setattr(vp_mod, "GL", rec)
    # No real context here, so no context group either. Left to ask, a
    # test that ran a real window before this one can leave its context
    # current, and its group in some share keys and not others once it
    # is deleted: the second pane then uploaded batches the first had.
    monkeypatch.setattr(vp_mod, "_current_share_group", lambda: None)
    gpu_share.reset()
    yield rec
    gpu_share.reset()


CUT_EVERY = vp_mod.BATCH_CUT_EVERY


@pytest.fixture(autouse=True)
def _no_cuts_by_serial(monkeypatch):
    """A run is cut by mesh serials, and those count what earlier tests
    made: without this, now and then one batch here would be two."""
    monkeypatch.setattr(vp_mod, "BATCH_CUT_EVERY", 10 ** 9)


def _view(count=0, far=False):
    scene = Scene()
    x0 = 3_000_000.0 if far else 0.0
    for i in range(count):
        scene.add(g.make_box((x0 + i * 3.0, 0.0, 0.0), 1.0, 1.0, 1.0))
    view = vp_mod.Viewport(scene, SelectionManager(scene))
    view.resize(800, 600)
    view._mesh_prog, view._line_prog = 11, 12
    view._thick_prog, view._point_prog = 13, 14
    view._max_line_width = 1.0
    _sync(view)
    view.zoom_extents()
    return view


def _sync(view):
    for obj in view.scene.all():
        assert obj.mesh is not None     # meshed here, not on the workers
    view._sync_gpu()


def _items(view, mode="shaded", locked=(), light=False):
    return view._batched(view.scene.visible_objects(), set(locked), mode,
                         light)


def _batches(items):
    return [i for i in items if isinstance(i, vp_mod._Batch)]


def _uids(items):
    """The meshes in `items`, in the order they will be drawn."""
    out = []
    for item in items:
        out.extend(item.gpu._share_key[1] if isinstance(item, vp_mod._Batch)
                   else [item.mesh.uid])
    return out


def _matrices(view):
    w, h = view.width(), view.height()
    v = view.camera.view_matrix()
    return view.camera.proj_matrix(w, h) @ v, v


def _frame_draws(gl, view, **kw):
    gl.calls.clear()
    view._draw_objects(*_matrices(view), **kw)
    return gl.draws


# -- what it saves --

def test_a_thousand_alike_objects_are_a_few_draw_calls(gl):
    view = _view(400)
    assert _frame_draws(gl, view) < 400 * 2 / 8


def test_the_work_of_a_frame_stops_growing_with_the_objects(gl):
    small = _frame_draws(gl, _view(100))
    assert _frame_draws(gl, _view(400)) < small * 8


def test_a_batch_is_drawn_with_all_of_its_triangles(gl):
    view = _view(50)
    each = len(view.scene.all()[0].mesh.triangles)
    items = _items(view)
    held = sum(b.gpu.tri_count for b in _batches(items))
    loose = sum(view._gpu[o.id].tri_count for o in items
                if not isinstance(o, vp_mod._Batch))
    assert held + loose == 50 * each * 3


def test_one_upload_of_a_batch_serves_every_pane(gl):
    first = _view(0)
    second = vp_mod.Viewport(first.scene, first.selection)
    second._mesh_prog = 11
    for i in range(70):
        first.scene.add(g.make_box((i * 2.0, 0.0, 0.0), 1.0, 1.0, 1.0))
    _sync(first)
    _sync(second)
    _items(first)
    uploads = gpu_share.count()
    _items(second)
    assert gpu_share.count() == uploads


# -- what must stay as it was --

def test_the_draw_order_survives(gl):
    view = _view(120)
    in_order = [o.mesh.uid for o in view.scene.all()]
    view.scene.all()[60].color = (1.0, 0.0, 0.0)
    assert _uids(_items(view)) == in_order


def test_only_neighbours_are_merged(gl):
    """Moving red objects together would change which of two coincident
    faces wins, so red, green, red stays three."""
    view = _view(6)
    red, green = (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)
    for i, o in enumerate(view.scene.all()):
        o.color = red if i < 2 or i > 3 else green
    looks = [b.look[0] for b in _batches(_items(view))]
    for one, two in zip(looks, looks[1:]):
        assert one is not two


def test_a_new_colour_shows_on_the_next_frame_unannounced(gl):
    view = _view(10)
    first = _batches(_items(view))[0].look
    for o in view.scene.all():
        o.color = (1.0, 0.0, 0.0)
    assert _batches(_items(view))[0].look != first


def test_a_layers_new_colour_shows_too(gl):
    view = _view(10)
    first = _batches(_items(view))[0].look
    view.scene.layers.set_color(view.scene.all()[0].layer_id,
                                (0.0, 0.0, 1.0))
    assert _batches(_items(view))[0].look != first


def test_a_locked_layer_is_greyed_as_a_batch(gl):
    view = _view(10)
    layer_id = view.scene.all()[0].layer_id
    assert (_batches(_items(view, locked=[layer_id]))[0].look
            != _batches(_items(view))[0].look)


@pytest.mark.parametrize("mark", ["selected", "material", "plane", "note"])
def test_something_special_about_an_object_keeps_it_out(gl, mark):
    view = _view(9)
    odd = view.scene.all()[4]
    if mark == "selected":
        view.selection.set([odd.id])
    elif mark == "material":
        odd.material = {"metallic": 1.0}
    elif mark == "plane":
        odd.clip_plane = {"enabled": False}
    else:
        odd.annotation = {"text": "hello"}
    assert any(i is odd for i in _items(view))


def test_text_is_batched_filled_flat_in_its_ink(gl):
    """Text is filled flat in its ink colour (#142). Batched as a lit
    surface, on a shaded detail's paper it came out white on white, so a
    run of text is filled flat in the colour of its lines."""
    from blackbyrd3d.core.text import TextShape
    view = _view(0)
    for i in range(6):
        view.scene.add(TextShape("TEXT", 5.0))
    _sync(view)
    (batch,) = _batches(_items(view, light=True))
    fill, edge, _width, _iso, flat = batch.look[:5]
    assert flat == "text"
    assert tuple(fill) == tuple(edge[:3])
    assert max(fill) <= 0.33


def test_picked_text_on_its_own_keeps_out_to_be_framed(gl):
    from blackbyrd3d.core.text import TextShape
    view = _view(0)
    texts = [view.scene.add(TextShape("TEXT", 5.0)) for _ in range(6)]
    _sync(view)
    view.selection.set([t.id for t in texts])
    items = _items(view)
    assert not _batches(items)
    assert all(t in items for t in texts)


def test_picked_text_in_a_group_is_batched_gold_without_a_frame(gl):
    """A group is picked whole, a plan's lettering at once: no frame round
    each text, so its text joins the picked run in plain gold."""
    from blackbyrd3d.core.text import TextShape
    from blackbyrd3d.ui import theme
    view = _view(0)
    texts = [view.scene.add(TextShape("TEXT", 5.0)) for _ in range(6)]
    for t in texts:
        t.group_id = "plan"
    _sync(view)
    view.selection.set([t.id for t in texts])
    (batch,) = _batches(_items(view))
    fill, edge, _width, _iso, flat = batch.look[:5]
    assert flat == "text"
    assert tuple(fill) == tuple(theme.SELECTION_COLOR)
    assert tuple(edge[:3]) == tuple(theme.SELECTION_COLOR)
    assert not vp_mod._shows_text_frame(texts[0])


def test_text_on_a_background_keeps_out(gl):
    from blackbyrd3d.core.text import TextShape
    view = _view(0)
    texts = [view.scene.add(TextShape("TEXT", 5.0).with_background(True))
             for _ in range(6)]
    _sync(view)
    items = _items(view)
    assert not _batches(items)
    assert all(t in items for t in texts)


def test_dimensions_keep_out_so_they_lie_over_the_lines(gl):
    """A batch fills a dimension's arrowheads as a lit surface and draws
    it with no nudge, so the centre lines it lies on came out in front."""
    from blackbyrd3d.core.dimension import DimensionShape
    from blackbyrd3d.core.level import LevelShape
    view = _view(0)
    marks = [view.scene.add(DimensionShape((0, i, 0), (10, i, 0),
                                           (5, i + 3, 0),
                                           direction=(1, 0, 0)))
             for i in range(4)]
    marks += [view.scene.add(LevelShape((i * 20.0, 0, 0), (1, 0, 0),
                                        (0, 1, 0), kind="side"))
              for i in range(3)]
    _sync(view)
    items = _items(view)
    assert not _batches(items)
    assert all(m in items for m in marks)


def test_a_picked_face_keeps_its_object_out(gl):
    view = _view(9)
    odd = view.scene.all()[4]
    view.selection.subobjects = [(odd.id, "face", 0)]
    assert any(i is odd for i in _items(view))


def test_a_flashing_object_keeps_out_so_the_flash_shows(gl):
    """Join and Explode light what they made white for a moment. A batch
    has one colour for everything in it, so it has no way to show that."""
    view = _view(9)
    lit = view.scene.all()[4]
    view.flash([lit.id])
    assert lit in _items(view)


def test_a_flash_that_is_over_lets_its_object_back_in(gl):
    view = _view(9)
    lit = view.scene.all()[4]
    view.flash([lit.id])
    view._flashes[lit.id] -= 10.0
    view._flash_tick()
    assert lit not in _items(view)


def test_letting_go_of_an_object_gives_the_same_batches_back(gl):
    view = _view(40)
    before = {id(b) for b in _batches(_items(view))}
    view.selection.set([view.scene.all()[20].id])
    _items(view)
    view.selection.set([])
    assert {id(b) for b in _batches(_items(view))} == before


def test_picking_everything_again_puts_nothing_together_again(gl,
                                                              monkeypatch):
    """A click on a group picks a whole plan; the second time it is picked
    its runs come out in gold as they were, not put together anew."""
    view = _view(600)
    _items(view)
    everything = [o.id for o in view.scene.all()]
    view.selection.set(everything)
    first = _items(view)
    view.selection.set([])
    _items(view)
    calls = []
    real = view._assemble
    monkeypatch.setattr(view, "_assemble",
                        lambda *a, **k: calls.append(1) or real(*a, **k))
    view.selection.set(everything)
    again = _items(view)
    assert calls == []
    assert [id(b) for b in _batches(again)] == [id(b)
                                                for b in _batches(first)]
    assert all(b.picked for b in _batches(again))


def test_a_run_picked_in_part_still_shows_which_part(gl):
    view = _view(40)
    _items(view)
    half = [o.id for o in view.scene.all()[:20]]
    view.selection.set([o.id for o in view.scene.all()])
    _items(view)
    view.selection.set(half)
    items = _items(view)
    picked = {o for b in _batches(items) if b.picked
              for o in b.gpu._share_key[1]}
    plain = {o for b in _batches(items) if not b.picked
             for o in b.gpu._share_key[1]}
    assert picked and plain and not picked & plain


def test_a_moved_run_keeps_its_batches_without_uploading_again(gl):
    """Letting go of a floor plan the gumball carried built and uploaded
    every batch of it again; moved by one vector, a batch is the same
    buffers drawn from a moved anchor."""
    view = _view(40)
    before = _batches(_items(view))
    boxes = [b.mesh.bounds() for b in before]
    anchors = [np.zeros(3) if b.gpu.anchor is None
               else np.asarray(b.gpu.anchor, float) for b in before]
    scene = view.scene
    scene.move([o.id for o in scene.all()], (5.0, 0, 0))
    _sync(view)
    uploads = gpu_share.count()
    gl.calls.clear()
    after = _batches(_items(view))
    assert len(after) == len(before)
    assert not gl.calls.get("glBufferData")
    assert gpu_share.count() == uploads
    for (lo, hi), anchor, batch in zip(boxes, anchors, after):
        new_lo, new_hi = batch.mesh.bounds()
        assert np.allclose(new_lo, np.add(lo, (5, 0, 0)))
        assert np.allclose(new_hi, np.add(hi, (5, 0, 0)))
        assert np.allclose(batch.gpu.anchor, anchor + (5.0, 0.0, 0.0))


def test_the_panes_share_what_a_moved_object_is_on_the_card(gl, monkeypatch):
    """Letting go of a moved plan worked out every object's GPU entry anew
    in each of the panes."""
    view = _view(40)
    _items(view)
    scene = view.scene
    made = []
    real = vp_mod._GpuObject.__init__
    monkeypatch.setattr(vp_mod._GpuObject, "__init__",
                        lambda self, *a, **k: made.append(1)
                        or real(self, *a, **k))
    scene.move([o.id for o in scene.all()], (5.0, 0.0, 0.0))
    _sync(view)
    assert len(made) == 40
    view._gpu, view._gpu_synced = {}, None      # as another pane starts
    _sync(view)
    assert len(made) == 40
    for obj in scene.all():
        gpu = view._gpu[obj.id]
        assert gpu.mesh_key == obj.mesh.uid
        assert np.allclose(gpu.anchor, obj.mesh.origin)


def test_a_moved_picked_plan_is_drawn_without_putting_it_together(
        gl, monkeypatch):
    """After a move the looks and runs stand: only the batches are carried
    to where the objects went."""
    view = _view(600)
    scene = view.scene
    view.selection.set([o.id for o in scene.all()])
    before = _batches(_items(view))
    scene.move([o.id for o in scene.all()], (0.0, 4.0, 0.0))
    _sync(view)
    calls = []
    for name in ("_assemble", "_batch_look"):
        real = getattr(view, name)
        monkeypatch.setattr(view, name, lambda *a, _r=real, **k:
                            calls.append(1) or _r(*a, **k))
    after = _batches(_items(view))
    assert calls == []
    assert [len(b.key) for b in after] == [len(b.key) for b in before]
    assert all(b.picked for b in after)
    for old, new in zip(before, after):
        lo, hi = old.mesh.bounds()
        assert np.allclose(new.mesh.bounds()[0], np.add(lo, (0, 4, 0)))
    view.selection.set([])
    plain = _batches(_items(view))
    assert plain and not any(b.picked for b in plain)


def test_runs_are_cut_where_they_were_after_a_move(gl, monkeypatch):
    monkeypatch.setattr(vp_mod, "BATCH_CUT_EVERY", CUT_EVERY)
    view = _view(600)
    keys = [len(b.key) for b in _batches(_items(view))]
    assert len(keys) > 1
    scene = view.scene
    scene.move([o.id for o in scene.all()], (0, 3.0, 0))
    _sync(view)
    assert [len(b.key) for b in _batches(_items(view))] == keys


def _drawn_order(gl, view, **kw):
    """What a frame draws, in order, batches and all: the list it culls."""
    seen = []
    cull = view._cull

    def catch(mvp, objects, **kw):
        seen.append(list(objects))
        return cull(mvp, objects, **kw)
    view._cull = catch
    _frame_draws(gl, view, **kw)
    return seen[0]


def test_one_see_through_object_leaves_the_rest_batched(gl):
    """The cave has one surface at 28% opacity among thousands of curves,
    and it used to send the whole frame down the one-at-a-time path."""
    view = _view(40)
    view.scene.all()[7].material = {"opacity": 0.5}
    assert _frame_draws(gl, view) <= 12


def test_see_through_objects_are_drawn_last_back_to_front(gl):
    """They blend over what is behind them, so everything opaque goes
    down first, and the farther of two see-through ones before the nearer."""
    view = _view(40)
    objs = view.scene.all()
    near, far = sorted((objs[3], objs[30]), key=lambda o: np.linalg.norm(
        np.mean(o.bbox(), axis=0) - np.asarray(view.camera.position)))
    for o in (near, far):
        o.material = {"opacity": 0.5}
    order = _drawn_order(gl, view)
    assert order[-2:] == [far, near]
    assert _batches(order[:-2]), "the opaque ones still batch"
    assert not any(o in (near, far) for o in order[:-2])


def test_a_ghosted_frame_is_still_drawn_an_object_at_a_time(gl):
    view = _view(40)
    assert _frame_draws(gl, view, mode_override="ghosted") >= 40


@pytest.mark.parametrize("mode", ["ghosted", "rendered"])
def test_modes_with_an_order_or_materials_are_not_batched(gl, mode):
    view = _view(40)
    assert _frame_draws(gl, view, mode_override=mode) >= 40


def test_a_clipped_frame_is_batched_too(gl, monkeypatch):
    """A plane in the view used to draw every object on its own, which on
    a survey drawing was a frame per second with a command running."""
    view = _view(40)
    plane = (0.0, 0.0, 1.0, 100.0)
    monkeypatch.setattr(view, "_clip_vectors", lambda: [plane])
    monkeypatch.setattr(view, "_draw_section_caps", lambda *a: None)
    assert _frame_draws(gl, view) < 40


def test_far_objects_near_one_another_share_an_anchor(gl):
    """Far from home and close together, as a survey is: one batch, drawn
    from the first object's anchor, its offsets small."""
    batches = _batches(_items(_view(9, far=True)))
    assert batches
    assert all(b.gpu.anchor is not None for b in batches)


def test_far_objects_far_apart_keep_their_anchors_apart(gl):
    view = _view(0)
    for x in (3_000_000.0, 3_000_000.0 + 2 * vp_mod.BATCH_SPAN):
        for k in range(3):
            view.scene.add(g.make_box((x + k * 3.0, 0.0, 0.0), 1, 1, 1))
    _sync(view)
    for batch in _batches(_items(view)):
        lo, hi = batch.mesh.bounds()
        assert hi[0] - lo[0] < vp_mod.BATCH_SPAN, "one batch spans both"


@pytest.mark.parametrize("order", ("near first", "far first"))
def test_a_plan_from_near_home_to_far_runs_on(gl, order):
    """Every other line past the distance a mesh keeps an anchor of its own
    from: the run was cut at each, four hundred batches for sixty."""
    view = _view(0)
    xs = [100.0, vp_mod.ANCHOR_NEAR * 2] * 6
    for i, x in enumerate(xs if order == "near first" else xs[::-1]):
        view.scene.add(g.make_line((x, i, 0.0), (x + 50.0, i, 0.0)))
    _sync(view)
    (batch,) = _batches(_items(view))
    lo, hi = batch.mesh.bounds()
    assert np.allclose(lo, (100.0, 0.0, 0.0), atol=0.01)
    assert np.allclose(hi, (vp_mod.ANCHOR_NEAR * 2 + 50.0, 11.0, 0.0),
                       atol=0.01)
    assert batch.gpu.anchor is not None


def test_a_run_near_home_keeps_the_worlds_own_numbers(gl):
    assert all(b.gpu.anchor is None for b in _batches(_items(_view(9))))


def test_dashes_keep_their_own_buffers(gl):
    view = _view(9)
    assert all(vp_mod._GpuObject(o.mesh, dash_key="Dashed").plain is False
               for o in view.scene.all())


def test_a_mesh_too_big_to_be_worth_it_keeps_its_call(gl):
    grid = np.array([[x, y, 0.0] for x in range(40) for y in range(40)])
    tris = np.array([(a, a + 1, a + 40) for a in range(1500)
                     if (a + 1) % 40], np.uint32)
    big = tessellate(MeshShape(grid, tris))
    assert len(big.triangles) > vp_mod.BATCH_MAX_TRIANGLES / 2
    limit = vp_mod.BATCH_MAX_TRIANGLES
    assert vp_mod._GpuObject(big, dash_key="Continuous").plain is (
        len(big.triangles) <= limit)


def test_points_and_hatches_stay_out(gl):
    view = _view(0)
    dot = view.scene.add(g.make_point((0.0, 0.0, 0.0)))
    for i in range(4):
        view.scene.add(g.make_point((i + 1.0, 0.0, 0.0)))
    _sync(view)
    assert view._gpu[dot.id].plain is False
    assert not _batches(_items(view))


# -- what it costs to keep --

def test_one_deleted_object_rebuilds_one_batch(gl, monkeypatch):
    """Why a run is cut by the mesh and not by counting: counting would move
    every batch after this one, and they would all go up again."""
    monkeypatch.setattr(vp_mod, "BATCH_CUT_EVERY", CUT_EVERY)
    view = _view(300)
    before = {b.gpu._share_key[1] for b in _batches(_items(view))}
    assert len(before) > 1
    view.scene.remove(view.scene.all()[150].id)
    _sync(view)
    after = {b.gpu._share_key[1] for b in _batches(_items(view))}
    assert len(after - before) <= 1


def test_batches_nobody_draws_are_given_back(gl):
    view = _view(70)
    _items(view)
    first = list(view._batches.values())
    assert first
    view.scene.all()[0].color = (1.0, 0.0, 0.0)
    for obj in view.scene.all():
        view.selection.set([obj.id])
    view.selection.set([o.id for o in view.scene.all()])
    for _ in range(vp_mod.BATCH_KEEP_DRAWS * 2 + 1):
        _items(view)
    kept = list(view._batches.values())
    assert not any(b in kept for b in first)
    assert all(b.picked for b in kept)


def test_a_batch_does_not_keep_its_merged_mesh_once_uploaded(gl, monkeypatch):
    """The card holds the batch. Holding the merged arrays as well would
    keep every small object's geometry twice over."""
    made = []

    def merging(meshes, origin=None):
        mesh = merged(meshes, origin)
        made.append(weakref.ref(mesh))
        return mesh

    monkeypatch.setattr(vp_mod, "merged", merging)
    view = _view(70)
    items = _items(view)
    gc.collect()
    assert made and all(ref() is None for ref in made)
    assert len(view._cull(_matrices(view)[0], items)) == len(items)


def test_a_batch_off_screen_is_still_culled(gl):
    view = _view(70)
    items = _items(view)
    view.camera.target = np.array([0.0, 0.0, -10_000.0])
    view.camera.distance = 5.0
    assert not _batches(view._cull(_matrices(view)[0], items))


def test_objects_arriving_in_waves_leave_no_old_batches_behind(gl):
    """A file loads in waves, and each wave lengthens the run the last one
    ended in. The batch it grew out of is never drawn again."""
    view = _view(0)
    for wave in range(8):
        for i in range(25):
            x = (wave * 25 + i) * 3.0
            view.scene.add(g.make_box((x, 0.0, 0.0), 1.0, 1.0, 1.0))
        _sync(view)
        items = _items(view)
    in_use = {b.gpu._share_key[1] for b in _batches(items)}
    assert set(view._batches) == in_use


def test_a_deleted_objects_batch_is_given_back_at_once(gl):
    view = _view(70)
    _items(view)
    gone = view.scene.all()[30]
    uid = gone.mesh.uid
    view.scene.remove(gone.id)
    _sync(view)
    _items(view)
    assert not [key for key in view._batches if uid in key]


def test_details_showing_different_objects_keep_their_batches(gl):
    """A sheet draws each of its details through one viewport. One that
    leaves out the end of a run must not cost the other its batch on
    every frame."""
    view = _view(40)
    everything = view.scene.visible_objects()
    fewer = everything[:20] + everything[25:]
    for objects in (fewer, everything, fewer, everything):
        view._batched(objects, set(), "shaded", False)
    held = gpu_share.count()
    for objects in (fewer, everything, fewer, everything):
        view._batched(objects, set(), "shaded", False)
    assert gpu_share.count() == held


def test_a_lost_context_lets_go_of_the_batches(gl):
    view = _view(70)
    _items(view)
    view._drop_gpu_cache()
    assert not view._batches
    assert gpu_share.count() == 0


# -- merging --

def test_merged_triangles_point_at_their_own_vertices():
    a = tessellate(g.make_box((0, 0, 0), 1, 1, 1))
    b = tessellate(g.make_box((5, 0, 0), 2, 2, 2))
    m = merged([a, b])
    assert len(m.local) == len(a.local) + len(b.local)
    assert m.triangles.dtype == np.uint32
    assert np.array_equal(m.local[m.triangles[:len(a.triangles)]],
                          a.local[a.triangles])
    assert np.array_equal(m.local[m.triangles[len(a.triangles):]],
                          b.local[b.triangles])
    assert len(m.local_edges) == len(a.local_edges) + len(b.local_edges)
    assert len(m.normals) == len(m.local) == len(m.curvature)


def test_merged_curves_have_no_faces():
    a = tessellate(g.make_line((0, 0, 0), (1, 0, 0)))
    m = merged([a, a])
    assert not m.has_faces
    assert len(m.local_edges) == 2 * len(a.local_edges)


def test_a_mesh_without_curvature_is_filled_in():
    a = tessellate(g.make_box((0, 0, 0), 1, 1, 1))
    a.curvature = np.zeros(0, np.float32)
    assert len(merged([a, a]).curvature) == 2 * len(a.local)


def test_merging_leaves_the_originals_alone():
    a = tessellate(g.make_box((0, 0, 0), 1, 1, 1))
    before = a.triangles.copy()
    merged([a, a])
    assert np.array_equal(a.triangles, before)

@pytest.mark.parametrize("far", [False, True])
def test_a_clipped_batch_is_clipped_for_the_ambient_occlusion_too(
        gl, monkeypatch, far):
    """The occlusion's own depth was drawn from a batch without the planes,
    so it shaded the halves they had cut away."""
    view = _view(40, far=far)
    plane = np.array((0.0, 0.0, 1.0, 100.0), np.float32)
    monkeypatch.setattr(view, "_clip_vectors", lambda: [plane])
    monkeypatch.setattr(view, "_draw_section_caps", lambda *a: None)
    view._ao_draws = []
    _frame_draws(gl, view)
    draws, view._ao_draws = view._ao_draws, None
    assert draws
    for vao, count, mvp, clips in draws:
        assert len(clips) == 1, "an occlusion draw left unclipped"


# -- kept between frames --

def _counting_batched(view):
    calls = []
    batched = view._batched

    def count(*a, **k):
        calls.append(1)
        return batched(*a, **k)
    view._batched = count
    return calls


def test_a_frame_that_only_moves_the_camera_reuses_the_runs(gl):
    """Working the runs out again was most of an orbit's frame on a
    drawing of forty thousand objects."""
    view = _view(40)
    calls = _counting_batched(view)
    _frame_draws(gl, view)
    view.camera.orbit(30, 10)
    draws = _frame_draws(gl, view)
    assert len(calls) == 1
    assert draws <= 12


def test_a_kept_frame_shows_a_new_colour_unannounced(gl):
    view = _view(10)
    first = _batches(_drawn_order(gl, view))[0].look
    for o in view.scene.all():
        o.color = (1.0, 0.0, 0.0)
    assert _batches(_drawn_order(gl, view))[0].look != first


def test_a_kept_frame_shows_a_layers_new_colour(gl):
    view = _view(10)
    first = _batches(_drawn_order(gl, view))[0].look
    view.scene.layers.set_color(view.scene.all()[0].layer_id,
                                (0.0, 0.0, 1.0))
    assert _batches(_drawn_order(gl, view))[0].look != first


def test_a_kept_frame_lets_a_picked_object_out(gl):
    view = _view(9)
    _drawn_order(gl, view)
    odd = view.scene.all()[4]
    view.selection.set([odd.id])
    assert any(i is odd for i in _drawn_order(gl, view))


def test_a_kept_frame_sees_an_object_go(gl):
    view = _view(9)
    before = _drawn_order(gl, view)
    view.scene.remove(view.scene.all()[4].id)
    _sync(view)
    after = _drawn_order(gl, view)
    assert len(_uids(after)) == len(_uids(before)) - 1


def test_a_click_that_only_picks_works_out_no_looks_again(gl):
    """Picking an object changes the runs, not what each object looks like:
    on forty thousand objects working that out again was most of a click."""
    view = _view(9)
    _drawn_order(gl, view)
    plan = view._batch_plan_kept[2]
    view.selection.set([view.scene.all()[4].id])
    _drawn_order(gl, view)
    assert view._batch_plan_kept[2] is plan


def test_letting_go_of_a_pick_puts_it_back_in_its_batch(gl):
    view = _view(9)
    before = _uids(_drawn_order(gl, view))
    view.selection.set([view.scene.all()[4].id])
    _drawn_order(gl, view)
    view.selection.set([])
    after = _drawn_order(gl, view)
    assert _uids(after) == before
    assert len(_batches(after)) == 1


def test_a_hovered_chooser_row_is_drawn_on_its_own(gl):
    view = _view(9)
    _drawn_order(gl, view)
    odd = view.scene.all()[4]
    view._choice_hover = odd.id
    assert any(i is odd for i in _drawn_order(gl, view))


def test_a_new_draw_order_is_drawn_unannounced(gl):
    view = _view(9)
    _drawn_order(gl, view)
    last = view.scene.all()[-1]
    last.draw_order = 5
    order = view._drawn_objects()
    assert order[0] is last


# -- hatches, and looks alike across layers --

def _hatch(scene, x=0.0, pattern="lines"):
    from blackbyrd3d.core.hatch import HatchShape
    (face,) = g.planar_regions([g.make_polyline(
        [(x, 0, 0), (x + 10, 0, 0), (x + 10, 10, 0), (x, 10, 0)],
        closed=True)])
    return scene.add(HatchShape(face, pattern, spacing=1.0))


def test_alike_hatches_share_a_draw_call(gl):
    view = _view(0)
    for i in range(6):
        _hatch(view.scene, i * 12.0)
    _sync(view)
    (batch,) = _batches(_items(view))
    assert batch.kind == "hatch"
    assert _frame_draws(gl, view) <= 4


def test_a_solid_hatch_batch_is_filled_and_its_depth_laid(gl):
    view = _view(0)
    for i in range(4):
        _hatch(view.scene, i * 12.0, "solid")
    _sync(view)
    laid = []
    lay = view._lay_hatch_depth

    def catch(fills, clips):
        laid.extend(fills)
        return lay(fills, clips)
    view._lay_hatch_depth = catch
    _frame_draws(gl, view)
    (batch,) = _batches(_items(view))
    assert batch.look[0] is not None
    assert [vao for vao, *_rest in laid] == [batch.gpu.tri_vao]


def test_a_dotted_hatch_keeps_out(gl):
    view = _view(0)
    hatches = [_hatch(view.scene, i * 12.0, "dots") for i in range(4)]
    _sync(view)
    items = _items(view)
    assert not _batches(items)
    assert all(h in items for h in hatches)


def test_a_kept_frame_shows_a_hatchs_new_ink(gl):
    view = _view(0)
    for i in range(4):
        _hatch(view.scene, i * 12.0)
    _sync(view)
    first = _batches(_drawn_order(gl, view))[0].look
    for o in view.scene.all():
        o.hatch_style = {"color": "#ff0000"}
    assert _batches(_drawn_order(gl, view))[0].look != first


def test_objects_on_alike_layers_run_together(gl):
    view = _view(0)
    layers = view.scene.layers
    a = layers.create("A", color=(0.2, 0.4, 0.6))
    b = layers.create("B", color=(0.2, 0.4, 0.6))
    for i in range(8):
        obj = view.scene.add(g.make_box((i * 3.0, 0.0, 0.0), 1, 1, 1))
        view.scene.update(obj.id, layer_id=(a if i % 2 else b).id)
    _sync(view)
    assert len(_batches(_items(view))) == 1


def test_lines_of_different_rank_stay_apart(gl):
    """A line is drawn nearer by its layer's rank, and a batch has one."""
    view = _view(0)
    layers = view.scene.layers
    a = layers.create("A", color=(0.2, 0.4, 0.6))
    b = layers.create("B", color=(0.2, 0.4, 0.6))
    for i in range(8):
        obj = view.scene.add(g.make_polyline([(i, 0, 0), (i, 5, 0)]))
        view.scene.update(obj.id, layer_id=(a if i % 2 else b).id)
    _sync(view)
    view._line_rank = view._line_ranks()
    assert len({view._line_rank[o.id] for o in view.scene.all()}) == 2
    assert not _batches(_items(view))


def test_a_pick_held_past_the_keep_still_lets_go_into_a_batch(gl):
    """The batch a pick split stops being drawn and is given back in time;
    letting go of the pick then has to make it again, not miss it."""
    view = _view(9)
    before = _uids(_items(view))
    view.selection.set([view.scene.all()[4].id])
    for _ in range(vp_mod.BATCH_KEEP_DRAWS * 2 + 1):
        _items(view)
    view.selection.set([])
    after = _items(view)
    assert _uids(after) == before
    assert len(_batches(after)) == 1


def test_a_drag_carries_the_picked_batches_themselves(gl):
    """Built anew as a drag began, a plan's batches held up its first
    frame for most of a second."""
    view = _view(6)
    ids = [o.id for o in view.scene.all()]
    view.selection.set(ids)
    picked = _batches(_items(view))
    matrix = np.eye(4)
    view.selection.live_preview = {i: matrix for i in ids}
    carried = _batches(_items(view))
    assert carried and [id(b) for b in carried] == [id(b) for b in picked]
    assert all(b.look[7] and b.id in ids for b in carried)
    view.selection.live_preview = None
    assert all(not b.look[7] and b.id is None for b in _batches(_items(view)))
