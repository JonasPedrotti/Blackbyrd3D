"""The Structure panel: the drawing's blocks and groups as a tree.

A placed block is a group whose own pieces all belong to one block
definition, and a sub-assembly is a group inside it (see
core/scene.py's group chains). The tree is drawn from those, so a STEP
assembly arrives here as the CAD program's tree, and a click on a row
selects what the row stands for, the way a click in a pane would.
"""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QLineEdit, QMenu, QStyle,
    QStyleOptionViewItem, QStyledItemDelegate, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget, QApplication,
)

from ..core.scene import GROUP_SEP, group_chain
from . import theme
from .layers_panel import _INHERITED_ROLE, _SwitchDelegate

_NAME_COL = 0
_VISIBLE_COL = 1
_LOCK_COL = 2
_SWITCH_COLS = (_VISIBLE_COL, _LOCK_COL)

_KEY_ROLE = Qt.ItemDataRole.UserRole
_COUNT_ROLE = Qt.ItemDataRole.UserRole + 10

_LOOSE = "loose"


class _Node:
    """One group in the tree: the groups inside it and its own objects."""

    def __init__(self, key: str):
        self.key = key
        self.kids: dict[str, _Node] = {}
        self.objs: list = []
        self.block_id: str | None = None
        self.label = "Group"

    def all_objs(self) -> list:
        out = list(self.objs)
        for kid in self.kids.values():
            out.extend(kid.all_objs())
        return out


def build_tree(scene) -> tuple[list[_Node], list]:
    """(the top-level groups, the objects in no group), each in drawing
    order, every group named after the block it places."""
    top: dict[str, _Node] = {}
    loose = []
    for o in scene.all():
        chain = group_chain(o.group_id)
        if not chain and o.block_id:
            # a block placed without a group of its own is one all the same
            chain = [f"block-{o.id}"]
        if not chain:
            loose.append(o)
            continue
        level = top
        node = None
        for depth in range(len(chain)):
            key = GROUP_SEP.join(chain[:depth + 1])
            node = level.get(key)
            if node is None:
                node = level[key] = _Node(key)
            level = node.kids
        node.objs.append(o)
    roots = list(top.values())
    seen: dict[str, int] = {}
    stack = list(reversed(roots))
    order = []
    while stack:
        node = stack.pop()
        order.append(node)
        stack.extend(reversed(list(node.kids.values())))
    for node in order:
        ids = {o.block_id for o in node.objs}
        if len(ids) == 1:
            bid = next(iter(ids))
            if bid in scene.block_defs:
                node.block_id = bid
                seen[bid] = seen.get(bid, 0) + 1
    numbered: dict[str, int] = {}
    for node in order:
        if node.block_id is None:
            continue
        name = scene.block_defs[node.block_id]["name"]
        if seen[node.block_id] > 1:
            numbered[node.block_id] = numbered.get(node.block_id, 0) + 1
            name = f"{name} #{numbered[node.block_id]}"
        node.label = name
    return roots, loose


def _object_label(obj) -> str:
    return obj.name or obj.kind.capitalize()


class _NameDelegate(QStyledItemDelegate):
    """The name, and how many objects the row holds at the far end, muted."""

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(theme.LIST_ROW_HEIGHT)
        return size

    def paint(self, painter, option, index):
        n = index.data(_COUNT_ROLE)
        if not n:
            super().paint(painter, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style() if opt.widget is not None \
            else QApplication.style()
        back = QStyleOptionViewItem(opt)
        back.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, back,
                          painter, opt.widget)
        rect = option.rect
        painter.save()
        font = QFont("monospace")
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPixelSize(11)
        painter.setFont(font)
        text = str(n)
        count_w = painter.fontMetrics().horizontalAdvance(text) + 12
        painter.setPen(QColor(theme.TEXT_MUTED))
        painter.drawText(QRect(rect.right() - count_w, rect.y(),
                               count_w - 6, rect.height()),
                         Qt.AlignmentFlag.AlignRight
                         | Qt.AlignmentFlag.AlignVCenter, text)
        painter.restore()
        front = QStyleOptionViewItem(opt)
        front.rect = rect.adjusted(0, 0, -count_w, 0)
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, front,
                          painter, opt.widget)


