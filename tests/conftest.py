import os

# Headless unless asked otherwise. Many tests build and show real viewports and
# windows; without this a local run opens every one of them on the desktop, as
# CI never does because its workflows set the variable. Set QT_QPA_PLATFORM
# (for example to "xcb") before running to watch them on a real display.
if "QT_QPA_PLATFORM" not in os.environ:
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    # Offscreen still reaches the display's GL driver through GLX. With a
    # desktop GPU driver that gives a context with no framebuffer behind it,
    # and a pane painting into that can crash the whole run (NVIDIA, the text
    # tests). Mesa's software renderer is what CI draws with; use it here too.
    os.environ.setdefault("__GLX_VENDOR_LIBRARY_NAME", "mesa")
    os.environ.setdefault("LIBGL_ALWAYS_SOFTWARE", "1")

import gc  # noqa: E402

import pytest  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QWidget  # noqa: E402

import blackbyrd3d.commands  # registers all commands  # noqa: F401,E402


@pytest.fixture(scope="module", autouse=True)
def _sweep_after_each_file():
    yield
    gc.collect()


@pytest.fixture(autouse=True)
def _sweep_only_between_tests():
    """Python's cycle collector runs between tests, never inside one. A
    window left by an earlier test is freed by it, and when that happened
    while Qt was polishing that very window the heap broke and the whole
    worker went down."""
    gc.disable()
    yield
    gc.collect(1)


@pytest.fixture(autouse=True)
def _mouse_let_go():
    """QTest keeps the buttons a test pressed for as long as the program
    runs: left down by a test that ends in the middle of a drag, one made
    a drag of every mouse move in the tests after it."""
    yield
    if QApplication.instance() is None:
        return
    pad = QWidget()
    for button in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton,
                   Qt.MouseButton.MiddleButton):
        QTest.mouseRelease(pad, button)


@pytest.fixture(autouse=True)
def _isolated_config(tmp_path_factory):
    """Settings of its own for every test, so none reads the developer's
    real ones or another test's leavings.

    Per test, not per session: a window that is shown and closed writes its
    geometry back, so one test opening a MainWindow would otherwise size
    every MainWindow after it — which is how the detail-portal tests come
    to fail only when run alongside the rest.
    """
    os.environ["BYRD3D_CONFIG"] = str(
        tmp_path_factory.mktemp("settings") / "settings.json")
    os.environ["BYRD3D_SHARED_CLIPBOARD"] = str(
        tmp_path_factory.mktemp("clipboard") / "clipboard.json")


@pytest.fixture(autouse=True)
def _wyrm_closes_without_asking(monkeypatch):
    """A window a test closes lets its Wyrm graph go without the save
    prompt, which would wait for a click; tests of the prompt set their
    own answer."""
    from blackbyrd3d.ui.wyrm import editor
    monkeypatch.setattr(editor, "ask_save", lambda parent, name: "discard")


@pytest.fixture(autouse=True)
def _no_card_for_missing_attached_files(monkeypatch):
    """The card naming attached files not found would wait for a click;
    tests of it call it themselves."""
    from blackbyrd3d.ui import missing_links
    monkeypatch.setattr(missing_links, "ask", lambda window: None)


@pytest.fixture(autouse=True)
def _drops_import_without_asking(monkeypatch):
    """A dropped drawing is imported without the open-or-import prompt,
    which would wait for a click; tests of the prompt set their own
    answer."""
    from blackbyrd3d.ui import drop_prompt
    monkeypatch.setattr(drop_prompt, "ask_drop",
                        lambda parent, path, *_: drop_prompt.IMPORT)


@pytest.fixture(autouse=True)
def _fresh_fillet_options():
    """Fillet remembers its radius and Trim, Chamfer and Offset their
    distance, for as long as the program runs; a test is a fresh program, not the one
    before it."""
    from blackbyrd3d.commands import edit
    kept = [(d, dict(d)) for d in (edit._FILLET_STICKY, edit._CHAMFER_STICKY,
                                   edit._OFFSET_STICKY)]
    yield
    for sticky, was in kept:
        sticky.clear()
        sticky.update(was)


@pytest.fixture(autouse=True)
def _no_curvature_left_on():
    """A viewport showing curvature turns it on for every mesh made after,
    for as long as the program runs."""
    from blackbyrd3d.core import tessellate
    tessellate.set_curvature_enabled(False)


@pytest.fixture(scope="session", autouse=True)
def _isolated_session_data(tmp_path_factory):
    """Journals, autosaves and cached attached files of the suite's own,
    thrown away after.

    A suite run opens dozens of windows, and each one lands in these
    directories: journals nobody wants to read next to the ones someone
    actually modelled in, and autosave lockfiles with dead pids that the
    next real launch reads as crashes worth recovering.

    Session-scoped: it is the volume that has to be contained, and a
    directory per test would make thousands of them.
    """
    data = tmp_path_factory.mktemp("session_data")
    os.environ["BYRD3D_JOURNAL_DIR"] = str(data / "journals")
    os.environ["BYRD3D_AUTOSAVE_DIR"] = str(data / "autosave")
    os.environ["BYRD3D_LINK_CACHE_DIR"] = str(data / "links")


