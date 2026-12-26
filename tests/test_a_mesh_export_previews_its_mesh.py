"""While a mesh export's quality is chosen, the picked objects show the
mesh the file will hold, triangle edges on and isocurves off, and look as
before once the choice is made."""

import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.fileio import mesh_quality
from blackbyrd3d.ui.export_preview import MeshPreview


@pytest.fixture
def window():
    from blackbyrd3d.app import MainWindow
    win = MainWindow()
    try:
        yield win
    finally:
        win.mark_saved()
        win.close()

def test_the_preview_shows_the_export_mesh_and_puts_everything_back(window):
    ball = window.scene.add(g.make_sphere((0, 0, 0), 20))
    window.selection.set([ball.id])
    own = ball.mesh
    vp = window.viewport
    looks = (vp._iso_override, vp._edge_override)

    preview = MeshPreview(window, [ball])
    preview.show("draft")
    draft = ball.mesh
    assert draft is not own
    assert len(draft.iso_segments) == 0
    # every triangle side is an edge: on a closed mesh E = 3T / 2
    assert len(draft.edge_segments) >= 1.5 * len(draft.triangles) - 1
    assert (vp._iso_override, vp._edge_override) == (False, True)
    assert list(window.selection.ids) == []
    preview.show("ultra")
    assert len(ball.mesh.triangles) > len(draft.triangles)

    preview.close()
    assert ball.mesh is own
    assert (vp._iso_override, vp._edge_override) == looks
    assert list(window.selection.ids) == [ball.id]

def test_kept_meshes_are_made_once_per_quality():
    ball = g.make_sphere((0, 0, 0), 20)
    with mesh_quality.meshes_kept():
        first = mesh_quality.export_mesh(ball, "fine")
        assert mesh_quality.export_mesh(ball, "fine") is first
        assert mesh_quality.export_mesh(ball, "draft") is not first
    assert mesh_quality.export_mesh(ball, "fine") is not first

@pytest.mark.parametrize("ext", [".obj", ".3mf", ".fbx"])
def test_every_mesh_format_follows_the_quality(tmp_path, ext):
    from blackbyrd3d import fileio
    from blackbyrd3d.core.scene import Scene
    sc = Scene()
    sc.add(g.make_sphere((0, 0, 0), 15), name="ball")
    draft, ultra = tmp_path / f"d{ext}", tmp_path / f"u{ext}"
    fileio.export_file(sc, str(draft), mesh_quality="draft")
    fileio.export_file(sc, str(ultra), mesh_quality="ultra")
    assert ultra.stat().st_size > draft.stat().st_size
