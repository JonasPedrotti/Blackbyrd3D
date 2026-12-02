"""Which vertex arrays each OpenGL context holds.

Vertex arrays are not shared between contexts. Deleting one by number in
the wrong context, or twice, frees a number that context reuses, and an
indexed draw through a freed number reads its indices from address 0: a
hard crash in the driver. So arrays are made and deleted through here,
deletes that would hit a number the context does not hold are refused and
logged with the stack that asked, and a draw through a deleted number is
skipped and logged instead of reaching the driver.

The callers pass their own `GL`, so a test that swaps it for a recorder
records these calls too.
"""

from __future__ import annotations

import traceback

import shiboken6
from PySide6.QtGui import QOpenGLContext

_live: dict[int, set[int]] = {}
_dead: dict[int, set[int]] = {}
_frame_dead: set[int] = set()     # the deleted arrays of the context drawing
_reports = 0
MAX_REPORTS = 30


def context_key() -> int:
    context = QOpenGLContext.currentContext()
    return 0 if context is None else shiboken6.getCppPointer(context)[0]


def reset_context() -> None:
    """A context just made: whatever its address held before is gone."""
    here = context_key()
    _live[here] = set()
    _dead[here] = set()


def gen(gl) -> int:
    vao = int(gl.glGenVertexArrays(1))
    here = context_key()
    _live.setdefault(here, set()).add(vao)
    _dead.setdefault(here, set()).discard(vao)
    return vao


def delete(gl, vao: int, owner: int) -> None:
    """Delete `vao`, made in context `owner`, if that is safe here."""
    if not vao:
        return
    here = context_key()
    held = _live.setdefault(here, set())
    if owner != here:
        report(f"vertex array {vao} deleted in context {here:#x}, "
               f"made in {owner:#x}")
        return
    if vao not in held:
        report(f"vertex array {vao} deleted but not held by "
               f"context {here:#x}")
        return
    held.discard(vao)
    _dead.setdefault(here, set()).add(vao)
    gl.glDeleteVertexArrays(1, [vao])


def begin_frame(widget) -> None:
    """Point `valid` at the context `widget` draws with."""
    global _frame_dead
    here = context_key()
    own = widget.context()
    own_key = 0 if own is None else shiboken6.getCppPointer(own)[0]
    if here != own_key:
        report(f"drawing in context {here:#x}, the pane's is {own_key:#x}")
    _frame_dead = _dead.setdefault(here, set())


def valid(vao: int, what: str = "") -> bool:
    """False, and reported, for an array this context already deleted."""
    if vao not in _frame_dead:
        return True
    if vao not in _dead.get(context_key(), ()):
        return True               # drawn outside a frame begin_frame saw
    report(f"draw skipped: vertex array {vao} ({what}) was deleted "
           f"in context {context_key():#x}")
    return False


def report(message: str) -> None:
    global _reports
    if _reports >= MAX_REPORTS:
        return
    _reports += 1
    from ..utils.crash_log import record_message
    record_message(f"vao_guard: {message}\n"
                   + "".join(traceback.format_stack(limit=14)[:-2]))
