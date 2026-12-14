"""A .byrd exported from a pick has a preview of only what it holds.

Asked for: exporting a selection as .byrd took its preview of everything
in sight, objects left out of the file too. The preview now shows only
the exported objects, unpicked, as if they had been isolated, and the
window never shows that step: the view is drawn that way off screen for
the picture alone and is left as it was.

Asked for too: the export's file chooser opens in the folder of the
project that is open, as Save As does, not in the home folder.
"""

from __future__ import annotations

import os

import pytest
from PySide6.QtGui import QImage

from blackbyrd3d.commands.file import _thumbnail
from blackbyrd3d.core import geometry as g


@pytest.fixture
def window(_qapp):
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w.set_view_layout("single")
    w.resize(900, 700)
    w.show()
    vp = w.viewport
    vp.grabFramebuffer()
    if not (vp.isValid() and getattr(vp, "_mesh_prog", 0)):
        w.mark_saved()
        w.close()
        pytest.skip("no GL 3.3 to draw with here (CI runs offscreen)")
    yield w, vp
    w.mark_saved()
    w.close()


def _image(png: bytes) -> QImage:
    image = QImage()
    assert image.loadFromData(png, "PNG")
    return image


def test_the_preview_shows_only_the_exported_objects(window):
    w, vp = window
    scene = w.scene
    kept = scene.add(g.make_box((0, 0, 0), 10, 10, 10), "kept")
    left = scene.add(g.make_box((30, 0, 0), 10, 10, 10), "left out")
    vp.zoom_extents()
    w.ctx.selection.set([kept.id])

    preview = _image(_thumbnail(w.ctx, [kept.id]))

    assert scene.showing_only is None
    assert vp.selection is w.ctx.selection
    assert w.ctx.selection.ids == [kept.id]
    everything = _image(_thumbnail(w.ctx))
    assert preview != everything

    w.ctx.selection.clear()
    scene.update(left.id, visible=False)
    alone = _image(_thumbnail(w.ctx))
    assert preview == alone, "as if isolated, and not picked"


# --- where the chooser opens --------------------------------------------------

def test_export_starts_in_the_open_projects_folder(env, tmp_path):
    scene, selection, _history, ctx, proc = env
    box = scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    selection.set([box.id])
    ctx.current_path = str(tmp_path / "plans" / "house.byrd")

    proc.run("export")

    assert proc.request.default == str(tmp_path / "plans" / "untitled.step")
    proc.cancel()


def test_export_with_no_project_starts_at_home(env):
    scene, selection, _history, ctx, proc = env
    box = scene.add(g.make_box((0, 0, 0), 10, 10, 10))
    selection.set([box.id])
    ctx.current_path = None

    proc.run("export")

    assert proc.request.default == os.path.join("~", "untitled.step")
    proc.cancel()
