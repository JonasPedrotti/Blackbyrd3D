"""A print waits on the hidden-line worker without freezing its card.

Working out the hidden lines of a detail ran in a helper process while the
window waited on it with nothing moving: the loading card froze, Windows
drew it as a black frame and a click on it said the app had stopped. The
wait now ticks the card, Cancel can stop it there, and a repaint that asks
for hidden lines while the worker is busy works them out on its own.
"""

from __future__ import annotations

import pytest

from blackbyrd3d.core import geometry, hlr


def _box():
    return geometry.make_box((0, 0, 0), 10, 10, 10)


def _ask():
    return hlr.hlr_project_safe([_box()], (0, 0, 0), (1, 1, 1), (1, -1, 0))


@pytest.fixture(autouse=True)
def worker():
    """Only the helper process is waited on; without one there is no wait."""
    if not hlr._worker._ensure():
        pytest.skip("no hidden-line worker to wait on here")


def test_the_wait_ticks():
    ticks = []
    with hlr.while_waiting(lambda: ticks.append(1)):
        res = _ask()
    assert res["visible"]
    assert ticks


class Stop(Exception):
    pass


def test_a_tick_that_stops_drops_the_worker_and_the_next_ask_works():
    def stop():
        raise Stop

    with pytest.raises(Stop):
        with hlr.while_waiting(stop):
            _ask()
    assert hlr._worker.proc is None
    assert not hlr._worker.busy
    assert _ask()["visible"]


def test_an_ask_while_the_worker_is_busy_is_answered_in_process():
    nested = []

    def tick():
        if not nested:
            nested.append(_ask())

    with hlr.while_waiting(tick):
        outer = _ask()
    assert nested and nested[0]["visible"]
    assert outer["visible"]
