"""Telling a tap of Ctrl from Ctrl being used for something else, and when
Ctrl and Shift are held together."""

from __future__ import annotations

import time

from PySide6.QtCore import QEvent, QObject, Qt

# Longer than this and Ctrl was being held, whether or not anything came of it.
TAP_SECONDS = 0.35

_KEY_DOWN = (QEvent.Type.KeyPress, QEvent.Type.ShortcutOverride)
_INTERRUPTS = (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick,
               QEvent.Type.Wheel, QEvent.Type.WindowDeactivate)
_WATCHED = frozenset((*_KEY_DOWN, *_INTERRUPTS, QEvent.Type.KeyRelease))

_OTHER_MODIFIERS = (Qt.KeyboardModifier.ShiftModifier
                    | Qt.KeyboardModifier.AltModifier
                    | Qt.KeyboardModifier.MetaModifier)
_CHORD = {Qt.Key.Key_Control: Qt.KeyboardModifier.ControlModifier,
          Qt.Key.Key_Shift: Qt.KeyboardModifier.ShiftModifier}


class CtrlTap(QObject):
    """Calls `on_tap` when Ctrl goes down and up with nothing in between.

    Installed on the application, not a widget. While a command runs the
    keyboard usually belongs to the command line, so a viewport would never
    hear the key. Nothing is consumed: Ctrl+Z and Ctrl+click carry on as
    they always did, and all this does is notice that they were not a tap.

    ShortcutOverride counts as a key going down because a key that fires a
    shortcut never arrives as a KeyPress, and Ctrl+S would read as a tap.

    `on_chord` hears True when Ctrl and Shift are both down, False after.
    """

    def __init__(self, on_tap, parent=None, on_chord=None):
        super().__init__(parent)
        self._on_tap = on_tap
        self._on_chord = on_chord
        self._chord = False
        self._pressed_at = None

    def eventFilter(self, obj, ev):
        kind = ev.type()
        if kind not in _WATCHED:
            return False
        self._follow_chord(kind, ev)
        if kind in _INTERRUPTS:
            self._pressed_at = None
        elif ev.isAutoRepeat():              # Windows repeats a held Ctrl
            pass
        elif ev.key() != Qt.Key.Key_Control:
            if kind != QEvent.Type.KeyRelease:
                self._pressed_at = None
        elif kind != QEvent.Type.KeyRelease:
            self._pressed_at = (None if ev.modifiers() & _OTHER_MODIFIERS
                                else time.monotonic())
        elif self._pressed_at is not None:
            held = time.monotonic() - self._pressed_at
            self._pressed_at = None
            if held < TAP_SECONDS:
                self._on_tap()
        return False

    def _follow_chord(self, kind, ev):
        if self._on_chord is None:
            return
        if kind == QEvent.Type.WindowDeactivate:
            chord = False
        elif kind in _INTERRUPTS or ev.key() not in _CHORD:
            return
        else:
            # whether the key's own modifier is in there already differs
            # from one system to the next
            own, held = _CHORD[ev.key()], ev.modifiers()
            held = (held & ~own if kind == QEvent.Type.KeyRelease
                    else held | own)
            chord = all(held & m for m in _CHORD.values())
        if chord != self._chord:
            self._chord = chord
            self._on_chord(chord)
