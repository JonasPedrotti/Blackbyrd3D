"""Attach: a model or scan linked by its path, not copied into the drawing.

The drawing keeps where the file is and where each copy stands; the
geometry is read from the file whenever the drawing opens. A scan of any
size costs the drawing a few hundred bytes.
"""

from __future__ import annotations

import os
import shutil
import zipfile

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.pointcloud import PointCloudShape
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import native


def _scan_file(folder, n=20000):
    rng = np.random.default_rng(7)
    pts = rng.random((n, 3)) * 50 + (2.5e6, 1.2e6, 300.0)
    src = Scene()
    src.add(PointCloudShape(pts, (rng.random((n, 3)) * 255).astype(np.uint8)),
            name="Station 1")
    path = os.path.join(folder, "scan.byrd")
    native.save_scene(src, path)
    return path, src.all()[0].shape


def _attach(proc, path):
    proc.run("attach --headless")
    proc.provide_text(path)


def _reopened(path):
    scene = Scene()
    notes = []
    native.load_scene(scene, path, notes=notes)
    return scene, notes


def _world(cloud):
    return cloud.to_world(cloud.local)


def test_an_attached_scan_is_not_written_into_the_drawing(env, tmp_path):
    scene, sel, _hist, _ctx, proc = env
    scan, cloud = _scan_file(str(tmp_path))
    _attach(proc, scan)
    (obj,) = sel.objects()
    assert obj.kind == "pointcloud"
    assert scene.block_defs[obj.block_id]["link"]["path"] == scan

    project = str(tmp_path / "project.byrd")
    native.save_scene(scene, project)
    with zipfile.ZipFile(project) as z:
        assert not [n for n in z.namelist() if n.startswith("blobs/")]
    assert os.path.getsize(project) < os.path.getsize(scan) / 20

    back, notes = _reopened(project)
    (again,) = back.all()
    assert not notes
    assert again.kind == "pointcloud" and again.block_id == obj.block_id
    np.testing.assert_allclose(_world(again.shape), _world(cloud), atol=1e-3)


def test_a_moved_and_turned_scan_opens_where_it_was_left(env, tmp_path):
    scene, sel, _hist, _ctx, proc = env
    scan, _cloud = _scan_file(str(tmp_path))
    _attach(proc, scan)
    (obj,) = sel.objects()
    m = np.eye(4)
    c, s = np.cos(0.4), np.sin(0.4)
    m[:2, :2] = [[c, -s], [s, c]]
    m[:3, 3] = (12.0, -3.0, 1.5)
    scene.replace_shape(obj.id, obj.shape.transformed(m))
    moved = scene.get(obj.id).shape

    project = str(tmp_path / "project.byrd")
    native.save_scene(scene, project)
    back, _notes = _reopened(project)
    (again,) = back.all()
    np.testing.assert_allclose(_world(again.shape), _world(moved), atol=1e-3)


def test_a_scan_with_points_taken_out_keeps_its_own_points(env, tmp_path):
    scene, sel, _hist, _ctx, proc = env
    scan, _cloud = _scan_file(str(tmp_path))
    _attach(proc, scan)
    (obj,) = sel.objects()
    scene.replace_shape(obj.id, obj.shape.without(range(100)))

    project = str(tmp_path / "project.byrd")
    native.save_scene(scene, project)
    back, _notes = _reopened(project)
    (again,) = back.all()
    assert again.shape.count == 20000 - 100


def test_a_solid_from_a_step_file_is_linked_too(env, tmp_path):
    scene, sel, _hist, _ctx, proc = env
    from blackbyrd3d import fileio
    src = Scene()
    src.add(g.make_box((0, 0, 0), 10, 20, 30), name="Bracket")
    step = str(tmp_path / "bracket.step")
    fileio.export_file(src, step)
    _attach(proc, step)
    (obj,) = sel.objects()
    scene.replace_shape(obj.id, g.translate(obj.shape, (100, 0, 0)))

    project = str(tmp_path / "project.byrd")
    native.save_scene(scene, project)
    back, _notes = _reopened(project)
    (again,) = back.all()
    assert again.bbox()[0][0] == pytest.approx(100, abs=1e-4)


