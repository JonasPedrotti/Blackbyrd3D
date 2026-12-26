"""A thread that emitted a signal of a window being deleted crashed the
program: a mesh finishing just as its viewport went."""

import threading

import shiboken6
from PySide6.QtWidgets import QWidget

from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager
from blackbyrd3d.ui.viewport import Viewport
from blackbyrd3d.utils.ui_thread import poster


def _in_a_thread(fn):
    thread = threading.Thread(target=fn)
    thread.start()
    thread.join()


def test_a_result_lands_on_the_interface_thread(_qapp):
    widget, got = QWidget(), []
    post = poster(widget)
    _in_a_thread(lambda: post(
        lambda w: got.append((w, threading.current_thread()))))
    assert not got
    _qapp.processEvents()
    assert got == [(widget, threading.main_thread())]


def test_a_result_for_a_deleted_window_is_dropped(_qapp):
    before, after, got = QWidget(), QWidget(), []
    post_before, post_after = poster(before), poster(after)
    shiboken6.delete(before)
    _in_a_thread(lambda: post_before(got.append))
    _in_a_thread(lambda: post_after(got.append))
    shiboken6.delete(after)
    _qapp.processEvents()
    assert not got


def test_a_viewport_goes_while_its_mesh_is_made(_qapp, monkeypatch):
    scene = Scene()
    view = Viewport(scene, SelectionManager(scene))
    jobs = []
    monkeypatch.setattr(view, "_worker_pool", lambda: type(
        "Pool", (), {"submit": staticmethod(jobs.append)}))
    obj = scene.add(g.make_compound(
        [g.make_box((3.0 * i, 0, 0), 2, 2, 2) for i in range(8)]))
    assert view._schedule_tess(obj)
    shiboken6.delete(view)
    _in_a_thread(jobs[0])
    _qapp.processEvents()
    assert obj.mesh_ready
