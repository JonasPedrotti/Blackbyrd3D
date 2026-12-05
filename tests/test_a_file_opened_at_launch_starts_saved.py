"""A file opened at launch starts saved, like one opened from File → Open.

Double-clicking a .byrd, `byrd3d file.byrd` and a scale restart all hand
the document over on the command line. That path used to leave the window
dirty, so closing a document nobody had touched asked to save it. A restart
handoff is the one exception: its work really is unsaved, so it stays dirty.
And a handoff no session took up (the restart never got going) is offered
back at the next launch rather than left in the autosave folder.
"""

import pytest

from blackbyrd3d import app as app_mod
from blackbyrd3d.ui import recovery_prompt
from blackbyrd3d.core import geometry as g
from blackbyrd3d.fileio import native


@pytest.fixture
def window(monkeypatch):
    monkeypatch.delenv("BYRD3D_NO_RECOVER", raising=False)
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    yield w
    w.autosave.discard_handoff()
    w.mark_saved()
    w.close()


def _saved_box(window, path):
    window.scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    native.save_scene(window.scene, path)
    window.scene.clear()
    window.mark_saved()
    return path


def _handed_over(window, doc_path):
    """What restart_app leaves behind: one box, handed over."""
    window.scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    path = window.autosave.hand_over(doc_path)
    window.scene.clear()
    window.mark_saved()
    return path


def test_a_file_opened_at_launch_is_not_marked_unsaved(window, tmp_path):
    path = _saved_box(window, str(tmp_path / "doc.byrd"))
    app_mod._open_launch_args(window, [path])
    assert len(window.scene.all()) == 1
    assert window.ctx.current_path == path
    assert not window.dirty, "nothing changed since it was opened"


def test_a_restart_handoff_comes_back_unsaved_under_its_old_name(
        window, tmp_path):
    origin = str(tmp_path / "doc.byrd")
    handoff = _handed_over(window, origin)
    app_mod._open_launch_args(window, [handoff])
    assert len(window.scene.all()) == 1
    assert window.ctx.current_path == origin
    assert window.dirty, "the handed-over work was never saved"
    assert window.autosave.waiting_handoff() is None, "spent on arrival"


def _answer(monkeypatch, answer):
    asked = []

    def ask(parent, heading, body):
        asked.append(body)
        return answer
    monkeypatch.setattr(recovery_prompt, "ask_restore", ask)
    return asked


def test_a_handoff_left_behind_is_offered_back(window, tmp_path, monkeypatch):
    origin = str(tmp_path / "doc.byrd")
    _handed_over(window, origin)
    asked = _answer(monkeypatch, recovery_prompt.RESTORE)
    window.offer_handoff()
    assert len(asked) == 1 and "doc.byrd" in asked[0]
    assert len(window.scene.all()) == 1
    assert window.ctx.current_path == origin
    assert window.dirty
    assert window.autosave.waiting_handoff() is None


def test_a_declined_handoff_is_thrown_away(window, tmp_path, monkeypatch):
    _handed_over(window, str(tmp_path / "doc.byrd"))
    _answer(monkeypatch, recovery_prompt.DISCARD)
    window.offer_handoff()
    assert window.scene.all() == []
    assert window.autosave.waiting_handoff() is None, "asked once, not again"


def test_a_restart_that_took_its_handoff_leaves_nothing_to_offer(
        window, tmp_path, monkeypatch):
    handoff = _handed_over(window, str(tmp_path / "doc.byrd"))
    app_mod._open_launch_args(window, [handoff])
    asked = _answer(monkeypatch, recovery_prompt.RESTORE)
    window.offer_handoff()
    assert asked == []


def test_a_handoff_closed_with_the_cross_is_kept_for_later(
        window, tmp_path, monkeypatch):
    _handed_over(window, str(tmp_path / "doc.byrd"))
    _answer(monkeypatch, recovery_prompt.LATER)
    window.offer_handoff()
    assert window.scene.all() == []
    assert window.autosave.waiting_handoff() is not None


def _crashed(window, tmp_path):
    """A dead session's autosave of one box, newer than its document."""
    import json
    import os
    doc = str(tmp_path / "doc.byrd")
    with open(doc, "wb") as f:
        f.write(b"older")
    window.scene.add(g.make_box((0, 0, 0), 1, 1, 1))
    autosave = os.path.join(window.autosave.dir, "autosave-999999.byrd")
    native.save_scene(window.scene, autosave)
    window.scene.clear()
    window.mark_saved()
    t = os.path.getmtime(doc) + 60
    os.utime(autosave, (t, t))
    with open(os.path.join(window.autosave.dir, "session-999999.json"), "w",
              encoding="utf-8") as f:
        json.dump({"pid": 999999, "autosave": autosave, "doc_path": doc}, f)
    return doc


def test_a_crashed_session_is_restored_unsaved(window, tmp_path, monkeypatch):
    doc = _crashed(window, tmp_path)
    asked = _answer(monkeypatch, recovery_prompt.RESTORE)
    window.offer_recovery()
    assert len(asked) == 1 and "doc.byrd" in asked[0]
    assert len(window.scene.all()) == 1
    assert window.ctx.current_path == doc
    assert window.dirty, "the restored work is not in the document yet"
    assert window.windowTitle().startswith("doc.byrd*")
    assert window.autosave.find_recoverable() == []


def test_a_crashed_session_closed_with_the_cross_is_kept(window, tmp_path,
                                                         monkeypatch):
    _crashed(window, tmp_path)
    _answer(monkeypatch, recovery_prompt.LATER)
    window.offer_recovery()
    assert window.scene.all() == []
    assert len(window.autosave.find_recoverable()) == 1
    for entry in window.autosave.find_recoverable():
        window.autosave.discard(entry)


def test_a_file_opened_at_launch_is_one_journal_event(tmp_path, monkeypatch):
    """Not every object it holds as an edit: a 224 MB drawing double-
    clicked open wrote a 304 MB journal."""
    import json
    from PySide6.QtWidgets import QApplication
    from blackbyrd3d.app import MainWindow
    monkeypatch.setenv("BYRD3D_JOURNAL_DIR", str(tmp_path / "journals"))
    win = MainWindow()
    try:
        path = _saved_box(win, str(tmp_path / "doc.byrd"))
        app_mod._open_launch_args(win, [path])
        QApplication.processEvents()
        win.journal.flush()
        with open(win.journal.path, encoding="utf-8") as f:
            events = [json.loads(line) for line in f]
        assert [e["ev"] for e in events if e["ev"] in ("load", "edit")] \
            == ["load"]
    finally:
        win.mark_saved()
        win.close()
