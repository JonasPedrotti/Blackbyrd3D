import json
import os

import pytest

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.utils.autosave import AutosaveManager


def test_autosave_and_recovery_cycle(tmp_path):
    d = str(tmp_path)
    scene = Scene()
    scene.add(g.make_box((0, 0, 0), 2, 2, 2), name="Crash Box")
    mgr = AutosaveManager(scene, d)
    assert os.path.exists(mgr.lock_path)

    assert mgr.maybe_autosave() is True
    assert os.path.exists(mgr.autosave_path)
    assert mgr.maybe_autosave() is False       # unchanged -> skipped
    scene.add(g.make_sphere((5, 0, 0), 1))
    assert mgr.maybe_autosave() is True

    # simulate a crash: fake a dead session's lockfile
    stale_lock = os.path.join(d, "session-999999.json")
    stale_save = os.path.join(d, "autosave-999999.byrd")
    os.rename(mgr.autosave_path, stale_save)
    with open(stale_lock, "w", encoding="utf-8") as f:
        json.dump({"pid": 999999, "autosave": stale_save,
                   "doc_path": "/tmp/mydoc.byrd"}, f)

    # a fresh session finds and recovers it
    scene2 = Scene()
    mgr2 = AutosaveManager(scene2, d)
    found = mgr2.find_recoverable()
    assert len(found) == 1
    assert found[0]["doc_path"] == "/tmp/mydoc.byrd"
    doc = mgr2.recover(found[0])
    assert doc == "/tmp/mydoc.byrd"
    assert len(scene2.all()) == 2
    assert scene2.find_by_name("Crash Box") is not None
    assert not os.path.exists(stale_lock)
    # the recovered state was immediately re-protected
    assert os.path.exists(mgr2.autosave_path)

    # live sessions are never offered
    assert mgr2.find_recoverable() == []


def test_clean_exit_removes_files(tmp_path):
    scene = Scene()
    scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    mgr = AutosaveManager(scene, str(tmp_path))
    mgr.autosave_now()
    mgr.clean_exit()
    assert not os.path.exists(mgr.lock_path)
    assert not os.path.exists(mgr.autosave_path)


def test_stale_lock_without_autosave_is_cleaned(tmp_path):
    d = str(tmp_path)
    with open(os.path.join(d, "session-888888.json"), "w",
              encoding="utf-8") as f:
        json.dump({"pid": 888888, "autosave": os.path.join(d, "gone.byrd")},
                  f)
    mgr = AutosaveManager(Scene(), d)
    assert mgr.find_recoverable() == []
    assert not os.path.exists(os.path.join(d, "session-888888.json"))


def _crashed_session(d, doc_path, saved_before_doc):
    scene = Scene()
    scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    mgr = AutosaveManager(scene, d)
    mgr.autosave_now()
    stale_save = os.path.join(d, "autosave-999999.byrd")
    os.rename(mgr.autosave_path, stale_save)
    mgr.clean_exit()
    with open(os.path.join(d, "session-999999.json"), "w",
              encoding="utf-8") as f:
        json.dump({"pid": 999999, "autosave": stale_save,
                   "doc_path": doc_path}, f)
    with open(doc_path, "wb") as f:
        f.write(b"the document")
    shift = -60 if saved_before_doc else 60
    t = os.path.getmtime(doc_path)
    os.utime(stale_save, (t + shift, t + shift))
    return stale_save


def test_an_autosave_older_than_its_saved_document_is_not_offered(tmp_path):
    """Restored and saved, it put the newer work back to the older state."""
    d = str(tmp_path / "autosave")
    os.makedirs(d)
    stale = _crashed_session(d, str(tmp_path / "doc.byrd"),
                             saved_before_doc=True)
    assert AutosaveManager(Scene(), d).find_recoverable() == []
    assert not os.path.exists(stale)


def test_an_autosave_newer_than_its_document_is_offered(tmp_path):
    d = str(tmp_path / "autosave")
    os.makedirs(d)
    _crashed_session(d, str(tmp_path / "doc.byrd"), saved_before_doc=False)
    assert len(AutosaveManager(Scene(), d).find_recoverable()) == 1


def test_saving_the_document_drops_the_older_autosave(tmp_path):
    scene = Scene()
    scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    mgr = AutosaveManager(scene, str(tmp_path))
    mgr.autosave_now()
    mgr.document_saved(scene.revision)
    assert not os.path.exists(mgr.autosave_path)
    assert mgr.maybe_autosave() is False, "the document holds this already"
