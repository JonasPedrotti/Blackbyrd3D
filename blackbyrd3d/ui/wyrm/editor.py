"""Wyrm's canvas: components as boxes, wires from outputs to inputs, and a
preview of what the graph holds in every model viewport.

Double-click or right-click the canvas to find a component by typing its
name; right-click a component to set it to objects picked in the model, to
cast it or to hide it, or a slider to change its range and decimals. Ctrl+H
hides the selection in the viewports and Ctrl+Shift+H shows it again, as
for the model's own objects; Delete removes it, dragging with the right
button pans and the wheel zooms.
"""

from __future__ import annotations

import dataclasses
import json
import os
import uuid

from PySide6.QtCore import QEvent, QMimeData, QPointF, QRectF, QTimer, Qt
from PySide6.QtGui import (QActionGroup, QColor, QCursor, QIcon,
                           QKeySequence, QPainter, QPainterPath, QPen,
                           QPixmap)
from PySide6.QtWidgets import (
    QApplication, QDialog, QDockWidget, QFileDialog, QHBoxLayout, QLabel,
    QLineEdit, QMenu, QMenuBar, QPushButton, QStackedWidget, QVBoxLayout,
    QWidget, QWidgetAction,
)

from ...core import wyrm
from ...core.scene import GROUP_SEP, grouped_in
from ...core.wyrm import (
    CATEGORIES, COMPONENTS, GEOMETRY_KINDS, Graph, WyrmError,
)
from .. import save_prompt
from .align import arranged, turned
from .bar import NodeBar, placing_cursor
from .canvas import WyrmCanvas
from .fields import (
    CastDialog, ComponentSearch, NameField, PanelField, RangeDialog,
    ValueField, add_command,
)
from .items import NodeItem, WireItem
from .keys import MODIFIER_OF, save_key, undo_key
from .preview import PreviewMeshes
from .special import node_size
from .start import WyrmStart, read_graph
from .style import NODE_HEIGHT, VALUE_GAP, component_icon


PASTE_STEP = 30             # how far a paste lands from what it copied


UNDO_STEPS = 100            # how far back Ctrl+Z reaches


_CLOSE_QSS = (
    "QPushButton { padding: 0; border: none; border-radius: 5px;"
    " background: transparent; color: #8d8e93; font-size: 15px; }"
    "QPushButton:hover { background: #3f4047; color: #e8e8ea; }"
)


class HeadButton(QPushButton):
    """Minimize or close, drawn with one stroke so the two match."""

    ARM = 4.5

    def __init__(self, kind: str, tip: str):
        super().__init__()
        self.kind = kind
        self.setStyleSheet(_CLOSE_QSS)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFixedSize(24, 24)
        self.setToolTip(tip)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = "#e8e8ea" if self.underMouse() else "#8d8e93"
        pen = QPen(QColor(color), 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        c, a = QRectF(self.rect()).center(), self.ARM
        if self.kind == "close":
            p.drawLine(c + QPointF(-a, -a), c + QPointF(a, a))
            p.drawLine(c + QPointF(-a, a), c + QPointF(a, -a))
        else:
            p.drawLine(c + QPointF(-a, 0), c + QPointF(a, 0))
        p.end()


class WyrmHead(QWidget):
    """The menus, minimize and close, put up as the Wyrm dock's title. A
    bare widget ignores a press, so one on its free room reaches the dock:
    Wyrm tears off, moves and docks like any panel."""


class StayOpenMenu(QMenu):
    """A menu of check boxes that stays open as one is ticked, so several
    can be set in one go."""

    def _toggle(self, action) -> bool:
        if action is None or not action.isCheckable() or not action.isEnabled():
            return False
        action.trigger()
        return True

    def mouseReleaseEvent(self, event):
        if not self._toggle(self.actionAt(event.position().toPoint())):
            super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if not (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter,
                                Qt.Key.Key_Space)
                and self._toggle(self.activeAction())):
            super().keyPressEvent(event)


CLIPBOARD = "application/x-blackbyrd-wyrm"


def ask_save(parent, name):
    """SAVE, DISCARD or CANCEL, asked as the model's own files ask."""
    return save_prompt.ask_save_changes(parent, name)


def _without_view(data):
    """A saved graph without the view it was saved in, which alone does
    not make it another graph."""
    if not isinstance(data, dict):
        return data
    return {k: v for k, v in data.items() if k != "view"}


def _is_plain(value) -> bool:
    return isinstance(value, (str, int, float))


def _values_text(tree):
    """Kept values as typed into a field, a ; between them; None when
    they are not numbers, text or true and false, or lie on branches."""
    items = tree.items
    if len(tree.branches) != 1 or not items or not all(map(_is_plain, items)):
        return None
    return "; ".join(wyrm.as_text(v) for v in items)


def _typed_item(text):
    """One typed value: a number where it is one, true or false, or text."""
    text = text.strip()
    if text.lower() in ("true", "false"):
        return text.lower() == "true"
    try:
        value, _places = wyrm.parse_number(text)
    except ValueError:
        return text
    return int(value) if value.is_integer() and "." not in text \
        and "," not in text else value


def _geometry_key(value):
    if isinstance(value, tuple):
        return "point"
    if not wyrm.is_shape(value):
        return None
    from ...core import geometry as g
    kind = g.shape_kind(value)
    return {"point": "point", "curve": "curve", "surface": "brep",
            "solid": "brep", "mesh": "mesh"}.get(kind)


def _wire_icon(mode):
    """A small wire drawn the way `mode` draws it."""
    pixmap = QPixmap(16, 16)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    colour = QColor("#b9bcc4")
    if mode is not None:
        colour.setAlpha(80)
    pen = QPen(colour, 1.6)
    if mode == "hidden":
        pen.setStyle(Qt.PenStyle.DotLine)
    painter.setPen(pen)
    path = QPainterPath(QPointF(2, 13))
    path.cubicTo(QPointF(9, 13), QPointF(7, 3), QPointF(14, 3))
    painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


def _externalized(tree):
    """The component kept values come out as: (key, params, tree it keeps
    as its own or None), or None when no component holds them."""
    if tree is None or not len(tree):
        return None
    items = tree.items
    if len(items) == 1 and isinstance(items[0], bool):
        return "toggle", {"value": items[0]}, None
    if len(items) == 1 and isinstance(items[0], (int, float)):
        value = float(items[0])
        text = (str(int(value)) if value.is_integer() else repr(value))
        params = wyrm.slider_from_text(text)
        if params is not None:
            return "slider", params, None
    keys = {_geometry_key(v) for v in items}
    if len(keys) == 1 and None not in keys:
        return keys.pop(), None, tree
    if all(map(_is_plain, items)):
        return "panel", {"text": "\n".join(map(wyrm.as_text, items))}, None
    return None


def _grouped_shapes(values, chain=None) -> list:
    """Each shape with the model group it is cast into: a group made in the
    graph is one of the model's, and one inside it a group inside that.
    A group of a single object is none, as the model has no use for it."""
    out = []
    for value in values:
        if isinstance(value, wyrm.GeometryGroup):
            inner = chain
            if len(value.flat()) > 1:
                gid = uuid.uuid4().hex[:8]
                inner = chain + GROUP_SEP + gid if chain else gid
            out.extend(_grouped_shapes(value.shapes, inner))
        elif wyrm.is_shape(value):
            out.append((value, chain))
    return out


