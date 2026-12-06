"""Group and Ungroup change nothing you can see, so the objects they touched
light up white for a moment, as after Split."""

import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.app import MainWindow
from blackbyrd3d.core import geometry as g


@pytest.fixture
def window(tmp_path, monkeypatch):
    monkeypatch.setenv("BYRD3D_CONFIG", str(tmp_path / "cfg.json"))
    monkeypatch.setenv("BYRD3D_AUTOSAVE_DIR", str(tmp_path / "autosave"))
    w = MainWindow()
    yield w
    w.processor.cancel()
    w._saved_revision = w.scene.revision
    w.close()


def _lit(window, obj_id):
    return [vp._flash_amount(obj_id) for vp in window.all_viewports()]


def _boxes(window):
    return [window.scene.add(g.make_box((x, 0, 0), 2, 2, 2))
            for x in (0, 6, 20)]


def test_grouped_objects_light_up(window):
    a, b, other = _boxes(window)
    window.selection.set([a.id, b.id])
    window.processor.run("group")
    QApplication.processEvents()
    for obj in (a, b):
        assert all(amount > 0.5 for amount in _lit(window, obj.id))
    assert all(amount == 0 for amount in _lit(window, other.id))


def test_ungrouped_objects_light_up(window):
    a, b, other = _boxes(window)
    window.selection.set([a.id, b.id])
    window.processor.run("group")
    for vp in window.all_viewports():
        vp._flashes.clear()
    window.selection.set([a.id, b.id])
    window.processor.run("ungroup")
    QApplication.processEvents()
    assert window.scene.get(a.id).group_id is None
    for obj in (a, b):
        assert all(amount > 0.5 for amount in _lit(window, obj.id))
    assert all(amount == 0 for amount in _lit(window, other.id))
