"""Autosave and crash recovery.

Every running session owns a lockfile (with its pid) and an autosave slot.
A clean exit removes both. On startup, lockfiles whose pid is dead identify
crashed sessions; their autosaves are offered for recovery.
"""

from __future__ import annotations

import json
import os
import time

AUTOSAVE_DIR = os.path.join(
    os.environ.get("XDG_DATA_HOME",
                   os.path.expanduser("~/.local/share")),
    "blackbyrd3d", "autosave")

DEFAULT_INTERVAL_SEC = 300


if os.name == "nt":
    def _pid_alive(pid: int) -> bool:
        # os.kill(pid, 0) is NOT a liveness probe on Windows — signal 0 is
        # CTRL_C_EVENT, which actually interrupts console process groups.
        import ctypes
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        ERROR_ACCESS_DENIED = 5
        k32 = ctypes.windll.kernel32
        handle = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION,
                                 False, pid)
        if handle:
            k32.CloseHandle(handle)
            return True
        return k32.GetLastError() == ERROR_ACCESS_DENIED
else:
    def _pid_alive(pid: int) -> bool:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        return True


class AutosaveManager:
    """Owns this session's autosave slot. Qt-free; the window drives it."""

    def __init__(self, scene, directory: str = AUTOSAVE_DIR):
        self.scene = scene
        self.dir = directory
        os.makedirs(self.dir, exist_ok=True)
        self.pid = os.getpid()
        self.lock_path = os.path.join(self.dir, f"session-{self.pid}.json")
        self.autosave_path = os.path.join(self.dir,
                                          f"autosave-{self.pid}.byrd")
        self._last_saved_revision = -1
        self.doc_path: str | None = None
        self.journal_path: str | None = None
        self._write_lock()

    # -- session lock --

    def _write_lock(self):
        data = {"pid": self.pid, "started": time.time(),
                "autosave": self.autosave_path, "doc_path": self.doc_path,
                "journal": self.journal_path}
        tmp = self.lock_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, self.lock_path)

    def set_journal(self, path: str | None):
        """The session journal, which recovery replays past the autosave."""
        self.journal_path = path
        self._write_lock()

    def set_doc_path(self, path: str | None):
        self.doc_path = path
        self._write_lock()

    # -- saving --

    def maybe_autosave(self) -> bool:
        """Autosave if the scene changed since the last autosave."""
        if self.scene.revision == self._last_saved_revision:
            return False
        return self.autosave_now()

    def autosave_now(self) -> bool:
        from ..fileio import native
        tmp = self.autosave_path + ".tmp"
        try:
            # without what is on screen: with it, a drawing of forty
            # thousand objects held the window still for half a minute
            native.save_scene(self.scene, tmp, display_meshes=False)
            os.replace(tmp, self.autosave_path)
        except Exception:                                     # noqa: BLE001
            try:
                os.unlink(tmp)
            except OSError:
                pass
            return False
        self._last_saved_revision = self.scene.revision
        return True

    def document_saved(self, revision: int):
        """The document itself now holds this revision. An autosave from
        before it is older than the file, and offered after a crash it
        would be restored, and saved, over the newer work."""
        self._last_saved_revision = revision
        try:
            os.unlink(self.autosave_path)
        except OSError:
            pass

    def clean_exit(self):
        for p in (self.autosave_path, self.lock_path):
            try:
                os.unlink(p)
            except OSError:
                pass

    # -- recovery --

    def find_recoverable(self) -> list[dict]:
        """Stale sessions (dead pid + autosave file), newest first."""
        out = []
        try:
            names = os.listdir(self.dir)
        except OSError:
            return out
        for name in names:
            if not (name.startswith("session-") and name.endswith(".json")):
                continue
            path = os.path.join(self.dir, name)
            try:
                with open(path, encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                continue
            pid = int(data.get("pid", -1))
            if pid == self.pid or _pid_alive(pid):
                continue
            autosave = data.get("autosave", "")
            has_autosave = bool(autosave) and os.path.exists(autosave)
            journal = data.get("journal")
            has_journal = bool(journal) and os.path.exists(journal)
            if not (has_autosave or has_journal):
                # crashed before leaving anything behind: just the lock
                try:
                    os.unlink(path)
                except OSError:
                    pass
                continue
            data["lock_path"] = path
            data["mtime"] = max(os.path.getmtime(p) for p, ok in
                                ((autosave, has_autosave),
                                 (journal, has_journal)) if ok)
            doc = data.get("doc_path")
            if not has_journal and doc and os.path.exists(doc) and (
                    os.path.getmtime(doc) >= data["mtime"]):
                # saved after it: the document has all of it and more.
                # With a journal, recovery reads what came after instead.
                self.discard(data)
                continue
            out.append(data)
        out.sort(key=lambda d: -d["mtime"])
        return out

    def recover(self, entry: dict) -> str | None:
        """Load a stale autosave into the scene. Returns the original doc
        path (may be None for unsaved documents)."""
        from ..fileio import native
        native.load_scene(self.scene, entry["autosave"])
        return self.adopt(entry, self.scene.revision)

    def adopt(self, entry: dict, revision: int):
        """Take a recovered autosave over as this session's own, once the
        scene holds it: moved, not written again, which for a big scan
        would hold the window up a second time."""
        try:
            os.replace(entry["autosave"], self.autosave_path)
            self._last_saved_revision = revision
        except OSError:
            self._last_saved_revision = -1
        try:
            os.unlink(entry["lock_path"])
        except OSError:
            pass
        return entry.get("doc_path")

    @staticmethod
    def discard(entry: dict):
        for key in ("lock_path", "autosave"):
            try:
                os.unlink(entry.get(key, ""))
            except OSError:
                pass

    # -- the restart handoff --
    # A scale restart copies unsaved work here, with a note of the document
    # it belongs to, and the next session opens it under that name.
    # clean_exit removes only the pid-named slots and no session lock is
    # written, so neither clean exits nor crash recovery touch it; one that
    # no session took up is offered back by itself (offer_handoff).

    @property
    def handoff_path(self) -> str:
        return os.path.join(self.dir, "restart-handoff.byrd")

    def hand_over(self, doc_path: str | None) -> str:
        """Copy the scene out for the next session. Raises if it cannot."""
        from ..fileio import native
        tmp = self.handoff_path + ".tmp"
        try:
            native.save_scene(self.scene, tmp)
            with open(self.handoff_path + ".json", "w",
                      encoding="utf-8") as f:
                json.dump({"doc_path": doc_path}, f)
            os.replace(tmp, self.handoff_path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        return self.handoff_path

    def waiting_handoff(self) -> dict | None:
        """The handoff in this folder, if any: its path, the document it
        belongs to (None if never saved) and when it was written."""
        if not os.path.exists(self.handoff_path):
            return None
        try:
            with open(self.handoff_path + ".json", encoding="utf-8") as f:
                doc_path = json.load(f).get("doc_path")
        except (OSError, ValueError, AttributeError):
            doc_path = None
        return {"path": self.handoff_path, "doc_path": doc_path,
                "mtime": os.path.getmtime(self.handoff_path)}

    def discard_handoff(self):
        for p in (self.handoff_path, self.handoff_path + ".json"):
            try:
                os.unlink(p)
            except OSError:
                pass
