"""What changed since the version last run, read from the changelog.

CHANGELOG.md at the top of the repository is the one place release notes
are written. A checkout reads it there; a build carries a copy inside the
package, which the build scripts put there.
"""

from __future__ import annotations

import os
import re

from .utils.updates import is_newer, parse_version

_HEADING = re.compile(r"^##\s+v?(\d+(?:\.\d+)*)\b")


def changelog_path() -> str | None:
    """The checkout's own changelog first, so a stale copy left in the
    package by a build never hides the one being written."""
    here = os.path.dirname(os.path.abspath(__file__))
    for path in (os.path.join(os.path.dirname(here), "CHANGELOG.md"),
                 os.path.join(here, "CHANGELOG.md")):
        if os.path.isfile(path):
            return path
    return None


def parse(text: str) -> list[tuple[str, list[str]]]:
    """[(version, [entry, ...])] newest first. An entry is one bullet with
    its continuation lines joined; Unreleased and other headings are left
    out, as is anything that is not a bullet."""
    out = []
    entries = None
    for line in text.splitlines():
        if line.startswith("## "):
            found = _HEADING.match(line)
            entries = [] if found else None
            if found:
                out.append((found.group(1), entries))
            continue
        if entries is None:
            continue
        if line.startswith("- "):
            entries.append(line[2:].strip())
        elif line.startswith("  ") and line.strip() and entries:
            entries[-1] += " " + line.strip()
    return out


def keywords(entry: str) -> str:
    """The bold lead of a changelog bullet, the point in a few words."""
    found = re.match(r"\*\*(.+?)\*\*", entry)
    text = found.group(1) if found else entry.split(". ")[0]
    return text.rstrip(".").strip()


def notes_since(sections, last_seen: str | None, current: str):
    """The sections newer than `last_seen` and no newer than `current`;
    only the current one when `last_seen` is unknown."""
    out = []
    for version, entries in sections:
        if is_newer(version, current) or not entries:
            continue
        if last_seen is None:
            if parse_version(version) == parse_version(current):
                out.append((version, entries))
            continue
        if is_newer(version, last_seen):
            out.append((version, entries))
    return out


def read_sections() -> list[tuple[str, list[str]]]:
    path = changelog_path()
    if path is None:
        return []
    try:
        with open(path, encoding="utf-8") as fh:
            return parse(fh.read())
    except OSError:
        return []


def due(cfg, current: str, sections=None):
    """The notes to show on this launch, and remember that they were.

    A first install has nothing to catch up on. A settings file without a
    remembered version was written by a release from before this existed:
    that user has just updated, so they see this release's notes."""
    seen = cfg.get("last_seen_version", default=None)
    if seen is not None and not is_newer(current, seen):
        return []
    if seen is None and not getattr(cfg, "existed", True):
        cfg.set("last_seen_version", current)
        return []
    notes = notes_since(read_sections() if sections is None else sections,
                        seen, current)
    cfg.set("last_seen_version", current)
    return notes