def test_the_same_file_attached_twice_is_one_block(env, tmp_path):
    scene, _sel, _hist, _ctx, proc = env
    scan, _cloud = _scan_file(str(tmp_path))
    _attach(proc, scan)
    _attach(proc, scan)
    assert len(scene.block_defs) == 1
    assert len(scene.all()) == 2


def test_undo_takes_the_attached_file_away(env, tmp_path):
    scene, _sel, hist, _ctx, proc = env
    scan, _cloud = _scan_file(str(tmp_path))
    _attach(proc, scan)
    hist.undo()
    assert not scene.all() and not scene.block_defs


def test_a_project_moved_with_its_files_still_finds_them(env, tmp_path):
    scene, _sel, _hist, _ctx, proc = env
    first = tmp_path / "first"
    first.mkdir()
    scan, _cloud = _scan_file(str(first))
    _attach(proc, scan)
    native.save_scene(scene, str(first / "project.byrd"))

    moved = tmp_path / "moved"
    shutil.move(str(first), str(moved))
    back, notes = _reopened(str(moved / "project.byrd"))
    assert not notes and len(back.all()) == 1


def test_a_missing_file_is_named_and_not_lost_on_save(env, tmp_path):
    scene, _sel, _hist, _ctx, proc = env
    scan, _cloud = _scan_file(str(tmp_path))
    _attach(proc, scan)
    project = str(tmp_path / "project.byrd")
    native.save_scene(scene, project)

    os.rename(scan, scan + ".away")
    missing, notes = _reopened(project)
    assert notes == ["attached file not found: scan.byrd"]
    assert not missing.all()
    native.save_scene(missing, project)

    os.rename(scan + ".away", scan)
    back, notes = _reopened(project)
    assert not notes and len(back.all()) == 1


def _ply(folder, n=2000, seed=11):
    from blackbyrd3d import fileio
    rng = np.random.default_rng(seed)
    src = Scene()
    src.add(PointCloudShape(rng.random((n, 3)) * 10, None), name="Scan")
    path = os.path.join(folder, "scan.ply")
    fileio.export_file(src, path)
    return path


def test_a_file_read_once_is_read_from_the_cache_after(tmp_path,
                                                       monkeypatch):
    from blackbyrd3d import fileio
    from blackbyrd3d.fileio import links
    monkeypatch.setenv("BYRD3D_LINK_CACHE_DIR", str(tmp_path / "cache"))
    path = _ply(str(tmp_path))
    first = links.read_definition(path, "mm")

    def never(*_args, **_kwargs):
        raise AssertionError("read the file again")
    monkeypatch.setattr(fileio, "import_file", never)
    again = links.read_definition(path, "mm")
    np.testing.assert_allclose(_world(again["shapes"][0]),
                               _world(first["shapes"][0]), atol=1e-5)
    assert again["names"] == first["names"]


def test_a_changed_file_is_read_afresh(tmp_path, monkeypatch):
    from blackbyrd3d.fileio import links
    monkeypatch.setenv("BYRD3D_LINK_CACHE_DIR", str(tmp_path / "cache"))
    path = _ply(str(tmp_path), n=2000)
    assert links.read_definition(path, "mm")["shapes"][0].count == 2000
    _ply(str(tmp_path), n=3000, seed=12)
    assert links.read_definition(path, "mm")["shapes"][0].count == 3000


def test_the_cache_clears_what_was_used_longest_ago(tmp_path, monkeypatch):
    from blackbyrd3d.fileio import links
    cache = tmp_path / "cache"
    monkeypatch.setenv("BYRD3D_LINK_CACHE_DIR", str(cache))
    for n, name in enumerate(("old", "mid", "new")):
        for ext in (".byrd", ".json"):
            entry = cache / (name + ext)
            cache.mkdir(exist_ok=True)
            entry.write_bytes(b"x" * 100)
            os.utime(entry, (1000 + n, 1000 + n))
    links._prune(keep=str(cache / "new.byrd"), limit=250)
    assert sorted(p.name for p in cache.iterdir()) == [
        "mid.byrd", "mid.json", "new.byrd", "new.json"]


