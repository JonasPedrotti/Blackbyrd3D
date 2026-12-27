"""The Structure panel: the drawing's blocks and groups as a tree.

A placed block is a group whose own pieces all belong to one block
definition, and a sub-assembly is a group inside it (see
core/scene.py's group chains). The tree is drawn from those, so a STEP
assembly arrives here as the CAD program's tree, and a click on a row
selects what the row stands for, the way a click in a pane would.
"""

from __future__ import annotations

import os

from PySide6.QtCore import QRect, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QIcon, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QLineEdit, QMenu, QStyle,
    QStyleOptionViewItem, QStyledItemDelegate, QTreeWidget, QTreeWidgetItem,
    QVBoxLayout, QWidget, QApplication,
)

from ..core.scene import GROUP_SEP, group_chain
from . import icons, theme
from .click_to_rename import ClickToRename
from .list_buttons import button_row
from .layers_panel import _INHERITED_ROLE, _SwitchDelegate

_NAME_COL = 0
_VISIBLE_COL = 1
_LOCK_COL = 2
_SWITCH_COLS = (_VISIBLE_COL, _LOCK_COL)

# From this many objects on, the tree follows the panes a moment later, once
# the picture is drawn and the mouse is let go, and not while out of sight.
LATER_FROM = 2000
LATER_MS = 150

_KEY_ROLE = Qt.ItemDataRole.UserRole
_COUNT_ROLE = Qt.ItemDataRole.UserRole + 10

# an object takes no drop: one lands above or below it
_OBJECT_FLAGS = (Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsDragEnabled
                 | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable)


class _Node:
    """One group in the tree: the groups inside it and its own objects,
    and both in drawing order as `entries`."""

    def __init__(self, key: str):
        self.key = key
        self.kids: dict[str, _Node] = {}
        self.objs: list = []
        self.entries: list = []
        self.block_id: str | None = None
        self.label = "Group"

    def all_objs(self) -> list:
        out = list(self.objs)
        for kid in self.kids.values():
            out.extend(kid.all_objs())
        return out


def tree_chain(obj) -> list[str]:
    """The groups an object sits in, as the tree nests them."""
    chain = group_chain(obj.group_id)
    if not chain and obj.block_id:
        # a block placed without a group of its own is one all the same
        chain = [f"block-{obj.id}"]
    return chain


def build_tree(scene) -> list:
    """The top-level rows, groups and objects in no group, in drawing
    order, every group named after the block it places."""
    top: dict[str, _Node] = {}
    entries = []
    for o in scene.all():
        chain = tree_chain(o)
        level, out = top, entries
        node = None
        for depth in range(len(chain)):
            key = GROUP_SEP.join(chain[:depth + 1])
            node = level.get(key)
            if node is None:
                node = level[key] = _Node(key)
                out.append(node)
            level, out = node.kids, node.entries
        if node is not None:
            node.objs.append(o)
        out.append(o)
    roots = list(top.values())
    seen: dict[str, int] = {}
    stack = list(reversed(roots))
    order = []
    while stack:
        node = stack.pop()
        order.append(node)
        stack.extend(reversed(list(node.kids.values())))
    for node in order:
        # a loose part dropped into a placed block leaves it one
        ids = {o.block_id for o in node.objs} - {None}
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
    return entries


def _object_label(obj) -> str:
    return obj.name or obj.kind.capitalize()


