"""A session killed in the Task Manager loses nothing.

The journal holds every command as it finishes, so the next start
replays it past the newest state still on disk: the document as last
saved, an autosave, or an empty drawing. What it offers says how much
that is; what it brings back is unsaved, under the document's name.
"""

from __future__ import annotations

import json
import os

import pytest
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core import recovery
from blackbyrd3d.fileio import native
from blackbyrd3d.ui import recovery_prompt


@pytest.fixture
def dirs(tmp_path, monkeypatch):
    monkeypatch.setenv("BYRD3D_JOURNAL_DIR", str(tmp_path / "journals"))
    monkeypatch.setenv("BYRD3D_AUTOSAVE_DIR", str(tmp_path / "autosave"))
    monkeypatch.delenv("BYRD3D_NO_RECOVER", raising=False)
    return tmp_path


_pids = iter(range(700001, 800000))


def _window():
    """A window as its own process would have it: every session of the
    app has its own pid, and so its own lock and autosave."""
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    QApplication.processEvents()
    mgr = w.autosave
    os.unlink(mgr.lock_path)
    mgr.pid = next(_pids)
    mgr.lock_path = os.path.join(mgr.dir, f"session-{mgr.pid}.json")
    mgr.autosave_path = os.path.join(mgr.dir, f"autosave-{mgr.pid}.byrd")
    mgr._write_lock()
    return w


def _box(w, x=0):
    w.processor.run(f"box {x},0,0 {x + 10},10,0 10")
    assert not w.processor.busy


def _save(w, path):
    native.save_scene(w.scene, path)
    w.ctx.current_path = path
    w.mark_saved()


def _killed(w, pid=999999):
    """As the Task Manager leaves it: the lock of a process that is gone,
    nothing closed, nothing cleaned."""
    lock = w.autosave.lock_path
    with open(lock, encoding="utf-8") as f:
        data = json.load(f)
    data["pid"] = pid
    with open(os.path.join(os.path.dirname(lock), f"session-{pid}.json"),
              "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.unlink(lock)
    w.journal._f.flush()


def _close(w):
    w.mark_saved()
    w.close()


def _answer(monkeypatch, answer):
    asked = []

    def ask(parent, heading, body):
        asked.append(body)
        return answer
    monkeypatch.setattr(recovery_prompt, "ask_restore", ask)
    return asked


def test_work_never_saved_comes_back(dirs, monkeypatch):
    a = _window()
    _box(a)
    _killed(a)
    b = _window()
    try:
        asked = _answer(monkeypatch, recovery_prompt.RESTORE)
        b.offer_recovery()
        assert len(asked) == 1 and "1 change(s)" in asked[0]
        assert "Box" in asked[0]
        assert [o.kind for o in b.scene.all()] == ["solid"]
        assert b.dirty
        assert b.ctx.current_path is None
        assert b.autosave.find_recoverable() == []
    finally:
        _close(b)
        _close(a)


def test_what_came_after_the_save_comes_back_onto_the_document(
        dirs, monkeypatch):
    doc = str(dirs / "doc.byrd")
    a = _window()
    _box(a)
    _save(a, doc)
    _box(a, 20)
    _box(a, 40)
    _killed(a)
    b = _window()
    try:
        asked = _answer(monkeypatch, recovery_prompt.RESTORE)
        b.offer_recovery()
        assert "2 change(s) to doc.byrd" in asked[0]
        assert len(b.scene.all()) == 3
        assert sorted(round(o.bbox()[0][0]) for o in b.scene.all()) \
            == [0, 20, 40]
        assert b.ctx.current_path == doc
        assert b.dirty, "the restored work is not in the document yet"
        assert b.windowTitle().startswith("doc.byrd*")
    finally:
        _close(b)
        _close(a)


def test_nothing_after_the_save_asks_nothing(dirs, monkeypatch):
    a = _window()
    _box(a)
    _save(a, str(dirs / "doc.byrd"))
    _killed(a)
    b = _window()
    try:
        asked = _answer(monkeypatch, recovery_prompt.RESTORE)
        b.offer_recovery()
        assert asked == []
        assert b.autosave.find_recoverable() == []
    finally:
        _close(b)
        _close(a)


def test_a_document_changed_since_is_not_built_on(dirs, monkeypatch):
    """Another session saved over it: the lines after the save would
    land on a drawing they were never made on. The journal goes back to
    the start instead, which it can rebuild entirely."""
    doc = str(dirs / "doc.byrd")
    a = _window()
    _box(a)
    _save(a, doc)
    _box(a, 20)
    _killed(a)
    with open(doc, "ab") as f:
        f.write(b" ")
    plan = recovery.plan(a.journal.path)
    assert plan.base == "start"
    scene, problems = recovery.replay(plan)
    assert problems == []
    assert len(scene.all()) == 2
    _close(a)


def test_closed_with_the_cross_it_is_offered_again(dirs, monkeypatch):
    a = _window()
    _box(a)
    _killed(a)
    b = _window()
    try:
        _answer(monkeypatch, recovery_prompt.LATER)
        b.offer_recovery()
        assert b.scene.all() == []
        assert len(b.autosave.find_recoverable()) == 1
        _answer(monkeypatch, recovery_prompt.DISCARD)
        b.offer_recovery()
        assert b.autosave.find_recoverable() == []
    finally:
        _close(b)
        _close(a)


def test_discard_is_not_asked_again_for_an_older_session(dirs, monkeypatch):
    a = _window()
    _box(a)
    _killed(a, pid=999998)
    b = _window()
    _box(b, x=20)
    _killed(b, pid=999999)
    c = _window()
    try:
        asked = _answer(monkeypatch, recovery_prompt.DISCARD)
        c.offer_recovery()
        assert len(asked) == 1
        assert c.autosave.find_recoverable() == []
        c.offer_recovery()
        assert len(asked) == 1
    finally:
        _close(c)
        _close(b)
        _close(a)


def test_a_restored_session_can_itself_be_restored(dirs, monkeypatch):
    """The restored drawing is the new session's base, so a second crash
    before any save still loses nothing."""
    a = _window()
    _box(a)
    _killed(a)
    b = _window()
    _answer(monkeypatch, recovery_prompt.RESTORE)
    b.offer_recovery()
    _box(b, 20)
    _killed(b)
    c = _window()
    try:
        asked = _answer(monkeypatch, recovery_prompt.RESTORE)
        c.offer_recovery()
        assert "1 change(s)" in asked[0]
        assert len(c.scene.all()) == 2
    finally:
        _close(c)
        _close(b)
        _close(a)


def test_a_command_cut_off_midway_is_left_out(dirs, monkeypatch):
    a = _window()
    _box(a)
    a.processor.run("line")
    a.processor.provide((0.0, 0.0, 0.0))
    _killed(a)
    plan = recovery.plan(a.journal.path)
    assert plan.commands == 1
    scene, problems = recovery.replay(plan)
    assert len(scene.all()) == 1
    a.processor.cancel()
    _close(a)