def _relink(proc, name, path):
    proc.run("relink --headless")
    proc.provide_text(name)
    proc.provide_text(path)


def _turned(scene, obj):
    m = np.eye(4)
    m[:2, :2] = [[0, -1], [1, 0]]
    m[:3, 3] = (5.0, 6.0, 7.0)
    scene.replace_shape(obj.id, obj.shape.transformed(m))
    return m


def test_a_missing_file_is_relinked_and_its_copies_come_back_in_place(
        env, tmp_path):
    scene, sel, hist, _ctx, proc = env
    scan, cloud = _scan_file(str(tmp_path))
    _attach(proc, scan)
    (obj,) = sel.objects()
    m = _turned(scene, obj)
    project = str(tmp_path / "project.byrd")
    native.save_scene(scene, project)

    moved = str(tmp_path / "elsewhere.byrd")
    os.rename(scan, moved)
    native.load_scene(scene, project)
    assert not scene.all() and list(scene.unresolved_links)

    _relink(proc, "scan", moved)
    (again,) = scene.all()
    assert not scene.unresolved_links
    np.testing.assert_allclose(_world(again.shape),
                               _world(cloud.transformed(m)), atol=1e-3)
    bd = scene.block_defs[again.block_id]
    assert bd["link"]["path"] == moved and bd["name"] == "scan"

    hist.undo()
    assert not scene.all() and list(scene.unresolved_links)


def test_reload_reads_a_changed_file_and_keeps_its_copies_in_place(
        env, tmp_path):
    scene, sel, _hist, _ctx, proc = env
    path = _ply(str(tmp_path), n=2000)
    _attach(proc, path)
    (obj,) = sel.objects()
    layer = scene.layers.create("Scans", (0.5, 0.5, 0.5)).id
    scene.update(obj.id, layer_id=layer)
    m = _turned(scene, scene.get(obj.id))

    proc.run("reload")
    assert len(scene.all()) == 1 and scene.all()[0].shape.count == 2000

    os.remove(path)
    _ply(str(tmp_path), n=3000, seed=12)
    proc.run("reload")
    (again,) = scene.all()
    assert again.shape.count == 3000 and again.layer_id == layer
    fresh = links_read(path)
    np.testing.assert_allclose(_world(again.shape),
                               _world(fresh.transformed(m)), atol=1e-3)


def links_read(path):
    from blackbyrd3d.fileio import links
    return links.read_definition(path, "mm")["shapes"][0]


def test_structure_shows_a_missing_file_to_relink(env, tmp_path):
    from blackbyrd3d.ui.structure_panel import StructurePanel
    scene, sel, hist, _ctx, proc = env
    scan, _cloud = _scan_file(str(tmp_path))
    _attach(proc, scan)
    project = str(tmp_path / "project.byrd")
    native.save_scene(scene, project)
    os.rename(scan, scan + ".away")
    native.load_scene(scene, project)

    panel = StructurePanel(scene, hist, sel)
    rows = [panel.tree.topLevelItem(i).text(0)
            for i in range(panel.tree.topLevelItemCount())]
    assert rows == ["scan (not found)"]


def _missing_project(env, tmp_path):
    scene, _sel, _hist, _ctx, proc = env
    scan, _cloud = _scan_file(str(tmp_path))
    _attach(proc, scan)
    project = str(tmp_path / "project.byrd")
    native.save_scene(scene, project)
    moved = os.path.join(os.path.dirname(scan), "moved.byrd")
    os.rename(scan, moved)
    return project, moved


