"""Turning the view (F1-F4) or changing the display (F5-F9) in the middle
of a command leaves that command running."""

from __future__ import annotations

import pytest

VIEWS = ("top", "front", "right", "perspective", "wireframe", "ghosted",
         "shaded", "plaster", "plastercolor")


@pytest.fixture
def window(_qapp):
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    w.show()
    yield w
    w.mark_saved()
    w.close()


@pytest.mark.parametrize("view", VIEWS)
def test_a_view_key_keeps_the_command(window, view):
    window.run_command("line")
    running = window.processor.gen
    window.run_command(view)
    assert window.processor.gen is running
    assert window.processor.active.name == "line"
