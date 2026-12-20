"""Keep native crash traces when a packaged GUI has no terminal, and hand
the last crash to the next start so it can be reported."""

from __future__ import annotations

import atexit
import faulthandler
import os
from pathlib import Path
import re
import sys
import time
import traceback

_stream = None  # faulthandler holds the fd, so keep it open for the process
_failed = False
_previous: str | None = None

CLEAN_EXIT = "clean exit"
_UNCAUGHT = "Uncaught exception:"
_HEADER = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \S+ .*pid=\d+ \S+$",
                     re.MULTILINE)
_FATAL = ("Fatal Python error", "fatal exception", _UNCAUGHT)


def last_session_crash(text: str) -> str | None:
    """The last session in a log, if it ended in a crash: no clean exit,
    and a native fault or an uncaught exception to show for it."""
    text = text.replace("\r\n", "\n")
    starts = [m.start() for m in _HEADER.finditer(text)]
    if not starts:
        return None
    section = text[starts[-1]:].strip()
    lines = section.splitlines()
    if any(line.strip() == CLEAN_EXIT for line in lines):
        return None
    if not any(mark in section for mark in _FATAL):
        return None
    return section


def enable() -> Path | None:
    global _stream, _previous
    if _stream is not None:
        return Path(_stream.name)
    stream = None
    try:
        settings = os.environ.get("BYRD3D_CONFIG")
        directory = (Path(settings).expanduser().resolve().parent if settings
                     else Path.home() / ".blackbyrd3d")
        path = directory / "crash.log"
        directory.mkdir(parents=True, exist_ok=True)
        if path.is_file():
            with path.open("rb") as f:
                f.seek(max(0, path.stat().st_size - 256 * 1024))
                tail = f.read().decode("utf-8", "replace")
            _previous = last_session_crash(tail)
        if path.exists() and path.stat().st_size > 1024 * 1024:
            path.replace(path.with_suffix(".log.1"))
        stream = path.open("a", encoding="utf-8", buffering=1)
        from .. import version_line
        stream.write(f"\n{time.strftime('%Y-%m-%d %H:%M:%S')} "
                     f"{version_line()} pid={os.getpid()} {sys.platform}\n")
        stream.flush()
        faulthandler.enable(file=stream, all_threads=True)
    except (OSError, RuntimeError, ValueError):
        if stream is not None:
            stream.close()
        return None  # diagnostics must never prevent the app from starting
    _stream = stream
    _chain_excepthook()
    atexit.register(_mark_clean_exit)
    return path


def previous_crash() -> str | None:
    """What the last session left in the log when it crashed, else None."""
    return _previous


def _chain_excepthook():
    """Exceptions Qt swallows after printing still land in the log, as
    context for a crash that may follow."""
    original = sys.excepthook

    def hook(kind, value, tb):
        _write("".join(traceback.format_exception(kind, value, tb)))
        original(kind, value, tb)

    sys.excepthook = hook


def record_fatal():
    """The exception that is ending the app, saved as a crash."""
    global _failed
    _failed = True
    _write(_UNCAUGHT + "\n" + traceback.format_exc())


def _mark_clean_exit():
    if not _failed:
        _write(CLEAN_EXIT + "\n")


def _write(text: str):
    if _stream is not None:
        try:
            _stream.write(text)
            _stream.flush()
        except (OSError, ValueError):
            pass


def record_message(text: str):
    """Save a diagnostic line, and print it to stderr as well."""
    print(text, file=sys.stderr)
    _write(f"{time.strftime('%H:%M:%S')} {text}\n")


def record_exception():
    """Save a caught paint failure as well as printing it to stderr."""
    _write(traceback.format_exc())
