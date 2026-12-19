"""Mirror opens on Copy=Yes. Turned off, it stays off for the rest of the
session; a new session opens on Yes again."""

from __future__ import annotations

import pytest

import blackbyrd3d.commands  # noqa: F401  registers all commands
from blackbyrd3d.commands.base import CommandContext, CommandProcessor
from blackbyrd3d.core import geometry as g
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager


def _session():
    scene = Scene()
    selection = SelectionManager(scene)
    history = History(scene)
    proc = CommandProcessor(CommandContext(scene, selection, history))
    return scene, history, proc


def _mirror(scene, proc, obj, *typed):
    proc.run("mirror")
    proc.click_object(obj.id)
    proc.finish_selection()
    for text in typed:
        proc.provide_text(text)
    proc.provide_text("0,0,0")
    proc.provide_text("0,10,0")
    assert not proc.busy


def test_copy_is_on_to_begin_with():
    scene, _history, proc = _session()
    line = scene.add(g.make_line((1, 0, 0), (2, 0, 0)))
    _mirror(scene, proc, line)
    assert len(scene.all()) == 2


def test_turned_off_it_stays_off_until_the_session_ends():
    scene, _history, proc = _session()
    line = scene.add(g.make_line((1, 0, 0), (2, 0, 0)))
    _mirror(scene, proc, line, "copy")
    assert len(scene.all()) == 1

    _mirror(scene, proc, line)
    assert len(scene.all()) == 1, "the next mirror opens on Copy=No"

    scene, _history, proc = _session()
    line = scene.add(g.make_line((1, 0, 0), (2, 0, 0)))
    _mirror(scene, proc, line)
    assert len(scene.all()) == 2, "a new session opens on Copy=Yes again"


def test_a_cancelled_mirror_still_remembers_the_choice():
    scene, _history, proc = _session()
    line = scene.add(g.make_line((1, 0, 0), (2, 0, 0)))
    proc.run("mirror")
    proc.click_object(line.id)
    proc.finish_selection()
    proc.provide_text("copy")
    proc.cancel()
    _mirror(scene, proc, line)
    assert len(scene.all()) == 1


def test_a_replay_opens_on_what_the_session_held(tmp_path):
    from blackbyrd3d.core.journal import SessionJournal
    from blackbyrd3d.core.replay import Replayer, load_events

    scene, history, proc = _session()
    journal = SessionJournal(str(tmp_path / "session.jsonl"))
    journal.attach(proc, scene, history)
    line = scene.add(g.make_line((1, 0, 0), (2, 0, 0)))
    _mirror(scene, proc, line, "copy")
    _mirror(scene, proc, line)
    assert len(scene.all()) == 1
    journal.close()

    r = Replayer(load_events(journal.path))
    r.run()
    assert len(r.scene.all()) == 1
    lo, hi = g.bbox(r.scene.all()[0].shape)
    assert (lo[0], hi[0]) == pytest.approx((1.0, 2.0))
