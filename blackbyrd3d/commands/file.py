"""File commands: save, open, import, export, new.

Each opens the window's file chooser by default and keeps its typed path
request when run with ``--headless`` or through the API.
"""

import os
import uuid
from contextlib import contextmanager

from .. import fileio
from ..fileio.mesh_quality import MESH_EXTS, meshes_kept
from .base import FileReq, OptionReq, SelectReq, command, has_text_editor


def _expand(path: str) -> str:
    return os.path.abspath(os.path.expanduser(path.strip()))


def _thumbnail(ctx, only_ids=None) -> bytes | None:
    """The active view as it is when saved, embedded in the .byrd as its
    preview, as Rhino keeps one in a .3dm: the welcome screen shows it.

    An export of a few objects shows only those, unpicked. The view is
    drawn that way off screen for the picture alone, so the window never
    shows it."""
    vp = ctx.viewport
    if vp is None or not vp.isVisible():
        return None
    try:
        from PySide6.QtCore import QBuffer, Qt
        with _showing_only(vp, only_ids):
            img = vp.grabFramebuffer()
        img = img.scaled(512, 512, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
        buf = QBuffer()
        buf.open(QBuffer.OpenModeFlag.WriteOnly)
        img.save(buf, "PNG")
        return bytes(buf.data())
    except Exception:                                  # noqa: BLE001
        return None


@contextmanager
def _showing_only(vp, only_ids):
    if not only_ids:
        yield
        return
    from ..core.selection import SelectionManager
    scene, selection = vp.scene, vp.selection
    before = scene.showing_only
    scene.showing_only = frozenset(
        o.id for o in scene.visible_objects() if o.id in set(only_ids))
    vp.selection = SelectionManager(scene)
    try:
        yield
    finally:
        scene.showing_only = before
        vp.selection = selection
        vp.update()


@command("save", mutates=False)
def cmd_save(ctx):
    """Save the model as .byrd, or to another format by its extension (e.g.
    .3dm)."""
    default = getattr(ctx, "current_path", None) or "~/untitled.byrd"
    path = yield FileReq("Save as (.byrd or .3dm path)", default=default,
                         save=True, title="Save model",
                         filters=fileio.export_filter())
    path = _expand(path)
    # Only a name with no writable extension gets the native one: typed
    # "out.3dm" used to become out.3dm.byrd, so saving to Rhino needed
    # the menus (#5).
    if os.path.splitext(path)[1].lower() not in fileio.EXPORT_EXTS:
        path += ".byrd"
    window = ctx.window
    live = window is not None and not getattr(
        getattr(window, "processor", None), "headless", True)
    try:
        if live:
            window._export_showing_progress(path, thumbnail=_thumbnail(ctx))
        else:
            fileio.export_file(ctx.scene, path, thumbnail=_thumbnail(ctx))
    except fileio.Cancelled:
        ctx.echo("Save cancelled.")
        return
    ctx.current_path = path
    if ctx.window is not None:
        ctx.window.mark_saved()
    ctx.echo(f"Saved {len(ctx.scene.all())} object(s) to {path}")


@command("open", mutates=True, checked=False)
def cmd_open(ctx):
    """Open a model, replacing the current one."""
    path = yield FileReq("File to open (.byrd)", title="Open model",
                         filters=fileio.import_filter())
    path = _expand(path)
    if not os.path.exists(path):
        ctx.echo(f"File not found: {path}")
        return
    notes = []
    fileio.import_file(ctx.scene, path, replace=True, notes=notes)
    ctx.current_path = path if path.endswith(".byrd") else None
    ctx.echo(f"Opened {path}: {len(ctx.scene.all())} object(s)"
             + "".join(f", {note}" for note in notes) + ".")
    if ctx.viewport:
        ctx.viewport.zoom_extents()


@command("import", aliases=("imp",), mutates=True, space="any",
         checked=False)
def cmd_import(ctx):
    """Import a model file into the current one, or place an image as a
    picture, at its map position when it has a world file."""
    path = yield FileReq("File to import (model or image)", title="Import",
                         filters=fileio.import_filter(pictures=True))
    path = _expand(path)
    if os.path.splitext(path)[1].lower() in fileio.PICTURE_EXTS:
        from .view import place_picture
        yield from place_picture(ctx, path)
        return
    if not os.path.exists(path):
        ctx.echo(f"File not found: {path}")
        return
    notes = []
    n = fileio.import_file(ctx.scene, path, notes=notes)
    ctx.echo(f"Imported {n} object(s) from {os.path.basename(path)}"
             + "".join(f", {note}" for note in notes) + ".")
    # Fit the view for the person who asked; a script or an assistant
    # driving the command headless leaves the modeller's camera alone.
    if ctx.viewport and has_text_editor(ctx):
        ctx.viewport.zoom_extents()


@command("attach", aliases=("xref",), mutates=True, checked=False)
def cmd_attach(ctx):
    """Attach a model file or a point cloud by link: it shows where the file
    places it, but its geometry stays in its own file and is read from there
    whenever the drawing opens, so a large scan keeps the drawing small. It
    is one block in Structure; attaching the same file again adds another
    copy of it."""
    path = yield FileReq("File to attach", title="Attach",
                         filters=fileio.import_filter())
    path = _expand(path)
    bid = file_block(ctx, path, linked=True)
    if bid is None:
        return
    import numpy as np
    from .organize import place_block
    placed = place_block(ctx.scene, bid, np.eye(4))
    ctx.select_result(placed)
    ctx.echo(f"Attached {os.path.basename(path)}: {len(placed)} object(s), "
             "linked to the file.")
    if ctx.viewport and has_text_editor(ctx):
        ctx.viewport.zoom_extents()


def file_block(ctx, path: str, linked: bool) -> str | None:
    """The block a file makes, read into a new definition: linked to the
    file, the one already linked to it if there is one, or embedded in the
    drawing. None, said why, when it could not be read."""
    if not os.path.isfile(path):
        ctx.echo(f"File not found: {path}")
        return None
    from ..fileio import links
    scene = ctx.scene
    if linked:
        bid = next((k for k, bd in scene.block_defs.items()
                    if bd.get("link") and os.path.normcase(bd["link"]["path"])
                    == os.path.normcase(path)), None)
        if bid is not None:
            return bid
    try:
        bd = links.read_definition(path, scene.units, _reader(ctx))
    except fileio.Cancelled:
        ctx.echo("Cancelled.")
        return None
    except Exception as exc:                               # noqa: BLE001
        ctx.echo(f"Could not read {os.path.basename(path)}: {exc}")
        return None
    if not linked:
        bd.pop("link")
    taken = {v["name"].lower() for v in scene.block_defs.values()}
    name, n = bd["name"], 2
    while name.lower() in taken:
        name, n = f"{bd['name']} ({n})", n + 1
    bid = uuid.uuid4().hex[:8]
    scene.block_defs[bid] = {**bd, "name": name}
    return bid


def _reader(ctx):
    """What reads an attached file into a scene behind the window's progress
    card, or None without a window."""
    window = ctx.window
    if window is None or not hasattr(window, "_import_showing_progress"):
        return None

    def read(into, file):
        window._import_showing_progress(file, scene=into)
    return read


def _attached(scene) -> dict:
    """{name: block id} of every attached file, found or not."""
    out = {bd["name"]: bid for bid, bd in scene.block_defs.items()
           if bd.get("link")}
    for bid, kept in scene.unresolved_links.items():
        out[kept["def"]["name"]] = bid
    return out


@command("relink", mutates=True)
def cmd_relink(ctx):
    """Point an attached file at another file: one that went missing, was
    moved or renamed, or a newer version of it. Every copy keeps where it
    stands. Asks which attached file, the one picked first when an object
    of it is selected, then for the file to read it from."""
    scene = ctx.scene
    attached = _attached(scene)
    if not attached:
        ctx.echo("Nothing is attached. Attach a file with 'attach'.")
        return
        yield  # pragma: no cover
    names = list(attached)
    picked = [name for o in ctx.selection.objects()
              for name, bid in attached.items() if o.block_id == bid]
    missing = [kept["def"]["name"] for kept in scene.unresolved_links.values()]
    default = (picked or missing or names)[0]
    choice = yield OptionReq("Attached file to relink", options=names,
                             default=default)
    path = yield FileReq("File to read it from", title="Relink",
                         filters=fileio.import_filter())
    path = _expand(path)
    if not os.path.isfile(path):
        ctx.echo(f"File not found: {path}")
        return
    from ..fileio import links
    try:
        n = links.relink(scene, attached[choice], path, _reader(ctx))
    except fileio.Cancelled:
        ctx.echo("Relink cancelled.")
        return
    except Exception as exc:                               # noqa: BLE001
        ctx.echo(f"Could not read {os.path.basename(path)}: {exc}")
        return
    ctx.echo(f"'{choice}' now reads {os.path.basename(path)}: "
             f"{n} cop{'y' if n == 1 else 'ies'} updated.")


@command("embed", aliases=("bindattached",), mutates=True)
def cmd_embed(ctx):
    """Keep an attached file in the drawing: it becomes an ordinary block,
    saved with the drawing, and its file is no longer read. Every copy
    stays where it stands. Asks which attached file, the one picked first
    when an object of it is selected. A large scan makes the drawing as
    large as the scan."""
    scene = ctx.scene
    attached = {bd["name"]: bid for bid, bd in scene.block_defs.items()
                if bd.get("link")}
    if not attached:
        ctx.echo("No attached file is open to embed."
                 if scene.unresolved_links else "Nothing is attached.")
        return
        yield  # pragma: no cover
    names = list(attached)
    picked = [name for o in ctx.selection.objects()
              for name, bid in attached.items() if o.block_id == bid]
    choice = yield OptionReq("Attached file to embed", options=names,
                             default=(picked or names)[0])
    from ..fileio import links
    links.embed(scene, attached[choice])
    ctx.echo(f"'{choice}' is embedded in the drawing now.")


@command("reload", aliases=("reloadattached",), mutates=True,
         checked=False)
def cmd_reload(ctx):
    """Read again every attached file that changed on disk since it was
    read, keeping each copy where it stands. Files that cannot be found
    are named; Relink points them at the right file."""
    from ..fileio import links
    scene = ctx.scene
    project = getattr(ctx, "current_path", None)
    done = []
    for bid, bd in list(scene.block_defs.items()):
        link = bd.get("link")
        found = links.resolve(link, project) if link else None
        if found is None or not links.changed(link, found):
            continue
        try:
            links.relink(scene, bid, found, _reader(ctx))
        except fileio.Cancelled:
            ctx.echo("Reload cancelled.")
            return
        except Exception as exc:                           # noqa: BLE001
            ctx.echo(f"Could not read {os.path.basename(found)}: {exc}")
            continue
        done.append(os.path.basename(found))
    for kept in scene.unresolved_links.values():
        ctx.echo(f"Not found: {kept['def']['link'].get('path')}")
    ctx.echo(f"Reloaded {', '.join(done)}." if done
             else "No attached file has changed.")
    yield from ()


def _beside_project(ctx, name: str) -> str:
    """`name` in the folder of the open project, or in home with none."""
    window = ctx.window
    project = (getattr(ctx, "current_path", None)
               or getattr(window, "_opened_path", None))
    folder = os.path.dirname(os.path.abspath(project)) if project else "~"
    return os.path.join(folder, name)


# Where and as what the last export went, until the app closes.
_last_export = {"folder": "", "ext": "", "filter": ""}


def _export_default(ctx) -> str:
    if not _last_export["folder"]:
        return _beside_project(ctx, "untitled.byrd")
    return os.path.join(_last_export["folder"],
                        "untitled" + (_last_export["ext"] or ".byrd"))


@command("export", aliases=("exp",), mutates=False)
def cmd_export(ctx):
    """Export what is picked: picked before, it goes without asking."""
    objs = yield SelectReq("Select objects to export")
    ids = [o.id for o in objs]
    path = yield FileReq("Export path (.byrd/.3dm/.dxf/.stl/.step)",
                         default=_export_default(ctx),
                         save=True,
                         title="Export", filters=fileio.export_filter(),
                         name_filter=_last_export["filter"])
    path = _expand(path)
    window = ctx.window
    ext = os.path.splitext(path)[1].lower()
    picked = getattr(window, "_picked_filter", "") or ""
    _last_export.update(folder=os.path.dirname(os.path.abspath(path)),
                        ext=ext,
                        filter=picked if ext and f"*{ext}" in picked else "")
    processor = getattr(window, "processor", None)
    live = window is not None and not getattr(processor, "headless", True)
    options = {"only_ids": ids}
    with meshes_kept():
        if live:
            if ext in MESH_EXTS:
                quality = window._pick_mesh_quality(objs, ext)
                if quality is None:
                    ctx.echo("Export cancelled.")
                    return
                options["mesh_quality"] = quality
            options["rhino_version"] = fileio.rhino_version_from_filter(
                getattr(window, "_picked_filter", ""))
        try:
            if live:
                note = window._export_showing_progress(path, **options)
            else:
                note = fileio.export_file(ctx.scene, path, **options)
        except fileio.Cancelled:
            ctx.echo("Export cancelled.")
            return
    ctx.echo(f"Exported {len(ids)} object(s) to {path}"
             + (f" ({note})" if note else ""))


@command("setdefaultapp", mutates=False)
def cmd_setdefaultapp(ctx):
    """Make Blackbyrd3D the default application for .byrd files."""
    from ..utils import file_assoc
    _, message = file_assoc.make_default()
    ctx.echo(message)
    yield from ()


@command("new", mutates=True, checked=False)
def cmd_new(ctx):
    """Clear the scene and start a new document."""
    confirm = yield OptionReq("Clear the scene?", options=["Yes", "No"],
                              default="No")
    if confirm == "Yes":
        ctx.scene.clear()
        ctx.current_path = None
        ctx.echo("New document.")
    else:
        ctx.echo("Cancelled.")