class _NameDelegate(QStyledItemDelegate):
    """The name, and how many objects the row holds at the far end, muted."""

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setHeight(theme.LIST_ROW_HEIGHT)
        return size

    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        # the global input padding leaves too thin a strip in a row
        editor.setStyleSheet("QLineEdit { padding: 0px 4px; }")
        return editor

    def updateEditorGeometry(self, editor, option, index):
        super().updateEditorGeometry(editor, option, index)
        rect = editor.geometry()
        rect.setTop(option.rect.top())
        rect.setHeight(option.rect.height())
        editor.setGeometry(rect)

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
        back.icon = QIcon()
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
    """A click on a switch flips it and leaves the selection as it was.
    A drop moves the picked rows in the drawing, not just in the tree:
    `on_drop` does that and the tree is drawn again from the scene."""

    on_drop = None

    def dropEvent(self, event):
        target = self.itemAt(event.position().toPoint())
        where = self.dropIndicatorPosition()
        if self.on_drop is not None:
            self.on_drop(self.selectedItems(), target, where)
        event.setDropAction(Qt.DropAction.IgnoreAction)
        event.accept()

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
        self._quick = None                  # see _quick_signature
        self._nodes: dict[str, _Node] = {}
        self._unfilled: set[str] = set()    # see _fill
        self._top_rows = None
        self._behind = False                # see LATER_FROM
        self._later = QTimer(self)
        self._later.setSingleShot(True)
        self._later.timeout.connect(self.catch_up)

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
        self.tree.setDragDropMode(
            QAbstractItemView.DragDropMode.InternalMove)
        self.tree.setDropIndicatorShown(True)
        self.tree.on_drop = self._dropped
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setMinimumSectionSize(24)
        header.setSectionResizeMode(_NAME_COL, QHeaderView.ResizeMode.Stretch)
        for column in _SWITCH_COLS:
            header.resizeSection(column, 26)
        names = _NameDelegate(self.tree)
        names.closeEditor.connect(lambda *_: self._editor_closed())
        self.tree.setItemDelegateForColumn(_NAME_COL, names)
        self.tree.setItemDelegateForColumn(
            _VISIBLE_COL, _SwitchDelegate("visible", self.tree))
        self.tree.setItemDelegateForColumn(
            _LOCK_COL, _SwitchDelegate("locked", self.tree))
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._row_menu)
        self.tree.itemChanged.connect(self._item_changed)
        self.tree.itemSelectionChanged.connect(self._picked_in_tree)
        self.tree.itemDoubleClicked.connect(self._double_clicked)
        ClickToRename(self.tree, _NAME_COL, self.edit_name)
        self.tree.itemExpanded.connect(self._unfolded)
        self.tree.itemCollapsed.connect(
            lambda item: self._expanded.discard(self._key(item)))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.search)
        layout.addWidget(self.tree, 1)
        layout.addLayout(button_row(
            (("up", "Move the selected rows up the list",
              lambda: self.move_step(-1)),
             ("down", "Move the selected rows down the list",
              lambda: self.move_step(1))),))

        scene.add_listener(self._scene_changed, kinds=("objects", "layers"))
        selection.add_listener(self._selection_changed)
        self.rebuild()

    # -- drawing the tree --

    def _structure_signature(self):
        scene = self.scene
        return (tuple((o.id, o.name, o.kind, o.group_id, o.block_id,
                       o.visible, o.locked, o.layer_id) for o in scene.all()),
                tuple((k, v["name"]) for k, v in scene.block_defs.items()),
                tuple(scene.unresolved_links),
                tuple((la.id, la.visible, la.locked, la.parent)
                      for la in scene.layers.all()))

    def _quick_signature(self) -> tuple:
        """What can only stay put while the tree's signature does: walking
        every object for that took a quarter of a second after each move
        of a sixteen thousand object plan, which changes nothing here."""
        from ..core.scene import SceneObject
        scene = self.scene
        order = getattr(scene, "_order", None)
        return (SceneObject.structure_epoch, id(order),
                len(order) if order is not None else None,
                tuple((k, v["name"]) for k, v in scene.block_defs.items()),
                tuple(scene.unresolved_links),
                tuple((la.id, la.visible, la.locked, la.parent)
                      for la in scene.layers.all()))

    def _put_off(self) -> bool:
        """Whether a change is left for `catch_up`."""
        if len(self.scene.objects) < LATER_FROM:
            return False
        self._behind = True
        if self.isVisible():
            self._later.start(LATER_MS)
        return True

    def catch_up(self):
        """Show what was put off."""
        if not self._behind:
            return
        if QApplication.mouseButtons() != Qt.MouseButton.NoButton:
            self._later.start(LATER_MS)
            return
        self._behind = False
        if not self._follow_scene():
            self._follow_selection()

    def showEvent(self, event):
        super().showEvent(event)
        if self._behind:
            self._later.start(0)

    def _scene_changed(self):
        if not self._put_off():
            self._follow_scene()

    def _follow_scene(self) -> bool:
        """A gumball drag notifies on every step and changes nothing here,
        so the tree is only drawn again when what it shows has changed,
        which is what this answers."""
        quick = self._quick_signature()
        if quick == self._quick:
            return False
        self._quick = quick
        if self._structure_signature() == self._signature:
            return False
        self.rebuild()
        return True

    def rebuild(self):
        if self._in_item_change:
            QTimer.singleShot(0, self, self.rebuild)
            return
        was_updating = self._updating
        self._updating = True
        try:
            scroll = self.tree.verticalScrollBar().value()
            self._signature = self._structure_signature()
            self._quick = self._quick_signature()
            self.tree.clear()
            self._nodes = {}
            self._unfilled = set()
            self._top_rows = None
            rows = [self._entry_row(e) for e in build_tree(self.scene)]
            rows += [self._missing_row(bid, kept) for bid, kept
                     in self.scene.unresolved_links.items()]
            self.tree.addTopLevelItems(rows)
            self._unfold_kept(rows)
            self._show_selection()
            if self.search.text().strip():
                self._filter(self.search.text())
            self.tree.doItemsLayout()
            self.tree.verticalScrollBar().setValue(scroll)
        finally:
            self._updating = was_updating

    def _fill(self, item):
        """Give a group's row the rows of what it holds. Only an unfolded
        group has them, or one something inside is looked for: thirty
        thousand rows nobody sees took over a second to make, after every
        change of a big drawing."""
        key = self._key(item)
        if key not in self._unfilled:
            return
        self._unfilled.discard(key)
        rows = [self._entry_row(e) for e in self._nodes[key].entries]
        item.addChildren(rows)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy
                                     .DontShowIndicatorWhenChildless)
        self._unfold_kept(rows)

    def _unfold(self, item):
        self._fill(item)
        item.setExpanded(True)

    def _unfold_kept(self, rows):
        for item in rows:
            if self._key(item) in self._expanded:
                self._unfold(item)

    def _unfolded(self, item):
        self._expanded.add(self._key(item))
        self._fill(item)

    def unfold_all(self):
        for item in self._all_items():
            item.setExpanded(True)

    def _row(self, key, label, objs):
        item = QTreeWidgetItem([label, "", ""])
        item.setData(_NAME_COL, _KEY_ROLE, key)
        item.setData(_NAME_COL, _COUNT_ROLE, len(objs))
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        self._set_switches(item, objs)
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
            if mixed:
                item.setData(column, _INHERITED_ROLE, True)
            item.setToolTip(column, on_tip if every else (
                "Partly: click to set for all" if mixed else off_tip))

    def _node_row(self, node):
        item = self._row(node.key, node.label, node.all_objs())
        self._nodes[node.key] = node
        self._unfilled.add(node.key)
        item.setChildIndicatorPolicy(
            QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        item.setIcon(_NAME_COL, icons.kind_icon(
            "block" if node.block_id is not None else "group"))
        if node.block_id is not None:
            font = item.font(_NAME_COL)
            font.setBold(True)
            item.setFont(_NAME_COL, font)
            bd = self.scene.block_defs[node.block_id]
            link = bd.get("link")
            item.setToolTip(_NAME_COL, f"Attached file: {link['path']}"
                            if link else "Block: " + bd["name"])
        else:
            item.setToolTip(_NAME_COL, "Group")
        return item

    def _missing_row(self, bid, kept):
        """An attached file that was not found: nothing of it to show or
        pick, only the row to relink it from."""
        item = QTreeWidgetItem([f"{kept['def']['name']} (not found)", "", ""])
        item.setData(_NAME_COL, _KEY_ROLE, "m:" + bid)
        item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
        item.setIcon(_NAME_COL, icons.kind_icon("block"))
        item.setForeground(_NAME_COL, QColor(theme.TEXT_MUTED))
        item.setToolTip(_NAME_COL, "Attached file not found: "
                        f"{kept['def']['link'].get('path')}. Right-click "
                        "to relink it.")
        return item

    def _entry_row(self, entry):
        if isinstance(entry, _Node):
            return self._node_row(entry)
        return self._object_row(entry)

    def _object_row(self, obj):
        item = QTreeWidgetItem([_object_label(obj), "", ""])
        item.setData(_NAME_COL, _KEY_ROLE, "o:" + obj.id)
        item.setFlags(_OBJECT_FLAGS)
        item.setIcon(_NAME_COL, icons.kind_icon(obj.kind))
        item.setToolTip(_NAME_COL, f"{obj.kind.capitalize()}, double-click "
                                   "to rename")
        self._set_switches(item, [obj])
        if not self.scene.layers.is_visible(obj.layer_id):
            item.setForeground(_NAME_COL, QColor(theme.TEXT_MUTED))
        return item

    def _all_items(self, fill=True):
        """Every row, or without `fill` every row made so far."""
        stack = [self.tree.topLevelItem(i)
                 for i in range(self.tree.topLevelItemCount())]
        out = []
        while stack:
            item = stack.pop()
            if fill:
                self._fill(item)
            out.append(item)
            stack.extend(item.child(i) for i in range(item.childCount()))
        return out

    def _filter(self, text):
        """Show the rows whose name holds the text, and the rows above
        them, so a match is seen where it sits."""
        needle = text.strip().lower()

        def inside(node) -> bool:
            return any(needle in (e.label if isinstance(e, _Node)
                                  else _object_label(e)).lower()
                       or (isinstance(e, _Node) and inside(e))
                       for e in node.entries)

        def walk(item) -> bool:
            key = self._key(item)
            if needle and key in self._unfilled and inside(self._nodes[key]):
                self._fill(item)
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
            for item in self._all_items(fill=False):
                item.setExpanded(self._key(item) in self._expanded)

    # -- what a row stands for --

    def _key(self, item) -> str:
        return item.data(_NAME_COL, _KEY_ROLE)

    def objects_of(self, item) -> list:
        key = self._key(item)
        if key.startswith("o:"):
            obj = self.scene.get(key[2:])
            return [obj] if obj is not None else []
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
        if not self._updating and not self._put_off():
            self._follow_selection()

    def _follow_selection(self):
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
            key = self._key(item)
            ids = ({key[2:]} if key.startswith("o:")
                   else {o.id for o in self.objects_of(item)})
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
                self._fill(item)
                for i in range(item.childCount()):
                    walk(item.child(i))

        if self._top_rows is None:
            # the rows at the top and what each holds, worked out once a
            # tree: asked of every row, it was most of a click on a big one
            self._top_rows = [
                (item, frozenset(o.id for o in self.objects_of(item)))
                for item in (self.tree.topLevelItem(i) for i in
                             range(self.tree.topLevelItemCount()))]
        for item, ids in self._top_rows:
            if ids and not ids.isdisjoint(picked):
                walk(item)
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
        if column == _NAME_COL:
            self.edit_name(item)

    def _block_of(self, item) -> str | None:
        node = self._nodes.get(self._key(item))
        return node.block_id if node is not None else None

    def edit_name(self, item):
        """Open an object's or a block's name for typing. A block row is
        the definition's name, without the copy's number."""
        block = self._block_of(item)
        if not self._key(item).startswith("o:") and block is None:
            return
        self._updating = True
        try:
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsEditable)
            if block is not None:
                item.setText(_NAME_COL, self.scene.block_defs[block]["name"])
        finally:
            self._updating = False
        self.tree.editItem(item, _NAME_COL)

    def _editor_closed(self):
        # a block row given up on gets its copy's number back
        QTimer.singleShot(0, self, self.rebuild)

    def _renamed(self, item):
        text = item.text(_NAME_COL).strip()
        block = self._block_of(item)
        if block is not None:
            if text != self.scene.block_defs[block]["name"]                     and self.scene.block_name_free(block, text):
                self.history.checkpoint("rename block")
                self.scene.rename_block(block, text)
            return
        obj = self.scene.get(self._key(item)[2:])
        if obj is None or not text or text == obj.name:
            return
        self.history.checkpoint("rename")
        self.scene.update(obj.id, name=text)

    # -- moving rows --

    def _dropped(self, items, target, where):
        Pos = QAbstractItemView.DropIndicatorPosition
        if target is None or where == Pos.OnViewport:
            self.move_rows(items, None)
        elif where == Pos.OnItem:
            self.move_rows(items, target)
        elif where == Pos.AboveItem:
            self.move_rows(items, target.parent(), before=target)
        else:
            self.move_rows(items, target.parent(), after=target)

    def move_step(self, step: int):
        """Move the picked rows one place up (-1) or down (1) among the
        rows beside them."""
        picked = self.tree.selectedItems()
        if not picked:
            return
        parent = picked[0].parent()
        if parent is None:
            rows = [self.tree.topLevelItem(i)
                    for i in range(self.tree.topLevelItemCount())]
        else:
            rows = [parent.child(i) for i in range(parent.childCount())]
        moving = [r for r in rows if r in picked]
        if len(moving) != len(picked):
            return
        if step < 0:
            i = rows.index(moving[0])
            if i > 0:
                self.move_rows(moving, parent, before=rows[i - 1])
        else:
            i = rows.index(moving[-1])
            if i + 1 < len(rows):
                self.move_rows(moving, parent, after=rows[i + 1])

    def move_rows(self, items, parent, before=None, after=None):
        """Move rows into `parent` (a group or block row, None for the top),
        before or after one of its rows or else at its end: the objects
        change group and drawing order, in one step to undo."""
        if parent is not None and self._key(parent).startswith("o:"):
            parent = parent.parent()
        # a file not found has nothing in the drawing to move
        if any(it is not None and self._key(it).startswith("m:")
               for it in (parent, before, after)):
            return
        items = [it for it in items if not self._key(it).startswith("m:")]
        items = [it for it in items if not _inside_any(it, items)]
        if not items or _inside_any(parent, items, itself=True):
            return
        anchor = before or after
        if anchor is not None and _inside_any(anchor, items, itself=True):
            return
        if parent is None:
            chain, block = [], None
        else:
            node = self._nodes[self._key(parent)]
            chain, block = node.key.split(GROUP_SEP), node.block_id
        fields = {}
        for item in items:
            key = self._key(item)
            if key.startswith("o:"):
                obj = self.scene.get(key[2:])
                fields[obj.id] = {
                    "group_id": GROUP_SEP.join(chain) or None,
                    "block_id": obj.block_id if obj.block_id == block
                    else None}
                continue
            node = self._nodes[key]
            depth = len(node.key.split(GROUP_SEP))
            for obj in node.all_objs():
                new = chain + tree_chain(obj)[depth - 1:]
                fields[obj.id] = {"group_id": None
                                  if new == [f"block-{obj.id}"]
                                  else GROUP_SEP.join(new)}
        order = [o.id for o in self.scene.all()]
        moving = [i for i in order if i in fields]
        rest = [i for i in order if i not in fields]
        if anchor is not None:
            ids = {o.id for o in self.objects_of(anchor)}
            spots = [n for n, i in enumerate(rest) if i in ids]
            at = spots[0] if before is not None else spots[-1] + 1
        elif parent is not None:
            ids = {o.id for o in self.objects_of(parent)} - set(fields)
            spots = [n for n, i in enumerate(rest) if i in ids]
            at = spots[-1] + 1 if spots else len(rest)
        else:
            at = len(rest)
        changes = {i: f for i, f in fields.items()
                   if any(getattr(self.scene.get(i), k) != v
                          for k, v in f.items())}
        new_order = rest[:at] + moving + rest[at:]
        if not changes and new_order == order:
            return
        if parent is not None:
            self._expanded.add(self._key(parent))
        self.history.checkpoint("move in structure")
        with self.scene.batched():
            for obj_id, f in changes.items():
                self.scene.update(obj_id, **f)
            self.scene.set_order(new_order)

    # -- the row menu --

    def _row_menu(self, point):
        item = self.tree.itemAt(point)
        if item is None:
            return
        if not item.isSelected():
            self.tree.clearSelection()
            item.setSelected(True)
        menu = QMenu(self)
        key = self._key(item)
        if key.startswith("m:"):
            if self.run_command is not None:
                name = self.scene.unresolved_links[key[2:]]["def"]["name"]
                menu.addAction("Relink…",
                               lambda: self.run_command("relink", name))
                menu.exec(self.tree.viewport().mapToGlobal(point))
            return
        node = self._nodes.get(self._key(item))
        if self._key(item).startswith("o:") or self._block_of(item):
            menu.addAction("Rename", lambda: self.edit_name(item))
        if self.run_command is not None:
            menu.addAction("Zoom to selection",
                           lambda: self.run_command("zoomselected"))
            menu.addAction("Isolate", lambda: self.run_command("isolate"))
            if node is not None and node.block_id is not None:
                menu.addAction("Explode block",
                               lambda: self.run_command("explodeblock"))
                bd = self.scene.block_defs[node.block_id]
                if bd.get("link"):
                    self._link_actions(menu, bd)
        if node is not None and node.block_id is not None:
            name = self.scene.block_defs[node.block_id]["name"]
            menu.addAction(f"Select all '{name}'",
                           lambda: self.select_instances(node.block_id))
        if not menu.isEmpty():
            menu.exec(self.tree.viewport().mapToGlobal(point))

    def _link_actions(self, menu, bd):
        from ..fileio import links
        path = bd["link"]["path"]
        if os.path.isfile(path) and links.changed(bd["link"], path):
            menu.addAction("Reload", lambda: self.run_command("reload"))
        menu.addAction("Relink…",
                       lambda: self.run_command("relink", bd["name"]))
        menu.addAction("Embed",
                       lambda: self.run_command("embed", bd["name"]))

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


def _inside_any(item, items, itself=False) -> bool:
    """Whether a row lies under one of `items`, or is one if `itself`."""
    node = item if itself else (item.parent() if item is not None else None)
    while node is not None:
        if node in items:
            return True
        node = node.parent()
    return False


def _unhide(item):
    item.setHidden(False)
    for i in range(item.childCount()):
        _unhide(item.child(i))