def test_the_card_relinks_each_missing_file_and_closes_when_all_are(
        env, tmp_path):
    from blackbyrd3d.ui.missing_links import MissingLinks
    scene, *_ = env
    project, _away = _missing_project(env, tmp_path)
    native.load_scene(scene, project)
    asked = []

    def find(bid):
        asked.append(bid)
        return len(asked) > 1               # the first chooser is cancelled
    card = MissingLinks(None, dict(scene.unresolved_links), find)
    assert card.heading.text() == "Attached file not found"
    (bid,) = scene.unresolved_links
    card._find(bid)
    assert card.result() == 0
    card._find(bid)
    assert card.result() == card.DialogCode.Accepted


def test_opening_a_drawing_with_a_missing_file_asks_to_relink(
        env, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QApplication
    from blackbyrd3d.app import MainWindow
    from blackbyrd3d.ui import missing_links
    project, away = _missing_project(env, tmp_path)
    w = MainWindow()
    try:
        def ask(window):
            assert list(window.scene.all()) == []
            (bid,) = window.scene.unresolved_links
            window.run_command("relink --headless",
                               window.scene.unresolved_links[bid]["def"]
                               ["name"], away)
        monkeypatch.setattr(missing_links, "ask", ask)
        w._open_path(project)
        QApplication.processEvents()
        assert len(w.scene.all()) == 1 and not w.scene.unresolved_links
    finally:
        w.mark_saved()
        w.close()


def _step(folder):
    from blackbyrd3d import fileio
    src = Scene()
    src.add(g.make_box((0, 0, 0), 10, 20, 30), name="Bracket")
    path = os.path.join(folder, "bracket.step")
    fileio.export_file(src, path)
    return path


def test_insert_embeds_a_file_as_a_block_at_the_point(env, tmp_path):
    scene, sel, _hist, _ctx, proc = env
    step = _step(str(tmp_path))
    proc.run("insert --headless")          # no blocks yet: straight to a file
    proc.provide_text(step)
    proc.provide_text("")                  # a model is offered embedded
    proc.provide_text("100,0,0")
    (obj,) = sel.objects()
    bd = scene.block_defs[obj.block_id]
    assert bd["name"] == "bracket" and "link" not in bd
    assert obj.bbox()[0][0] == pytest.approx(100, abs=1e-4)


def test_insert_links_a_scan_and_offers_the_blocks_there_are(env, tmp_path):
    scene, sel, _hist, _ctx, proc = env
    scan = _ply(str(tmp_path))
    step = _step(str(tmp_path))
    proc.run("insert --headless")
    proc.provide_text(step)
    proc.provide_text("Linked")
    proc.provide_text("0,0,0")

    proc.run("insert --headless")
    assert "FromFile" in proc.request.options
    proc.provide_text("FromFile")
    proc.provide_text(scan)
    assert proc.request.default == "Linked"
    proc.provide_text("")
    proc.provide_text("0,0,5")
    (cloud,) = sel.objects()
    assert scene.block_defs[cloud.block_id]["link"]["path"] == scan
    lowest = links_read(scan).bbox()[0][2]
    assert cloud.bbox()[0][2] == pytest.approx(lowest + 5, abs=1e-4)
    assert all(bd.get("link") for bd in scene.block_defs.values())


def test_an_embedded_file_is_saved_with_the_drawing(env, tmp_path):
    scene, sel, hist, _ctx, proc = env
    step = _step(str(tmp_path))
    scan = _ply(str(tmp_path))
    _attach(proc, step)
    _attach(proc, scan)
    proc.run("embed")
    proc.provide_text("bracket")
    bids = {bd["name"]: bid for bid, bd in scene.block_defs.items()}
    assert "link" not in scene.block_defs[bids["bracket"]]
    assert scene.block_defs[bids["scan"]]["link"]

    proc.run("embed")
    proc.provide_text("scan")
    project = str(tmp_path / "project.byrd")
    native.save_scene(scene, project)
    os.remove(step)
    os.remove(scan)
    back, notes = _reopened(project)
    assert not notes and len(back.all()) == 2
    assert not any(bd.get("link") for bd in back.block_defs.values())

    hist.undo()
    assert scene.block_defs[bids["scan"]]["link"]
