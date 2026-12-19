"""A copy of a group is a group of its own: not loose objects, and not
more members of the group it was copied from."""

import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import GROUP_SEP, group_chain


def _grouped(scene, gid="outer" + GROUP_SEP + "inner"):
    a = scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    b = scene.add(g.make_box((3, 0, 0), 1, 1, 1))
    c = scene.add(g.make_box((6, 0, 0), 1, 1, 1))
    scene.update(a.id, group_id=gid)
    scene.update(b.id, group_id=gid)
    scene.update(c.id, group_id="outer")
    return {a.id, b.id, c.id}


def _copies(scene, originals):
    return [o for o in scene.all() if o.id not in originals]


def _assert_regrouped(copies):
    chains = [group_chain(o.group_id) for o in copies]
    assert all(chains)
    outers = {ch[0] for ch in chains}
    assert len(outers) == 1 and "outer" not in outers
    inners = {ch[1] for ch in chains if len(ch) == 2}
    assert len(inners) == 1 and "inner" not in inners
    assert sorted(len(ch) for ch in chains) == [1, 2, 2]


def test_the_copy_command_makes_a_group_of_its_own(env):
    scene, selection, _history, _ctx, proc = env
    originals = _grouped(scene)
    selection.set(sorted(originals))
    assert proc.run("copy")
    proc.provide((0, 0, 0))
    proc.provide((0, 10, 0))
    proc.provide((0, 20, 0))
    proc.provide(None)

    copies = _copies(scene, originals)
    assert len(copies) == 6
    first = [o for o in copies if g.bbox(o.shape)[0][1] < 15]
    second = [o for o in copies if g.bbox(o.shape)[0][1] > 15]
    _assert_regrouped(first)
    _assert_regrouped(second)
    # each copy made is a group apart from the other
    assert ({group_chain(o.group_id)[0] for o in first}
            != {group_chain(o.group_id)[0] for o in second})
    assert {scene.get(i).group_id for i in originals} == {
        "outer" + GROUP_SEP + "inner", "outer"}


@pytest.fixture
def win(tmp_path, monkeypatch):
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "settings.json"))
    monkeypatch.setenv("BYRD3D_NO_RECOVER", "1")
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    QApplication.clipboard().clear()
    yield w
    w.mark_saved()
    w.close()


def test_copy_and_paste_keep_the_group(win):
    originals = _grouped(win.scene)
    win.selection.set(sorted(originals))
    win._copy_selected()
    win._paste()
    _assert_regrouped(_copies(win.scene, originals))


def test_an_alt_drag_with_the_gumball_keeps_the_group(env):
    from types import SimpleNamespace
    from blackbyrd3d.ui.gumball import Gumball
    scene = env[0]
    originals = _grouped(scene)
    fake = SimpleNamespace(vp=SimpleNamespace(scene=scene))
    regroup = {}
    for i in sorted(originals):
        Gumball._copy_of(fake, scene.get(i), regroup)
    _assert_regrouped(_copies(scene, originals))
