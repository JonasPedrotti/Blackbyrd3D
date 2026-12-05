"""Bringing back a session that ended without closing.

The journal holds every command the moment it finishes and every hand
edit within a second, so it knows more than any autosave. Recovery takes
the newest state that is still on disk as it was (the document as saved
or opened, an autosave, or nothing at the start of the session) and
replays what the journal holds after it. Qt-free; the window shows it.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .journal import file_stamp

# what somebody lost if the session ended after it
_WORK = ("cmd", "edit", "import")


@dataclass
class Plan:
    events: list                 # what to replay, the base's load first
    base: str                    # "document", "autosave" or "start"
    base_path: str | None
    base_time: float | None
    commands: int                # changes after the base
    last: str | None             # name of the newest of them
    last_time: float | None
    notes: list = field(default_factory=list)


def read_journal(path: str) -> list[dict]:
    """Every whole line; a crash can leave the last one half written."""
    events = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    events.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return []
    return events


def _unchanged(e: dict) -> bool:
    if "size" not in e or not e.get("path"):
        return False
    now = file_stamp(e["path"])
    return (now.get("size") == e["size"]
            and abs(now.get("mtime", 0.0) - e["mtime"]) < 1e-3)


def _complete(events: list) -> list:
    """Without a command the session was still inside: it never
    finished, so it neither made nor changed anything to keep."""
    for i in range(len(events) - 1, -1, -1):
        ev = events[i]["ev"]
        if ev in ("fin", "edit", "load", "import", "doc", "autosaved",
                  "fp", "session", "ckpt"):
            return events
        if ev == "cmd":
            return events[:i]
    return events


def _mutates(e: dict) -> bool:
    if e["ev"] != "cmd":
        return e["ev"] in _WORK
    from ..commands.base import resolve
    from .replay import SKIP_COMMANDS
    cd = resolve(e["name"])
    return (e["name"] not in SKIP_COMMANDS
            and (cd is None or getattr(cd, "mutates", True)))


def plan(journal_path: str) -> Plan | None:
    """What to replay to come back to where the session ended, or None
    when there is nothing after its newest base, or no base to stand on."""
    events = _complete(read_journal(journal_path))
    if not events or events[0].get("ev") != "session":
        return None
    for i in range(len(events) - 1, -1, -1):
        e = events[i]
        ev = e["ev"]
        if ev in ("doc", "autosaved"):
            if not (e["path"].lower().endswith(".byrd") and _unchanged(e)):
                continue
            # a .byrd keeps its object ids, so the lines after it name
            # the same objects without a map
            head = [events[0], {"ev": "load", "path": e["path"], "made": []}]
            base = "document" if ev == "doc" else "autosave"
            return _planned(head, events[i + 1:], base, e)
        if ev == "load":
            if _unchanged(e):
                return _planned([events[0]], events[i:], "document", e)
            return None          # what came before it cannot be rebuilt
        if ev == "import" and not _unchanged(e):
            return None          # replaying it would bring in another file
        if ev == "session" and i == 0:
            return _planned([], events, "start", None)
    return None


def _planned(head, tail, base, e) -> Plan | None:
    work = [x for x in tail if _mutates(x)]
    if not work:
        return None
    last = work[-1]
    return Plan(events=head + tail, base=base,
                base_path=e["path"] if e else None,
                base_time=e.get("mtime") if e else None,
                commands=len(work),
                last=last.get("name") if last["ev"] == "cmd" else None,
                last_time=last.get("t"))


def replay(p: Plan, progress=None):
    """The replayed scene, and what did not match the recording. Raises
    ReplayError when the replay cannot follow the recording at all."""
    from .replay import Replayer
    r = Replayer(p.events)
    i, n = 0, len(p.events)
    while i < n:
        if progress is not None:
            progress(i / n)
        i = r.step(i)
    if r.proc.busy:
        r.proc.cancel()
    return r.scene, r.verify()