class WyrmEditor(QWidget):
    """The graph, its canvas, and what it shows in the model."""

    def __init__(self, window):
        super().__init__()
        self.window = window
        self.graph = Graph()
        self.results: dict = {}
        self.shapes: list = []
        self.active = True
        self.picking = None        # the node a Set action picks for
        self.value_field = None    # typing into a slider, while it lasts
        self.panel_field = None    # typing into a panel, while it lasts
        self.placing = None        # a component waiting on the cursor
        self.meshes = PreviewMeshes()
        self.selected_meshes = PreviewMeshes()
        self.styled_meshes = PreviewMeshes()
        self.search = None         # the find-a-component field, while open
        self._turned = None        # places before and after the last turn
        self.canvas = WyrmCanvas(self)
        self.canvas.scene().selectionChanged.connect(self._selection_changed)

        self.head = WyrmHead(self)
        bar = QHBoxLayout(self.head)
        bar.setContentsMargins(6, 0, 6, 0)
        bar.setSpacing(2)
        self.close_btn = HeadButton("close", "Close Wyrm")
        self.close_btn.clicked.connect(self._close_window)
        self.minimized = False
        self.min_btn = HeadButton(
            "minimize", "Minimize Wyrm: its preview stays in the model, "
            "the Wyrm button brings it back")
        self.min_btn.clicked.connect(self._minimize_window)
        self.menus = self._menu_bar()
        bar.addWidget(self.menus)
        bar.addStretch(1)
        self.status = QLabel()
        self.status.setStyleSheet("color: #9a9b9e;")
        bar.addWidget(self.status)
        bar.addSpacing(6)
        bar.addWidget(self.min_btn)
        bar.addWidget(self.close_btn)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        self.nodes_bar = NodeBar(self)
        root.addWidget(self.nodes_bar)
        self.start = WyrmStart(self)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.canvas)
        self.pages.addWidget(self.start)
        root.addWidget(self.pages, 1)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(15)
        self._timer.timeout.connect(self.solve)
        # picked objects that move or go away show so straight away
        window.scene.add_listener(self.changed, kinds=("objects",))
        # Shift and Ctrl are heard wherever the keyboard is, not only on the
        # canvas: hovering a port gives it no focus, and the hint has to
        # come and go with the key all the same
        QApplication.instance().installEventFilter(self)

        # The graph last worked on, kept from the session before. One that
        # belonged to a file since deleted is let go with its file, rather
        # than coming back from nowhere under a name that is gone. It is
        # not loaded until asked for: only offered on the start page.
        saved = window.cfg.get("wyrm_graph", default=None)
        path = window.cfg.get("wyrm_path", default=None)
        path = path if isinstance(path, str) else None
        if path is not None and not os.path.exists(path):
            saved, path = None, None
        self.left = ((saved, path)
                     if isinstance(saved, dict) and saved.get("nodes")
                     else None)
        self.load(self._empty())
        self.path = None
        self._example = None
        self._restoring = False
        self.forget_steps()

    def _close_window(self):
        dock = self.parentWidget()
        if isinstance(dock, QDockWidget) and self.save_changes_first():
            dock.close()

    def _minimize_window(self):
        """Out of the way, but still showing what the graph makes."""
        dock = self.parentWidget()
        if isinstance(dock, QDockWidget):
            self.minimized = True
            dock.hide()

    def needs_saving(self) -> bool:
        """Whether closing would lose work: components that are not as
        their file has them, or as the example opened had them."""
        if not self.graph.nodes:
            return False
        if self.path is None and self._example is not None:
            return self.graph.to_dict() != self._example
        return self.unsaved()

    def save_changes_first(self) -> bool:
        """Offer to save the graph before Wyrm or the program closes; False
        when that is cancelled, or the save is. Not saved, it stays to
        continue with, as it always has."""
        if not self.needs_saving():
            return True
        name = (os.path.basename(self.path) if self.path
                else "untitled Wyrm graph")
        answer = ask_save(self, name)
        if answer == save_prompt.CANCEL:
            return False
        if answer == save_prompt.SAVE:
            return self.save_graph()
        return True

    # ------------------------------------------------------------- editing

    def _menu_bar(self):
        """File, Edit and View."""
        menus = QMenuBar()
        menus.setNativeMenuBar(False)       # in Wyrm, not the system's
        file = menus.addMenu("File")
        add_command(file, "New", self.new_graph, "Start an empty graph")
        add_command(file, "Open…", self.open_graph, "Open a .wyrm file")
        add_command(file, "Start Page", self.show_start,
                 "The recent graphs as cards, to open one")
        file.addSeparator()
        add_command(file, "Save", self.save_graph,
                 "Save to the graph's file, asking where only the first time",
                 "Ctrl+S")
        add_command(file, "Save As…", self.save_graph_as,
                 "Save to a file you choose", "Ctrl+Shift+S")
        edit = menus.addMenu("Edit")
        add_command(edit, "Undo", self.undo, "", "Ctrl+Z")
        add_command(edit, "Redo", self.redo, "", "Ctrl+Y")
        edit.addSeparator()
        add_command(edit, "Copy", self.copy_selected, "", "Ctrl+C")
        add_command(edit, "Paste", self.paste, "", "Ctrl+V")
        add_command(edit, "Delete", self.remove_selected, "", "Del")
        edit.addSeparator()
        add_command(edit, "Group", self.group_selected,
                 "Draw the selected components together on a background",
                 "Ctrl+G")
        add_command(edit, "Ungroup", self.ungroup_selected,
                 "End the groups of the selected components", "Ctrl+Shift+G")
        edit.addSeparator()
        add_command(edit, "Hide", self.hide,
                 "Hide the selected components in the viewports", "Ctrl+H")
        add_command(edit, "Show", self.show_hidden,
                 "Show them again; all hidden ones with none selected",
                 "Ctrl+Shift+H")
        view = menus.addMenu("View")
        flows = QActionGroup(view)
        self.flow_actions = {}
        for vertical, title, tip in (
                (False, "Horizontal Nodes",
                 "The graph runs from left to right"),
                (True, "Vertical Nodes",
                 "The graph runs from top to bottom")):
            action = add_command(
                view, title, lambda v=vertical: self.set_vertical(v), tip)
            action.setCheckable(True)
            flows.addAction(action)
            self.flow_actions[vertical] = action
        view.aboutToShow.connect(
            lambda: self.flow_actions[self.graph.vertical].setChecked(True))
        return menus

    def component_menu(self, at):
        menu = QMenu(self)
        for category in CATEGORIES:
            menu.addSection(category)
            for comp in COMPONENTS.values():
                if comp.category == category:
                    action = menu.addAction(comp.title)
                    icon = component_icon(comp)
                    if icon is not None:
                        action.setIcon(icon)
                    action.setToolTip(comp.description)
                    action.triggered.connect(
                        lambda checked=False, k=comp.key:
                        self.add_component(k, at))
        return menu

    def show_menu(self, scene_pos, screen_pos):
        """A port's menu over a port, a component's over a component, the
        add menu elsewhere."""
        port = self.canvas.scene()._port_at(scene_pos)
        item = self.canvas.scene()._node_at(scene_pos)
        group = self.canvas.group_at(scene_pos)
        if port is None and group is not None:
            self.group_menu(group).exec(screen_pos)
            return
        if port is None and item is not None:
            # an input's name counts as the input
            port = item.port_at(item.mapFromScene(scene_pos))
        if port is not None:
            self.port_menu(port).exec(screen_pos)
            return
        if item is None:
            self.find_component(scene_pos, screen_pos)
            return
        self.node_menu(item).exec(screen_pos)

    def find_component(self, scene_pos, screen_pos):
        """A field to type a component's name into, opened where the
        canvas was clicked; what is chosen is put there."""
        search = ComponentSearch(self)
        search.chosen.connect(
            lambda key, params: self.add_component(key, scene_pos, params))
        search.move(screen_pos)
        search.show()
        search.field.setFocus()
        self.search = search
        return search

    def port_menu(self, port):
        """Graft, Flatten or Reverse what passes the port."""
        menu = QMenu(self)
        flag = port.flag()
        for name, tip in (("Graft", "Every item on a branch of its own"),
                          ("Flatten", "Every item on one branch")):
            action = menu.addAction(name)
            action.setCheckable(True)
            action.setChecked(flag == name.lower())
            action.setToolTip(tip)
            action.triggered.connect(
                lambda on, f=name.lower(): self.set_flag(port, f if on
                                                         else None))
        menu.addSeparator()
        reverse = menu.addAction("Reverse")
        reverse.setCheckable(True)
        reverse.setChecked("reverse" in port.flags())
        reverse.setToolTip("Each branch the other way round")
        reverse.triggered.connect(lambda on: self.set_reverse(port, on))
        if not port.is_output and self.wire_into(port) is not None:
            self._wire_display_menu(menu, port)
        if not port.is_output:
            menu.addSeparator()
            keep = menu.addAction("Internalize",
                                  lambda: self.internalize_input(port))
            keep.setToolTip("Keep what comes in as the input's own, "
                            "and let the wires go")
            keep.setEnabled(bool(len(self.graph.wired_tree(
                port.node_id, port.port.name, self.results))))
            kept = port.node_item.node.internal(port.port.name)
            if kept is not None:
                out = menu.addAction("Externalize",
                                     lambda: self.externalize_input(port))
                out.setToolTip("Take what is kept out into a component of "
                               "its own, wired into this input")
                out.setEnabled(_externalized(kept) is not None)
            self._value_field(menu, port)
        return menu

    def _wire_display_menu(self, menu, port):
        """How the wires into an input are drawn: as usual, faint, or
        hidden until a component at one of their ends is chosen."""
        shown = menu.addMenu("Wire Display")
        now = port.node_item.node.wire_display(port.port.name)
        choice = QActionGroup(shown)
        for name, mode, tip in (
                ("Normal", None, "Drawn as usual"),
                ("Faint", "faint", "Drawn pale, to keep the canvas calm"),
                ("Hidden", "hidden", "Shown only while a component at one "
                                     "of its ends is chosen")):
            action = shown.addAction(_wire_icon(mode), name)
            action.setCheckable(True)
            action.setChecked(now == mode)
            action.setToolTip(tip)
            choice.addAction(action)
            action.triggered.connect(
                lambda _on, m=mode: self.set_wire_display(port, m))
        shown.setToolTipsVisible(True)

    def set_wire_display(self, port, mode):
        node = port.node_item.node
        if node.wire_display(port.port.name) == mode:
            return
        node.set_wire_display(port.port.name, mode)
        self.canvas.sync_wires()
        self.changed()

    def _value_field(self, menu, port):
        """A field with what the input takes now, to type other values,
        which it then keeps as its own. Wired, it only shows them: the
        wire says what it takes."""
        tree, wired = self.graph.input_values(port.node_id, port.port,
                                              self.results)
        field = NameField(_values_text(tree) or "")
        typed = QWidgetAction(menu)
        typed.setDefaultWidget(field)
        menu.addAction(typed)
        menu.value_field = field
        if wired:
            field.setReadOnly(True)
            field.setToolTip("What comes in by wire; Internalize it to "
                             "type other values")
            field.setStyleSheet(field.styleSheet() + (
                "QLineEdit { color: #8d8e93; background: #2b2d31;"
                " border-style: dashed; }"))
            return
        field.setPlaceholderText("Type a value")
        field.setToolTip("What it takes: type other values, several apart "
                         "with ;, Enter to keep them as its own")

        def keep():
            self.type_internal(port.node_id, port.port.name, field.text())
        field.editingFinished.connect(keep)
        field.returnPressed.connect(menu.close)

    def type_internal(self, node_id, name, text):
        """Values typed for an input, a ; between them, kept as its own in
        place of what came in."""
        node = self.graph.nodes[node_id]
        items = [_typed_item(t) for t in text.split(";") if t.strip()]
        if not items:
            return
        port = next(p for p in node.component.inputs if p.name == name)
        tree, _wired = self.graph.input_values(node_id, port, self.results)
        if _values_text(tree) == _values_text(wyrm.Tree.of(items)):
            return                   # left as it was
        feeders = self._feeders(node_id, name)
        self.graph.wires = [w for w in self.graph.wires
                            if (w.target, w.input) != (node_id, name)]
        node.set_internal(name, wyrm.Tree.of(items))
        self._drop_feeders(feeders)
        self.canvas.sync_wires()
        self.changed()

    def _feeders(self, node_id, name):
        return {w.source for w in self.graph.wires
                if (w.target, w.input) == (node_id, name)}

    def _drop_feeders(self, sources):
        """The sliders and panels that fed an input that now keeps their
        values, when they feed nothing else."""
        gone = [s for s in sources
                if s in self.graph.nodes
                and self.graph.nodes[s].key in ("slider", "panel")
                and not any(w.source == s for w in self.graph.wires)]
        if gone:
            self.remove_nodes(gone)

    def externalize_input(self, port):
        """What an input keeps taken out into a component of its own, left
        of it and wired in: a slider for one number, the geometry's own
        component for objects, a panel for anything else."""
        node = port.node_item.node
        name = port.port.name
        made = _externalized(node.internal(name))
        if made is None:
            return None
        key, params, kept = made
        _labels, width, _height = node_size(COMPONENTS[key])
        y = port.scenePos().y() - NODE_HEIGHT / 2
        source = self.graph.add_node(key, node.x - width - 60, y, params)
        if kept is not None:
            source.set_internal("out", kept)
        self.canvas.add_item(source)
        node.set_internal(name, None)
        self.graph.connect(source.id, COMPONENTS[key].outputs[0].name,
                           node.id, name)
        self.canvas.sync_wires()
        self.changed()
        return source

    def set_flag(self, port, flag):
        """Graft, Flatten, or neither, on a port; a Reverse stays."""
        keep = [f for f in port.flags() if f == "reverse"]
        self._store_flags(port, keep + ([flag] if flag else []))

    def set_reverse(self, port, on):
        """Reverse on a port, or off, beside its Graft or Flatten."""
        keep = [f for f in port.flags() if f != "reverse"]
        self._store_flags(port, keep + (["reverse"] if on else []))

    def _store_flags(self, port, names):
        node = port.node_item.node
        flags = node.params.setdefault("flags", {})
        key = wyrm.flag_key(port.port.name, port.is_output)
        names = wyrm.flags_of(names)
        if not names:
            flags.pop(key, None)
        else:
            # one flag as its name, as files have kept it, more as a list
            flags[key] = names[0] if len(names) == 1 else names
        if not flags:
            node.params.pop("flags")
        port.node_item.relayout()
        self.solve()

    def node_menu(self, item):
        menu = QMenu(self)
        node = item.node
        field = NameField(node.title)
        field.setToolTip("Its name: type another, Enter to keep it; left "
                         "empty, the component's own comes back")
        named = QWidgetAction(menu)
        named.setDefaultWidget(field)
        menu.addAction(named)

        def keep():
            self.rename(node.id, field.text())
        field.editingFinished.connect(keep)
        field.returnPressed.connect(menu.close)
        menu.addSeparator()
        menu.name_field = field
        if node.component.sets:
            # Set Crv... for a curve, Set Vector... for a vector
            command = "wyrmset" if node.component.picks else "wyrmvector"
            menu.addAction(f"{node.component.sets}...",
                           lambda: self.pick(node.id, command))
            if node.component.picks:
                keep = menu.addAction("Internalize",
                                      lambda: self.internalize(node.id))
                keep.setToolTip("Keep the picked objects as the graph's own "
                                "copy, whatever happens to them in the model")
                keep.setEnabled(any(
                    self.window.scene.get(oid) is not None
                    for oid in node.params.get("refs", [])))
            menu.addSeparator()
        item.add_menu_entries(menu)
        if any(p.kind in GEOMETRY_KINDS or p.kind == "any"
               for p in node.component.outputs):
            cast = menu.addAction("Cast...", lambda: self.cast(node.id))
            cast.setToolTip("Add what this component makes to the model")
            cast.setEnabled(bool(self.cast_shapes(self._casting(node.id))))
            menu.addSeparator()
        if item.can_hide():
            if item.is_hidden():
                act = menu.addAction(
                    "Show", lambda: self.show_hidden(self._casting(node.id)))
                act.setShortcut(QKeySequence("Ctrl+Shift+H"))
                act.setToolTip("Show it in the viewports again")
            else:
                act = menu.addAction(
                    "Hide", lambda: self.hide(self._casting(node.id)))
                act.setShortcut(QKeySequence("Ctrl+H"))
                act.setToolTip("Hide it in the viewports")
        disabled = bool(node.params.get("disabled"))
        able = menu.addAction(
            "Enable" if disabled else "Disable",
            lambda: self.set_enabled(self._casting(node.id), disabled))
        able.setToolTip("Work it out again" if disabled else
                        "Leave it out: it works out nothing and hands "
                        "nothing on")
        menu.addAction("Delete", lambda: self.remove_nodes([node.id]))
        return menu

    def set_enabled(self, node_ids, enabled):
        """Components that work things out again, or are left out."""
        for nid in node_ids:
            params = self.graph.nodes[nid].params
            if enabled:
                params.pop("disabled", None)
            else:
                params["disabled"] = True
            self.canvas.node_items[nid].update()
        self.changed()

    # -------------------------------------------------------------- casting

    def _casting(self, node_id):
        """The component right-clicked, with the rest of the selection when
        it is one of several selected."""
        selected = self.selected_ids()
        return selected if node_id in selected else [node_id]

    def cast_shapes(self, node_ids):
        """The geometry these components hand on, ready to be cast."""
        shapes = []
        for nid in node_ids:
            result = self.results.get(nid)
            if result is None:
                continue
            for port in self.graph.nodes[nid].component.outputs:
                if port.kind in GEOMETRY_KINDS or port.kind == "any":
                    # only what it carries that is geometry can be cast; a
                    # group stays one, to be one of the model's groups
                    shapes.extend(v for v in result.outputs.get(port.name, [])
                                  if wyrm.fits("geometry", v))
        return shapes

    def cast(self, node_id):
        """Ask for a layer, and whether to group, then cast."""
        node_ids = self._casting(node_id)
        shapes = self.cast_shapes(node_ids)
        if not shapes:
            return []
        dialog = CastDialog(self.window.scene.layers,
                            len(wyrm.shapes_in(shapes)),
                            bool(self.window.cfg.get("wyrm_cast_group",
                                                     default=False)), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return []
        group = dialog.group.isChecked()
        if len(shapes) > 1:
            self.window.cfg.set("wyrm_cast_group", group)
        return self.cast_into(node_ids, dialog.layer_id(), group)

    def cast_into(self, node_ids, layer_id, group=False):
        """Cast onto a layer, as one undo step: the objects are the model's
        from then on, and no longer follow the graph."""
        shapes = self.cast_shapes(node_ids)
        if not shapes:
            return []
        if self.window.processor.busy:
            self.status.setText("Finish or cancel the active command first")
            return []
        from ...core.level import LevelShape
        from ...core.mesh import MeshShape
        from ...core.text_object import TextShape
        from ...script_runtime import isolated_copy
        scene = self.window.scene
        self.window.history.checkpoint("Wyrm: Cast", "model")
        def model_copy(shape):
            # a mesh goes in as flat triangles, the way the graph shows it,
            # lettering as text to edit, not as its outlines, and a level
            # mark as one that still follows its point
            if isinstance(shape, MeshShape):
                return wyrm.faceted(shape)
            if isinstance(shape, (TextShape, LevelShape)):
                return shape.copy()
            return isolated_copy(shape)
        placed = _grouped_shapes(shapes)
        if group and len(placed) > 1:
            # one group round all of it, the graph's groups kept inside
            outer = uuid.uuid4().hex[:8]
            placed = [(shape, grouped_in(outer, gid))
                      for shape, gid in placed]
        with scene.batched():
            objects = [scene.add(model_copy(shape), layer_id=layer_id)
                       for shape, _gid in placed]
            for obj, (_shape, gid) in zip(objects, placed):
                if gid:
                    scene.update(obj.id, group_id=gid)
        ids = [obj.id for obj in objects]
        self.window.selection.set(ids)
        said = f"{len(ids)} object" + ("" if len(ids) == 1 else "s")
        where = scene.layers.full_path(layer_id)
        self.window.command_line.echo(
            f"Wyrm cast {said} onto {where}"
            + (", grouped" if group and len(ids) > 1 else ""))
        self.status.setText(f"Cast {said}")
        return objects

    def type_panel(self, item):
        """A field over a panel to type its text into; a panel that shows
        what is wired into it has nothing of its own to type."""
        if self.graph.input_values(item.node.id, item.inputs[0].port,
                                   self.results)[1]:
            self.status.setText("It shows what comes in: take the wire "
                                "away to type into it")
            return None
        view = self.canvas
        field = PanelField(item.node.params.get("text", ""), view.viewport())
        field.setGeometry(view.mapFromScene(
            item.mapToScene(item.panel_area())).boundingRect())
        field.show()
        field.setFocus()
        self.panel_field = field

        def done(keep):
            if self.panel_field is not field:
                return
            self.panel_field = None
            if keep and field.toPlainText() != item.node.params.get("text"):
                item.node.params["text"] = field.toPlainText()
                item.update()
                self.changed()
            field.deleteLater()
            view.setFocus()

        field.finished.connect(done)
        return field

    def rename(self, node_id, name):
        """A component's own name, shown beside its icon; empty, it has its
        component's again."""
        node = self.graph.nodes.get(node_id)
        if node is None:
            return
        before = node.title
        node.rename(name)
        if node.title == before:
            return
        item = self.canvas.node_items[node_id]
        item.relayout()
        item.set_result(item.result)
        self.changed()

    def align(self, how):
        """Line up the chosen components as the align bar's button `how`
        says, as one step."""
        chosen = self.canvas.chosen_items()
        if len(chosen) < 2:
            return
        boxes = [(i.x(), i.y(), i.width, i.height) for i in chosen]
        for item, (x, y) in zip(chosen, arranged(boxes, how)):
            item.setPos(x, y)
        self.canvas.align_bar.follow()
        self.changed()

    def set_vertical(self, vertical):
        """The graph turned to run top to bottom, or left to right again,
        as one step; new graphs start the same way."""
        self.window.cfg.set("wyrm_vertical", vertical)
        if vertical == self.graph.vertical:
            return
        nodes = self.graph.nodes
        items = self.canvas.node_items
        now = {nid: (n.x, n.y, items[nid].width, items[nid].height)
               for nid, n in nodes.items()}
        sizes = [node_size(n.component, n.params.get("flags"), n.title,
                           n.params, vertical)[1:] for n in nodes.values()]
        before, after = self._turned or (None, None)
        if now == after:
            # turned back with nothing changed: just as it was
            places = {nid: box[:2] for nid, box in before.items()}
        else:
            places = dict(zip(nodes, turned(list(now.values()), sizes,
                                            vertical)))
        chosen = self.selected_ids()
        self.graph.vertical = vertical
        for nid, node in nodes.items():
            self.canvas.remove_item(nid)
            node.x, node.y = places[nid]
            self.canvas.add_item(node).set_result(self.results.get(nid))
        self.canvas.sync_wires()
        self.canvas.sync_groups()
        for nid in chosen:
            items[nid].setSelected(True)
        self._turned = (now, {nid: (n.x, n.y, items[nid].width,
                                    items[nid].height)
                              for nid, n in nodes.items()})
        self.canvas.fit_all()
        self.record()

    def flip(self, node_id):
        """A Boolean Toggle switched to the other value."""
        node = self.graph.nodes[node_id]
        node.params["value"] = not node.params.get("value")
        self.canvas.node_items[node_id].update()
        self.changed()

    def pick_colour(self, node_id):
        """A Colour Swatch set with the colour picker, shown live while
        it is open and put back if it is cancelled."""
        from ..color_picker import get_color
        node = self.graph.nodes[node_id]
        start = node.params.get("value", wyrm.DEFAULT_SWATCH)

        def show(colour):
            node.params["value"] = start if colour is None else colour.name()
            self.canvas.node_items[node_id].update()
            self.solve()

        self._restoring = True       # the live colours are not undo steps
        try:
            colour = get_color(QColor(start), self, node.title, preview=show)
        finally:
            self._restoring = False
        if not colour.isValid() or colour.name() == start:
            return
        node.params["value"] = colour.name()
        self.canvas.node_items[node_id].update()
        self.changed()

    def pipe_menus(self, menu, node):
        """A Geometry Pipeline's layer and its types to take."""
        scene = self.window.scene
        layers = menu.addMenu("Layer")
        group = QActionGroup(layers)
        chosen = node.params.get("layer")
        for path in [None] + [scene.layers.full_path(layer.id)
                              for layer in scene.layers.all()]:
            action = layers.addAction("All layers" if path is None else path)
            action.setCheckable(True)
            action.setChecked(path == chosen)
            group.addAction(action)
            action.triggered.connect(
                lambda checked=False, p=path: self.set_pipe(node.id, layer=p))
        types = StayOpenMenu("Types", menu)
        menu.addMenu(types)
        for key, title in (("point", "Points"), ("curve", "Curves"),
                           ("brep", "Breps"), ("mesh", "Meshes")):
            action = types.addAction(title)
            action.setCheckable(True)
            action.setChecked(key in node.params.get("types", ()))
            action.triggered.connect(
                lambda on, k=key: self.set_pipe(node.id, kind=k, on=on))

    def set_pipe(self, node_id, layer=..., kind=None, on=True):
        """A Geometry Pipeline's layer (None: all of them), or one of its
        types taken or left."""
        params = self.graph.nodes[node_id].params
        if layer is not ...:
            params["layer"] = layer
        if kind is not None:
            kept = [t for t in params.get("types", []) if t != kind]
            params["types"] = [t for t in wyrm.PIPE_TYPES
                               if t in kept or (on and t == kind)]
        self.changed()

    def divide_menus(self, menu, node):
        """A Divide Curve's mode and whether it splits at corners."""
        modes = menu.addMenu("Mode")
        group = QActionGroup(modes)
        for key, title in wyrm.DIVIDE_MODES.items():
            action = modes.addAction(title)
            action.setCheckable(True)
            action.setChecked(node.params.get("mode", "count") == key)
            group.addAction(action)
            action.triggered.connect(
                lambda checked=False, k=key: self.set_divide(node.id, mode=k))
        corners = menu.addAction("Split at Corners")
        corners.setCheckable(True)
        corners.setChecked(bool(node.params.get("corners")))
        corners.setToolTip("Divide each segment on its own, so every "
                           "corner gets a point")
        corners.triggered.connect(
            lambda on: self.set_divide(node.id, corners=on))

    def set_divide(self, node_id, mode=None, corners=None):
        """A Divide Curve set to another mode, its wire moving along from
        Count to Length or back, or to split at corners or not."""
        params = self.graph.nodes[node_id].params
        if corners is not None:
            params["corners"] = corners
        if mode is not None:
            old = "N" if params.get("mode", "count") == "count" else "L"
            new = "N" if mode == "count" else "L"
            params["mode"] = mode
            if old != new:
                self.graph.wires = [
                    dataclasses.replace(w, input=new)
                    if (w.target, w.input) == (node_id, old) else w
                    for w in self.graph.wires]
        self.changed()

    def change_range(self, item):
        dialog = RangeDialog(item.node.params, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.set_range(item, *dialog.values())

    def set_range(self, item, low, high, places):
        # the decimal places are the ones the range was typed to
        wyrm.set_range(item.node.params, low, high)
        self.set_decimals(item, places)

    def type_value(self, item):
        """A field over the slider to type a value, or a range as 0.0-12."""
        view = self.canvas
        field = ValueField(item.value_text(), view.viewport())
        x0, _x1 = item._rail()
        area = QRectF(x0, 2, item.width - x0 - VALUE_GAP, NODE_HEIGHT - 4)
        field.setGeometry(view.mapFromScene(
            item.mapToScene(area)).boundingRect())
        field.show()
        field.setFocus()
        field.selectAll()
        self.value_field = field

        def close():
            field._done = True
            self.value_field = None
            field.deleteLater()
            view.setFocus()

        def commit(leaving):
            try:
                self.status.objectName()
            except RuntimeError:
                return               # Wyrm closed while the field was open
            if self.canvas.node_items.get(item.node.id) is not item:
                close()              # its component gone, by undo or delete
                return
            try:
                wyrm.type_into_slider(item.node.params, field.text())
            except (ValueError, WyrmError):
                if leaving:
                    close()
                    return
                self.status.setText("Type a number such as 5, or a range "
                                    "such as 0.0-12")
                field.selectAll()
                return
            self.status.setText("")
            item.set_result(item.result)
            self.changed()
            close()

        field.committed.connect(commit)
        field.cancelled.connect(close)
        return field

    def set_decimals(self, item, places):
        wyrm.set_decimals(item.node.params, places)
        item.set_result(item.result)
        self.changed()

    def start_placing(self, key):
        """A component clicked in the node bar waits on the cursor, its icon
        with a plus, until the canvas is clicked where it is to go; Escape
        or the right button puts it back."""
        self.placing = key
        self.canvas.viewport().setCursor(placing_cursor(
            COMPONENTS[key], self.graph.vertical))
        self.status.setText(f"Click on the canvas to place "
                            f"{COMPONENTS[key].title} · Esc to cancel")

    def stop_placing(self):
        if self.placing is None:
            return
        self.placing = None
        self.canvas.viewport().unsetCursor()
        self.status.setText("")

    def place(self, at):
        """The component waiting on the cursor, put down with its middle at
        `at`."""
        key = self.placing
        self.stop_placing()
        _labels, width, height = node_size(COMPONENTS[key],
                                           vertical=self.graph.vertical)
        return self.add_component(key, at - QPointF(width / 2, height / 2))

    def add_component(self, key, at=None, params=None):
        """A component on the canvas, at `at` or in the middle, set up
        with `params` when given, as one step."""
        if at is None:
            at = self.canvas.mapToScene(self.canvas.viewport().rect().center())
            _labels, width, _height = node_size(
                COMPONENTS[key], vertical=self.graph.vertical)
            at -= QPointF(width / 2, NODE_HEIGHT / 2)
        x, y = (at.x(), at.y()) if isinstance(at, QPointF) else at
        node = self.graph.add_node(key, x, y, params)
        self.show_canvas()
        self.canvas.add_item(node)
        self.changed()
        return node

    def pick(self, node_id, command="wyrmset"):
        """Set a component by picking in the model: objects with the usual
        selection, or for a Vector its two points."""
        self.picking = node_id
        self.window.activateWindow()
        self.window.run_command(command)

    def set_inputs(self, node_id, values):
        """Points picked in the model for inputs no wire feeds."""
        node = self.graph.nodes.get(node_id)
        if node is None:
            return
        node.params["set"] = {name: list(v) for name, v in values.items()}
        for name in values:
            # picked anew, it no longer holds what was internalized
            node.set_internal(name, None)
        self.solve()

    def set_references(self, node_id, ids):
        node = self.graph.nodes.get(node_id)
        if node is None:
            return
        node.params["refs"] = list(ids)
        node.set_internal("out", None)       # the model's objects again
        self.solve()

    def internalize(self, node_id):
        """A geometry component's objects kept as the graph's own copy."""
        try:
            count = self.graph.internalize(node_id, self.window.scene)
        except WyrmError as exc:
            self.status.setText(str(exc))
            return 0
        self.status.setText(f"Internalized {count} object"
                            + ("" if count == 1 else "s"))
        self.solve()
        return count

    def internalize_input(self, port):
        """What comes into an input kept as its own, the wires let go."""
        feeders = self._feeders(port.node_id, port.port.name)
        try:
            count = self.graph.internalize_input(port.node_id,
                                                 port.port.name, self.results)
        except WyrmError as exc:
            self.status.setText(str(exc))
            return 0
        self._drop_feeders(feeders)
        self.canvas.sync_wires()
        self.status.setText(f"Internalized {count} item"
                            + ("" if count == 1 else "s")
                            + f" into {port.port.name}")
        self.solve()
        return count

    def connect(self, source, output, target, input, add=False):
        """A wire into an input, in place of the one there, or with `add`
        beside it."""
        try:
            wire = self.graph.connect(source, output, target, input, add=add)
        except WyrmError as exc:
            self.status.setText(str(exc))
            return None
        self.canvas.sync_wires()
        self.changed()
        return wire

    def remove_wire(self, source, output, target, input):
        """Take away the wire from that output into that input: what a wire
        drawn over it with Ctrl does."""
        wire = self.graph.wire_between(source, output, target, input)
        if wire is None:
            self.status.setText("No wire runs there to take away")
            return False
        self.disconnect(wire)
        self.status.setText("Wire taken away")
        return True

    def move_wires(self, wires, port_item):
        """Ctrl+Shift-drag: the wires at one port moved onto `port_item`."""
        try:
            count = self.graph.move_wires(wires, port_item.node_id,
                                          port_item.port.name,
                                          port_item.is_output)
        except WyrmError as exc:
            self.status.setText(str(exc))
            self.canvas.sync_wires()
            return 0
        self.canvas.sync_wires()
        self.changed()
        self.status.setText(f"Moved {count} wire" + ("" if count == 1 else "s")
                            + f" to {port_item.port.name}")
        return count

    def disconnect(self, wire):
        self.graph.disconnect(wire)
        self.canvas.sync_wires()
        self.changed()

    def wire_into(self, port_item):
        for wire in reversed(self.graph.wires):
            if (wire.target == port_item.node_id
                    and wire.input == port_item.port.name):
                return wire
        return None

    def remove_nodes(self, node_ids):
        for nid in node_ids:
            self.graph.remove_node(nid)
            self.canvas.remove_item(nid)
        self.canvas.sync_wires()
        self.canvas.sync_groups()
        self.changed()

    def selected_ids(self):
        return [i.node.id for i in self.canvas.scene().selectedItems()
                if isinstance(i, NodeItem)]

    def copy_selected(self):
        """The selected components and the wires between them, onto the
        clipboard."""
        ids = self.selected_ids()
        if not ids:
            return False
        data = QMimeData()
        data.setData(CLIPBOARD, json.dumps(self.graph.part(ids)).encode())
        QApplication.clipboard().setMimeData(data)
        self.status.setText(f"Copied {len(ids)} component"
                            + ("" if len(ids) == 1 else "s"))
        return True

    def paste(self):
        """What was copied, under the cursor if it is over the canvas, a
        step down and right of where it was if not."""
        mime = QApplication.clipboard().mimeData()
        if mime is None or not mime.hasFormat(CLIPBOARD):
            return []
        try:
            part = json.loads(bytes(mime.data(CLIPBOARD)).decode())
        except ValueError:
            return []
        nodes = part.get("nodes", [])
        if not nodes:
            return []
        left = min(n.get("x", 0.0) for n in nodes)
        top = min(n.get("y", 0.0) for n in nodes)
        cursor = self.canvas.mapFromGlobal(QCursor.pos())
        if self.canvas.viewport().rect().contains(cursor):
            at = self.canvas.mapToScene(cursor)
            dx, dy = at.x() - left, at.y() - top
        else:
            dx = dy = PASTE_STEP
        return self._place(part, dx, dy)

    def duplicate(self, node_ids, dx=0.0, dy=0.0):
        """Copies of components where they stand, wired among themselves."""
        return self._place(self.graph.part(node_ids), dx, dy)

    def _place(self, part, dx, dy):
        fresh = self.graph.paste(part, dx, dy)
        self.canvas.scene().clearSelection()
        for nid in fresh:
            self.canvas.add_item(self.graph.nodes[nid]).setSelected(True)
        self.canvas.sync_wires()
        self.canvas.sync_groups()
        self.solve()
        return fresh

    def group_menu(self, group):
        """A group's name to type, empty while it has none, and Ungroup."""
        menu = QMenu(self)
        field = NameField(group.name())
        field.setPlaceholderText("Name the group")
        field.setToolTip("Its name, written over it: type one, Enter to keep "
                         "it; left empty, it has none")
        named = QWidgetAction(menu)
        named.setDefaultWidget(field)
        menu.addAction(named)
        field.editingFinished.connect(
            lambda: self.name_group(group.group_id, field.text()))
        field.returnPressed.connect(menu.close)
        menu.addSeparator()
        # the components chosen, put in this group too
        chosen = [nid for nid in self.selected_ids()
                  if nid not in self.graph.groups.get(group.group_id, [])]
        add = menu.addAction("Add to Group",
                             lambda: self.add_to_group(group.group_id, chosen))
        add.setEnabled(bool(chosen))
        add.setToolTip("Put the selected components in this group too")
        menu.addAction("Ungroup", lambda: self.ungroup(group.group_id))
        menu.name_field = field
        return menu

    def name_group(self, group_id, name):
        """A group's name, written over it; empty, it has none."""
        before = self.graph.group_names.get(group_id, "")
        if (name or "").strip() == before:
            return
        self.graph.name_group(group_id, name)
        item = self.canvas.group_items.get(group_id)
        if item is not None:
            item.refit()            # its name widens it
        self.changed()

    def add_to_group(self, group_id, node_ids):
        if not self.graph.add_to_group(group_id, node_ids):
            return
        self.canvas.sync_groups()
        self.changed()

    def ungroup(self, group_id):
        self.graph.ungroup(group_id)
        self.canvas.sync_groups()
        self.changed()

    def group_selected(self):
        """The selected components in a group of their own."""
        if self.graph.group(self.selected_ids()) is None:
            return
        self.canvas.sync_groups()
        self.changed()

    def ungroup_selected(self):
        """The chosen group ended, or those of the selected components."""
        chosen = self.canvas.chosen_group
        gids = ({chosen.group_id} if chosen is not None else
                {self.graph.group_of(nid) for nid in self.selected_ids()})
        gids.discard(None)
        if not gids:
            return
        for gid in gids:
            self.graph.ungroup(gid)
        self.canvas.sync_groups()
        self.changed()

    def remove_selected(self):
        if self.canvas.chosen_group is not None:
            # Delete on a group's background ends the grouping, and only that
            self.ungroup_selected()
            return
        selected = self.canvas.scene().selectedItems()
        for wire in [i.wire for i in selected if isinstance(i, WireItem)]:
            self.graph.disconnect(wire)
        self.remove_nodes([i.node.id for i in selected
                           if isinstance(i, NodeItem)])

    def set_preview(self, node_id, shown):
        self.graph.nodes[node_id].preview = shown
        self.canvas.node_items[node_id].update()
        self.changed()

    def hide(self, node_ids=None):
        """Take these components out of the viewports: the selection if
        none are named."""
        self._set_hidden(self.selected_ids() if node_ids is None
                         else node_ids, True)

    def show_hidden(self, node_ids=None):
        """Put these components back in the viewports. With none named, the
        selection, or every hidden one when nothing is selected, as Show
        does for the model's objects."""
        if node_ids is None:
            node_ids = self.selected_ids() or list(self.graph.nodes)
        self._set_hidden(node_ids, False)

    def _set_hidden(self, node_ids, hidden):
        items = [self.canvas.node_items[nid] for nid in node_ids]
        items = [item for item in items
                 if item.can_hide() and item.is_hidden() != hidden]
        if not items:
            return
        for item in items:
            item.node.preview = not hidden
            item.update()
        self.status.setText(("Hidden" if hidden else "Shown")
                            + f" {len(items)} component"
                            + ("" if len(items) == 1 else "s"))
        self.changed()

    # ------------------------------------------------------------- solving

    def changed(self):
        # a step for Ctrl+Z at once, so two changes in quick succession
        # stay two steps
        self.record()
        # At most one solve per tick, not one once the changes stop: a
        # slider dragged without a pause has to show while it moves.
        if not self._timer.isActive():
            self._timer.start()

    def solve(self):
        self._timer.stop()
        self.results = self.graph.solve(self.window.scene)
        self._show_extra_inputs()
        for nid, item in self.canvas.node_items.items():
            item.set_result(self.results.get(nid))
        self.canvas.style_wires(self.results)
        self.shapes = self.graph.preview_shapes(self.results)
        self._show_preview()
        self.status.setText("")
        self.record()

    # ------------------------------------------------------------ undo, redo

    def record(self):
        """A step for Ctrl+Z when the graph is not as it was after the last
        one. A knob still being dragged is not a step yet: the drag as a
        whole is, when it is let go."""
        if not hasattr(self, "_undo") or self._restoring:
            return
        if any(item.mid_drag for item in self.canvas.node_items.values()):
            return
        now = self.graph.to_dict()
        if now == self._state:
            return
        self._undo.append(self._state)
        del self._undo[:-UNDO_STEPS]
        self._redo.clear()
        self._state = now

    def forget_steps(self):
        """A graph opened or begun anew starts a history of its own."""
        self._undo, self._redo = [], []
        self._state = self.graph.to_dict()

    def undo(self):
        return self._step(self._undo, self._redo, "Undone")

    def redo(self):
        return self._step(self._redo, self._undo, "Redone")

    def _step(self, source, target, said):
        self.record()                # a change not yet a step becomes one
        if not source:
            self.status.setText("Nothing to " + said[:-2].lower())
            return False
        target.append(self._state)
        self._state = source.pop()
        self._restoring = True
        try:
            self.load(self._state)
        finally:
            self._restoring = False
        self.status.setText(said)
        return True

    def set_active(self, active: bool):
        """A closed editor shows nothing in the model."""
        self.active = active
        self._show_preview()

    def _selection_changed(self):
        try:
            self._show_preview()
        except RuntimeError:
            pass                     # the window this belonged to is gone

    def _show_extra_inputs(self):
        """A component whose extra inputs came or went is drawn anew with
        the inputs it has now, its wires with it."""
        rebuilt = False
        for nid, item in list(self.canvas.node_items.items()):
            node = self.graph.nodes.get(nid)
            if node is None:
                continue
            names = [p.name for p in node.component.inputs]
            if [port.port.name for port in item.inputs] == names:
                continue
            chosen = item.isSelected()
            self.canvas.remove_item(nid)
            self.canvas.add_item(node).setSelected(chosen)
            rebuilt = True
        if rebuilt:
            self.canvas.sync_wires()
            self.canvas.sync_groups()    # taller or shorter: round it again

    def _show_preview(self):
        """The graph in the model: violet, and what the selected components
        make in green instead, hidden ones too, so the selection shows.
        What a Custom Preview shows is drawn in its own style, and not in
        violet as well."""
        scene = self.window.scene
        chosen = set(self.selected_ids()) if self.active else set()
        others = set(self.graph.nodes) - chosen
        styled = (self.graph.styled(self.results, only=others)
                  if self.active else [])
        styled_picked = (self.graph.styled(self.results, only=chosen,
                                           hidden=True) if chosen else [])
        # what a Custom Preview takes is its own to show, or, hidden, to
        # keep out of the viewports, not left to the violet preview
        covered = {id(source) for _drawn, _style, source
                   in self.graph.styled(self.results, hidden=True)}
        shown = [s for s in self.graph.preview_shapes(self.results,
                                                      only=others)
                 if id(s) not in covered]
        picked = (self.graph.preview_shapes(self.results, only=chosen,
                                            hidden=True) if chosen else [])
        picked += [drawn for drawn, _style, _source in styled_picked]
        scene.wyrm_preview = (self.meshes.overlay(shown)
                               if self.active and shown else None)
        scene.wyrm_selected = (self.selected_meshes.overlay(picked)
                                if picked else None)
        by_style = {}
        for drawn, style, _source in styled:
            by_style.setdefault(style, []).append(drawn)
        scene.wyrm_styled = [
            (arrays, style) for arrays, style in zip(
                self.styled_meshes.overlays(list(by_style.values())),
                by_style)] or None
        for viewport in self.window.all_viewports():
            viewport.update()

    # --------------------------------------------------------- persistence

    def _empty(self) -> dict:
        """A new graph, running the way last chosen."""
        return ({"flow": "vertical"}
                if self.window.cfg.get("wyrm_vertical", default=False)
                else {})

    def load(self, data: dict):
        if hasattr(self, "pages"):
            self.show_canvas()
        for nid in list(self.canvas.node_items):
            self.canvas.remove_item(nid)
        for item in self.canvas.wire_items:
            self.canvas.scene().removeItem(item)
        self.canvas.wire_items = []
        self.graph = Graph.from_dict(data)
        if data.get("nodes"):
            self.left = None
        for node in self.graph.nodes.values():
            self.canvas.add_item(node)
        self.canvas.sync_wires()
        self.canvas.sync_groups()
        self.solve()

    def _show_view(self, view):
        """The view a file was saved with, or else all its components; once
        more when the canvas has its size, as a hidden one has none yet."""
        if not self.graph.nodes:
            return
        graph = self.graph

        def show():
            if self.graph is graph and not self.canvas.set_view(view):
                self.canvas.fit_all()
        show()
        QTimer.singleShot(0, show)

    def new_graph(self):
        self._example = None
        self.load(self._empty())
        self.set_path(None)
        self.forget_steps()

    def set_path(self, path):
        """The file Save writes to, named in the Wyrm window's title."""
        self.path = path
        dock = self.parentWidget()
        if isinstance(dock, QDockWidget):
            dock.setWindowTitle("Wyrm" if path is None
                                else f"Wyrm · {os.path.basename(path)}")

    def save_graph(self):
        """Into the graph's own file once it has one, asking only before."""
        if self.path and os.path.exists(self.path):
            return self._write(self.path)
        return self.save_graph_as()

    def save_graph_as(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Wyrm Graph", self.path or "", "Wyrm graph (*.wyrm)")
        if not path:
            return False
        return self._write(path)

    def _write(self, path):
        try:
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(self._with_view(), fh, indent=1)
        except OSError as exc:
            self.status.setText(f"Could not save: {exc}")
            return False
        self.set_path(path)
        self._remember(path)
        self.status.setText(f"Saved {os.path.basename(path)}")
        return True

    def open_graph(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open Wyrm Graph", os.path.dirname(self.path or ""),
            "Wyrm graph (*.wyrm)")
        if path:
            self.open_path(path)

    def open_path(self, path):
        """A .wyrm file, from the dialog or double-clicked outside."""
        path = os.path.abspath(path)
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            self.status.setText(f"Could not open: {exc}")
            return False
        self.load(data if isinstance(data, dict) else {})
        self._example = None
        self._show_view(data.get("view") if isinstance(data, dict) else None)
        from ...examples import is_example
        if is_example(path):
            # a copy to work on: Save asks where, the shipped file stays
            self.set_path(None)
            self._example = self.graph.to_dict()
        else:
            self.set_path(path)
            self._remember(path)
        self.forget_steps()
        return True

    # ---------------------------------------------------------- start page

    def recent(self):
        """The .wyrm files last saved or opened, newest first, those still
        there. An example has a card of its own already."""
        from ...examples import is_example
        paths = self.window.cfg.get("wyrm_recent", default=[])
        return [p for p in paths if isinstance(p, str) and os.path.exists(p)
                and not is_example(p)]

    def _remember(self, path):
        from ...examples import is_example
        if is_example(path):
            return
        from ...utils.config import push_recent
        self.window.cfg.set("wyrm_recent", push_recent(
            self.window.cfg.get("wyrm_recent", default=[]), path))

    def show_start(self):
        """A new graph, the graph being worked on and the recent ones, as
        cards. The graph being worked on
        is offered to continue only when it is not its file's as saved:
        then the file's own card is the same thing."""
        current = (self.graph.to_dict()
                   if self.graph.nodes and self.unsaved() else None)
        if current is None and not self.graph.nodes and self.left:
            data, path = self.left
            if (path is None or not os.path.exists(path)
                    or _without_view(read_graph(path))
                    != _without_view(data)):
                current = data
        self.start.fill(current, self.recent())
        self.pages.setCurrentWidget(self.start)
        self.start.setFocus()
        return True

    def unsaved(self):
        """Whether the graph holds anything its file does not: never saved,
        its file gone, or changed since it was saved."""
        if self.path is None or not os.path.exists(self.path):
            return True
        saved = _without_view(read_graph(self.path))
        return saved != json.loads(json.dumps(self.graph.to_dict()))

    def _with_view(self) -> dict:
        """The graph as a file keeps it, with the view it is seen in."""
        data = self.graph.to_dict()
        data["view"] = self.canvas.view_state()
        return data

    def continue_graph(self):
        """The Continue card: the graph from the session before, loaded
        only now, or the one already being worked on."""
        if self.left is not None and not self.graph.nodes:
            data, path = self.left
            self.load(data)
            self._show_view(data.get("view"))
            self.set_path(path if path and os.path.exists(path) else None)
            self.forget_steps()
        self.show_canvas()

    def show_canvas(self):
        self.pages.setCurrentWidget(self.canvas)

    def starting(self):
        return self.pages.currentWidget() is self.start

    def eventFilter(self, obj, event):
        kind = event.type()
        if (kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape
                and getattr(self, "placing", None) is not None):
            self.stop_placing()
            return True
        # Ctrl+S, and Ctrl+Shift+S, typed anywhere in Wyrm save the graph,
        # not the model the main window would
        if kind in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress):
            save = save_key(event)
            if save is not None and self._holds(obj):
                if kind == QEvent.Type.KeyPress and save == "as":
                    self.save_graph_as()
                elif kind == QEvent.Type.KeyPress:
                    self.save_graph()
                event.accept()
                return True
            # in a text field they undo the typing, as they always do
            step = undo_key(event)
            if (step is not None and self._holds(obj)
                    and not isinstance(obj, QLineEdit)):
                if kind == QEvent.Type.KeyPress and step == "undo":
                    self.undo()
                elif kind == QEvent.Type.KeyPress:
                    self.redo()
                event.accept()
                return True
        if kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            flag = MODIFIER_OF.get(event.key())
            if flag is not None and not event.isAutoRepeat():
                mods = event.modifiers()
                # whether the key's own flag is in yet differs by platform
                mods = (mods | flag if kind == QEvent.Type.KeyPress
                        else mods & ~flag)
                self._modifiers_changed(mods)
        elif kind == QEvent.Type.ApplicationDeactivate:
            # let go in another program, a key would stay held here
            self._modifiers_changed(Qt.KeyboardModifier.NoModifier)
        return False

    def _holds(self, obj):
        """Whether a widget is Wyrm's: the editor or anything in it, the
        search and the value field that float above it included."""
        try:
            floating = (getattr(self, "search", None),
                        getattr(self, "value_field", None))
            return isinstance(obj, QWidget) and (
                obj is self or self.isAncestorOf(obj)
                or any(obj is f for f in floating if f is not None))
        except RuntimeError:
            return False

    def _modifiers_changed(self, mods):
        try:
            self.canvas.scene().modifiers_changed(mods)
        except RuntimeError:
            pass        # the window this belonged to is gone

    def shutdown(self):
        QApplication.instance().removeEventFilter(self)
        # a graph from before that was never continued stays as it was
        if self.left is None or self.graph.nodes:
            self.window.cfg.set("wyrm_graph", self._with_view())
            self.window.cfg.set("wyrm_path", self.path)
        self.set_active(False)
