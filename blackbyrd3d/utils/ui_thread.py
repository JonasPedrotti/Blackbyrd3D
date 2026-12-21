"""Results of background work, handed back to the window that asked."""

from __future__ import annotations

import weakref

import shiboken6
from PySide6.QtCore import QObject, Signal, Slot


class _Relay(QObject):
    _landed = Signal(object)

    def __init__(self):
        super().__init__()
        self._landed.connect(self._run)

    def post(self, call):
        self._landed.emit(call)

    @Slot(object)
    def _run(self, call):
        call()


_relay = None


def poster(owner):
    """A function any thread may call: `post(fn)` runs `fn(owner)` on the
    interface thread, or not at all once `owner` is gone.

    A thread must not emit a signal of a window itself: the window can be
    deleted during the emit, and that crashes the program. Ask for the
    poster on the interface thread, before the work starts."""
    global _relay
    if _relay is None:
        _relay = _Relay()
    relay, held = _relay, weakref.ref(owner)

    def deliver(fn):
        there = held()
        if there is not None and (not isinstance(there, QObject)
                                  or shiboken6.isValid(there)):
            fn(there)

    return lambda fn: relay.post(lambda: deliver(fn))
