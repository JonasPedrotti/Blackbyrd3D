"""Keeping Python's cycle collector off a drawing.

A plan of sixteen thousand curves holds some eight hundred thousand Python
objects, and every full pass of the collector walked all of them for
nothing, a fifth of a second at a time, as a jolt in a move or a pan."""

import gc
from contextlib import contextmanager


def settle():
    """Clear what an open left behind and set the rest aside: the collector
    then only looks at what was made since."""
    gc.unfreeze()
    gc.collect()
    gc.freeze()


def release():
    """Hand what was set aside back to the collector, as a drawing goes."""
    gc.unfreeze()


@contextmanager
def held():
    """No pass of the collector while thousands of objects are made at
    once, and what was made set aside with the rest after: moving a plan
    set off three full passes one after another."""
    was = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        gc.freeze()
        if was:
            gc.enable()


SWEEP_MS = 500


def sweep():
    """One pass of the collector if enough was made since the last. Python
    still picks how deep it goes, so a big drawing is not walked in full
    each time."""
    if gc.get_count()[0] <= gc.get_threshold()[0]:
        return
    gc.enable()
    try:
        for _ in range(3):
            set()       # sets a pass off; an empty list may be a reused one
    finally:
        gc.disable()


def sweep_between_events(app):
    """From here on the collector only runs from a timer in the event loop.

    Left to itself it runs wherever an object happens to be made: in the
    middle of Qt working on a window nobody holds any more, or in a
    background thread. Freeing a widget there breaks the heap.
    """
    from PySide6.QtCore import QTimer
    gc.disable()
    timer = QTimer(app)
    timer.setInterval(SWEEP_MS)
    timer.timeout.connect(sweep)
    timer.start()
    return timer
