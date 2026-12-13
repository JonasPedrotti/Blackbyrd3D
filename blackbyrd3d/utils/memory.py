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