@pytest.fixture(scope="session", autouse=True)
def _qapp():
    """A full QApplication before anything creates a QGuiApplication
    (core/text.py would otherwise block widget construction later)."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    _deploy_fonts()
    yield app


@pytest.fixture(autouse=True)
def _no_keys_held(_qapp):
    """Nothing held down as a test starts. A QTest click with Ctrl leaves
    Ctrl in the application's modifiers until the next event, and the
    gumball, asking for it, then turned into the fillet one in whatever
    test ran next in that worker."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QWindow
    from PySide6.QtTest import QTest
    window = QWindow()
    QTest.keyRelease(window, Qt.Key.Key_Control)
    window.destroy()


@pytest.fixture(scope="module", autouse=True)
def _delete_the_windows_a_file_leaves(_qapp):
    """Delete every top-level widget a test file made once it is done.

    Nothing else does, and a worker kept tens of thousands of windows
    alive: memory grew past 9 GB, and every app-wide setStyle or
    setStyleSheet repolished all of them, one call taking minutes.
    """
    from PySide6.QtCore import QEvent
    from shiboken6 import Shiboken
    before = {Shiboken.getCppPointer(w)[0] for w in _qapp.topLevelWidgets()}
    yield
    _qapp.processEvents()       # timers still due would fire on deleted widgets
    for w in _qapp.topLevelWidgets():
        if (Shiboken.isValid(w)
                and Shiboken.getCppPointer(w)[0] not in before):
            w.hide()
            w.deleteLater()
    _qapp.sendPostedEvents(None, QEvent.Type.DeferredDelete)


def _deploy_fonts():
    """The offscreen platform loads no system fonts on Windows: the font
    database comes up empty and every family query misses — the monospace
    kind line resolves to a proportional face and the scripted-text tests
    get no glyph outlines at all. Qt asks shipped apps to deploy fonts;
    the test's app deploys this machine's own fixed-pitch ones, and Arial
    in all four styles for the lettering tests."""
    from PySide6.QtGui import QFontDatabase
    if QFontDatabase.families():
        return
    import os
    fonts_dir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"),
                             "Fonts")
    for name in ("consola.ttf", "consolab.ttf", "cour.ttf",
                 "arial.ttf", "arialbd.ttf", "ariali.ttf", "arialbi.ttf"):
        path = os.path.join(fonts_dir, name)
        if os.path.exists(path):
            QFontDatabase.addApplicationFont(path)
from blackbyrd3d.commands.base import CommandContext, CommandProcessor
from blackbyrd3d.core.history import History
from blackbyrd3d.core.scene import Scene
from blackbyrd3d.core.selection import SelectionManager


@pytest.fixture
def env():
    scene = Scene()
    selection = SelectionManager(scene)
    history = History(scene)
    ctx = CommandContext(scene, selection, history)
    proc = CommandProcessor(ctx)
    return scene, selection, history, ctx, proc


class StubLayoutView:
    """Just enough of ui.layout_view for headless drafting commands."""

    def __init__(self):
        self.entered_detail = None

    def _entered(self):
        return None


class StubViewport:
    def __init__(self, space: str):
        from blackbyrd3d.core.cplane import CPlane
        self.space = space          # a layout id puts commands on that sheet
        self.layout_view = StubLayoutView()
        self.cplane = CPlane()

    def active_cplane(self):
        """No detail is ever entered here, so it is the world plane."""
        return self.cplane


def pytest_collection_modifyitems(config, items):
    """CI splits the suite across parallel jobs: TEST_SHARD of TEST_SHARDS
    keeps every n-th test by id. Per test rather than per file, as one file
    of full main windows alone is a quarter of the suite's time."""
    shards = int(os.environ.get("TEST_SHARDS", "1"))
    if shards <= 1:
        return
    shard = int(os.environ["TEST_SHARD"])
    order = {item.nodeid: i for i, item in
             enumerate(sorted(items, key=lambda item: item.nodeid))}
    kept, dropped = [], []
    for item in items:
        (kept if order[item.nodeid] % shards == shard
         else dropped).append(item)
    if dropped:
        config.hook.pytest_deselected(items=dropped)
        items[:] = kept


def shown(proc, ghost):
    """What a transform's preview shows: its ghost, for copies the lines of
    their meshes, or else the objects it carries by a matrix (see
    transform._carry), as one compound to measure."""
    from blackbyrd3d.core import geometry as g
    from blackbyrd3d.core.tessellate import DisplayMesh
    if isinstance(ghost, DisplayMesh):
        return g.make_compound([g.make_line(tuple(a), tuple(b))
                                for a, b in ghost.edge_segments.tolist()])
    if ghost is not None:
        return ghost
    selection = proc.ctx.selection
    carried = getattr(selection, "live_preview", None) or {}
    if not carried:
        return None
    return g.make_compound([g.apply_matrix(selection.scene.get(i).shape, m)
                            for i, m in carried.items()])
