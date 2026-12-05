"""Writing a big .byrd is most of the save. The progress card hears from
every chunk, so the window keeps answering instead of Windows calling it
hung and closing it mid-write; a cancel there leaves the file as it was."""

from __future__ import annotations

import os

import numpy as np
import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.pointcloud import PointCloudShape
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.fileio import native
from blackbyrd3d.fileio.progress import Cancelled, Progress


def _scene():
    scene = Scene()
    scene.add(g.make_box((0, 0, 0), 1, 1, 1), name="Box")
    xyz = np.random.default_rng(1).random((20000, 3)).astype(np.float32)
    scene.add(PointCloudShape(xyz), name="Scan")
    return scene


def test_every_chunk_is_reported(tmp_path, monkeypatch):
    monkeypatch.setattr(native, "_CHUNK", 4096)
    heard = []
    native.save_scene(_scene(), str(tmp_path / "a.byrd"),
                      progress=Progress(lambda f, m: heard.append((f, m))))
    writing = [(f, m) for f, m in heard if f > 0.4]
    assert len(writing) > 20
    assert any(m == "Writing point clouds…" for _, m in writing)
    fractions = [f for f, _ in heard]
    assert fractions == sorted(fractions)
    assert fractions[-1] == pytest.approx(1.0)


def test_what_is_written_reads_back(tmp_path, monkeypatch):
    monkeypatch.setattr(native, "_CHUNK", 4096)
    scene = _scene()
    path = str(tmp_path / "a.byrd")
    native.save_scene(scene, path)
    opened = Scene()
    native.load_scene(opened, path)
    clouds = [o.shape for o in opened.all() if o.kind == "pointcloud"]
    saved = [o.shape for o in scene.all() if o.kind == "pointcloud"]
    assert np.array_equal(clouds[0].local, saved[0].local)
    assert {o.name for o in opened.all()} == {"Box", "Scan"}


def test_a_cancel_while_writing_leaves_the_file_as_it_was(tmp_path,
                                                         monkeypatch):
    monkeypatch.setattr(native, "_CHUNK", 4096)
    path = tmp_path / "a.byrd"
    path.write_bytes(b"the earlier save")

    def stop_once_writing(fraction, message):
        return not message.startswith("Writing point clouds")

    with pytest.raises(Cancelled):
        native.save_scene(_scene(), str(path),
                          progress=Progress(stop_once_writing))
    assert path.read_bytes() == b"the earlier save"
    assert not os.path.exists(str(path) + ".tmp")