class _StructureTree(QTreeWidget):
    """A click on a switch flips it and leaves the selection as it was."""

    def mouseReleaseEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        if index.isValid() and index.column() in _SWITCH_COLS:
            mode = self.selectionMode()
            self.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
            try:
                super().mouseReleaseEvent(event)
            finally:
                self.setSelectionMode(mode)
            return
        super().mouseReleaseEvent(event)


class StructurePanel(QWidget):
    """Blocks and groups as a tree, picked together with the panes.

    `run_command`, when given, runs a command by name for the row menu's
    zoom, isolate and explode, on what the row has just selected.
    """

    def __init__(self, scene, history, selection, run_command=None,
                 parent=None):
        super().__init__(parent)
        self.scene = scene
        self.history = history
        self.selection = selection
        self.run_command = run_command
        self._updating = False
        self._in_item_change = False
        self._expanded: set[str] = set()
        self._signature = None
        self._nodes: dict[str, _Node] = {}

        self.search = QLineEdit()
        self.search.setPlaceholderText("Filter by name")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)

        self.tree = _StructureTree()
        self.tree.setColumnCount(3)
        self.tree.setHeaderLabels(["Name", "Visible", "Locked"])
        self.tree.setHeaderHidden(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setIndentation(12)
        self.tree.setUniformRowHeights(True)
        self.tree.setStyleSheet("QTreeWidget { border: none; }")
        self.tree.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection)
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(24)
        header.setSectionResizeMode(_NAME_COL, QHeaderView.ResizeMode.Stretch)
        for column in _SWITCH_COLS:
            header.resizeSection(column, 26)
        self.tree.setItemDelegateForColumn(_NAME_COL, _NameDelegate(self.tree))
        self.tree.setItemDelegateForColumn(
            _VISIBLE_COL, _SwitchDelegate("visible", self.tree))
        self.tree.setItemDelegateForColumn(
            _LOCK_COL, _SwitchDelegate("locked", self.tree))
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._row_menu)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.itemSelectionChanged.connect(self._picked_in_tree)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        self.tree.itemExpanded.connect(
            lambda item: self._expanded.add(self._key(item)))
        self.tree.itemCollapsed.connect(
            lambda item: self._expanded.discard(self._key(item)))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.search)
        layout.addWidget(self.tree, 1)

        scene.add_listener(self._scene_changed, kinds=("objects", "layers"))
        selection.add_listener(self._selection_changed)
        self.rebuild()

    # -- drawing the tree --

    def _structure_signature(self):
        scene = self.scene
        return (tuple((o.id, o.name, o.group_id, o.block_id, o.visible,
                       o.locked, o.layer_id) for o in scene.all()),
                tuple((k, v["name"]) for k, v in scene.block_defs.items()),
                tuple((la.id, la.visible, la.locked, la.parent)
                      for la in scene.layers.all()))

    def _scene_changed(self):
        """A gumball drag notifies on every step and changes nothing here,
        so the tree is only drawn again when what it shows has changed."""
        if self._structure_signature() != self._signature:
            self.rebuild()

    def rebuild(self):
        if self._in_item_change:
            QTimer.singleShot(0, self.rebuild)
            return
        was_updating = self._updating
        self._updating = True
        try:
            scroll = self.tree.verticalScrollBar().value()
            self._signature = self._structure_signature()
            self.tree.clear()
            self._nodes = {}
            roots, loose = build_tree(self.scene)
            for node in roots:
                self._add_node(node, None)
            if loose:
                item = self._row(_LOOSE, "Loose objects", loose, None)
                for o in loose:
                    self._add_object(o, item)
            for item in self._all_items():
                item.setExpanded(self._key(item) in self._expanded)
            self._show_selection()
            self._filter(self.search.text())
            self.tree.doItemsLayout()
            self.tree.verticalScrollBar().setValue(scroll)
        finally:
            self._updating = was_updating

    def _row(self, key, label, objs, parent):
        item = QTreeWidgetItem([label, "", ""])
        item.setData(_NAME_COL, _KEY_ROLE, key)
        item.setData(_NAME_COL, _COUNT_ROLE, len(objs))
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        self._set_switches(item, objs)
        if parent is None:
            self.tree.addTopLevelItem(item)
        else:
            parent.addChild(item)
        return item

    def _set_switches(self, item, objs):
        shown = [o.visible for o in objs]
        locked = [o.locked for o in objs]
        for column, states, on_tip, off_tip in (
                (_VISIBLE_COL, shown, "Visible: click to hide",
                 "Hidden: click to show"),
                (_LOCK_COL, locked, "Locked: click to unlock",
                 "Unlocked: click to lock")):
            every = bool(states) and all(states)
            item.setCheckState(column, Qt.CheckState.Checked if every
                               else Qt.CheckState.Unchecked)
            mixed = any(states) and not every
            item.setData(column, _INHERITED_ROLE, mixed)
            item.setToolTip(column, on_tip if every else (
                "Partly: click to set for all" if mixed else off_tip))

    def _add_node(self, node, parent):
        objs = node.all_objs()
        item = self._row(node.key, node.label, objs, parent)
        self._nodes[node.key] = node
        if node.block_id is not None:
            font = item.font(_NAME_COL)
            font.setBold(True)
            item.setFont(_NAME_COL, font)
            item.setToolTip(_NAME_COL, "Block: "
                            + self.scene.block_defs[node.block_id]["name"])
        else:
            item.setToolTip(_NAME_COL, "Group")
        for kid in node.kids.values():
            self._add_node(kid, item)
        for o in node.objs:
            self._add_object(o, item)
        return item

    def _add_object(self, obj, parent):
        item = QTreeWidgetItem([_object_label(obj), "", ""])
        item.setData(_NAME_COL, _KEY_ROLE, "o:" + obj.id)
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setToolTip(_NAME_COL, f"{obj.kind.capitalize()}, double-click "
                                   "to rename")
        self._set_switches(item, [obj])
        if not self.scene.layers.is_visible(obj.layer_id):
            item.setForeground(_NAME_COL, QColor(theme.TEXT_MUTED))
        parent.addChild(item)
        return item

    def _all_items(self):
        stack = [self.tree.topLevelItem(i)
                 for i in range(self.tree.topLevelItemCount())]
        out = []
        while stack:
            item = stack.pop()
            out.append(item)
            stack.extend(item.child(i) for i in range(item.childCount()))
        return out

    def _filter(self, text):
        """Show the rows whose name holds the text, and the rows above
        them, so a match is seen where it sits."""
        needle = text.strip().lower()

        def walk(item) -> bool:
            kids = [walk(item.child(i)) for i in range(item.childCount())]
            hit = not needle or needle in item.text(_NAME_COL).lower()
            # a matching row shows all it holds
            if hit and needle:
                for i in range(item.childCount()):
                    _unhide(item.child(i))
            keep = hit or any(kids)
            item.setHidden(not keep)
            if needle and any(kids):
                item.setExpanded(True)
            return keep

        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))
        if not needle:
            for item in self._all_items():
                item.setExpanded(self._key(item) in self._expanded)

    # -- what a row stands for --

    def _key(self, item) -> str:
        return item.data(_NAME_COL, _KEY_ROLE)

    def objects_of(self, item) -> list:
        key = self._key(item)
        if key.startswith("o:"):
            obj = self.scene.get(key[2:])
            return [obj] if obj is not None else []
        if key == _LOOSE:
            return [o for o in self.scene.all() if not o.group_id
                    and not o.block_id]
        node = self._nodes.get(key)
        return node.all_objs() if node is not None else []

    def _picked_objects(self) -> list:
        seen = {}
        for item in self.tree.selectedItems():
            for o in self.objects_of(item):
                seen[o.id] = o
        return list(seen.values())

    # -- picking, both ways --

    def _picked_in_tree(self):
        if self._updating:
            return
        ids = [o.id for o in self._picked_objects()
               if self.scene.is_selectable(o.id)]
        self._updating = True
        try:
            self.selection.set(ids)
        finally:
            self._updating = False

    def _selection_changed(self):
        if self._updating:
            return
        self._updating = True
        try:
            self._show_selection()
        finally:
            self._updating = False

    def _show_selection(self):
        """Light up the rows the selection makes whole: a group all of
        whose objects are picked is one row, not each of its objects."""
        picked = set(self.selection.ids)
        self.tree.clearSelection()
        if not picked:
            return
        first = None

        def walk(item):
            nonlocal first
            ids = {o.id for o in self.objects_of(item)}
            if ids and ids <= picked:
                item.setSelected(True)
                parent = item.parent()
                while parent is not None:
                    parent.setExpanded(True)
                    self._expanded.add(self._key(parent))
                    parent = parent.parent()
                if first is None:
                    first = item
                return
            if ids & picked:
                for i in range(item.childCount()):
                    walk(item.child(i))

        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))
        if first is not None:
            self.tree.scrollToItem(first)

    # -- switches and names --

    def _item_changed(self, item, column):
        if self._updating:
            return
        self._in_item_change = True
        try:
            if column in _SWITCH_COLS:
                self._flip(item, column)
            elif column == _NAME_COL:
                self._renamed(item)
        finally:
            self._in_item_change = False

    def _flip(self, item, column):
        """A switch in the selection switches every picked row; one
        outside it switches only its own."""
        on = item.checkState(column) == Qt.CheckState.Checked
        rows = self.tree.selectedItems()
        if item not in rows:
            rows = [item]
        ids = {o.id for row in rows for o in self.objects_of(row)}
        field = "visible" if column == _VISIBLE_COL else "locked"
        self.history.checkpoint("hide" if field == "visible" and not on
                                else "show" if field == "visible"
                                else "lock" if on else "unlock")
        self.scene.update_many(ids, **{field: on})

    def _double_clicked(self, item, column):
        if column != _NAME_COL or not self._key(item).startswith("o:"):
            return
        self._updating = True
        try:
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
        finally:
            self._updating = False
        self.tree.editItem(item, _NAME_COL)

    def _renamed(self, item):
        obj = self.scene.get(self._key(item)[2:])
        text = item.text(_NAME_COL).strip()
        if obj is None or not text or text == obj.name:
            return
        self.history.checkpoint("rename")
        self.scene.update(obj.id, name=text)

    # -- the row menu --

    def _row_menu(self, point):
        item = self.tree.itemAt(point)
        if item is None:
            return
        if not item.isSelected():
            self.tree.clearSelection()
            item.setSelected(True)
        menu = QMenu(self)
        node = self._nodes.get(self._key(item))
        if self.run_command is not None:
            menu.addAction("Zoom to selection",
                           lambda: self.run_command("zoomselected"))
            menu.addAction("Isolate", lambda: self.run_command("isolate"))
            if node is not None and node.block_id is not None:
                menu.addAction("Explode block",
                               lambda: self.run_command("explodeblock"))
        if node is not None and node.block_id is not None:
            name = self.scene.block_defs[node.block_id]["name"]
            menu.addAction(f"Select all '{name}'",
                           lambda: self.select_instances(node.block_id))
        if not menu.isEmpty():
            menu.exec(self.tree.viewport().mapToGlobal(point))

    def select_instances(self, block_id):
        """Pick every placed copy of a block definition."""
        rows = [item for item in self._all_items()
                if (node := self._nodes.get(self._key(item))) is not None
                and node.block_id == block_id]
        self.tree.clearSelection()
        self._updating = True
        try:
            for item in rows:
                item.setSelected(True)
        finally:
            self._updating = False
        self._picked_in_tree()
        self._selection_changed()


def _unhide(item):
    item.setHidden(False)
    for i in range(item.childCount()):
        _unhide(item.child(i))
