"""Print sheets: which, and where to (#38).

"When printing layouts there should be a page to define which layouts are
to be printed and any available settings, much like in Rhino." The set is
listed the way the Sheets list binds it, a box for every sheet and every
group, and saves as PDF, SVG, DXF, PNG or JPG or goes to a printer. Each
sheet goes out on its own paper, page by page, the same drawing the PDF
export makes. The save asks where, starting in the folder the project last
saved to.
"""

from __future__ import annotations

import os
import re

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFileDialog,
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QSizePolicy, QTreeWidget,
    QTreeWidgetItem,
)

from ..core.layout import sheet_label, sheet_tree
from ..core.hlr import while_waiting
from ..fileio.progress import Cancelled
from .card_dialog import CardDialog

_ID_ROLE = Qt.ItemDataRole.UserRole


class PrintDialog(CardDialog):
    """`ids`: the sheets to start with; None for the open one, or every
    sheet when none is open."""

    def __init__(self, window, ids=None, parent=None):
        super().__init__(parent or window, "Print sheets")
        self.window = window
        self.scene = window.scene
        if ids is None:
            space = getattr(window, "space", "model")
            ids = ([space] if self.scene.get_layout(space) is not None
                   else [lay.id for lay in self.scene.layouts])
        wanted = set(ids)
        card, col = self.card, self.column
        self.heading.setMinimumWidth(340)

        self.tree = QTreeWidget(card)
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(14)
        self.tree.setMinimumHeight(260)
        for node in sheet_tree(self.scene.layouts, self.scene.sheet_groups):
            self.tree.addTopLevelItem(self._row(node, wanted))
        self.tree.expandAll()
        self.tree.itemChanged.connect(self._recount)

        everything = QPushButton("All", card)
        everything.clicked.connect(lambda: self.choose_all(True))
        nothing = QPushButton("None", card)
        nothing.clicked.connect(lambda: self.choose_all(False))
        picks = QHBoxLayout()
        picks.addWidget(everything)
        picks.addWidget(nothing)
        picks.addStretch(1)

        self.format = QComboBox(card)
        self.format.addItems(FORMATS)
        self.format.currentTextChanged.connect(self._format_set)
        self.open_after = QCheckBox("Open after saving", card)
        self.open_after.setChecked(bool(self._cfg_get("open_after", False)))

        self.summary = QLabel(card)
        self.summary.setObjectName("body")

        self.ok_button = QPushButton("Save…", card)
        self.ok_button.setObjectName("primaryButton")
        self.ok_button.setDefault(True)
        self.ok_button.clicked.connect(self._go)
        cancel = QPushButton("Cancel", card)
        cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        for b in (self.ok_button, cancel):
            b.setSizePolicy(QSizePolicy.Policy.Expanding,
                            QSizePolicy.Policy.Fixed)
            buttons.addWidget(b, 1)

        col.addSpacing(8)
        sheets = QLabel("Sheets", card)
        sheets.setObjectName("fieldLabel")
        col.addWidget(sheets)
        col.addWidget(self.tree, 1)
        col.addLayout(picks)
        col.addSpacing(6)
        output = QHBoxLayout()
        output.setSpacing(12)
        output.addWidget(self.format)
        output.addWidget(self.open_after)
        output.addStretch(1)
        col.addLayout(output)
        col.addWidget(self.summary)
        col.addSpacing(14)
        col.addLayout(buttons)
        self._format_set(self.format.currentText())
        self._recount()

    def _row(self, node, wanted):
        kind, thing, children = node
        item = QTreeWidgetItem([thing.name if kind == "group"
                                else sheet_label(thing)])
        flags = (Qt.ItemFlag.ItemIsEnabled
                 | Qt.ItemFlag.ItemIsUserCheckable)
        if kind == "group":
            flags |= Qt.ItemFlag.ItemIsAutoTristate
            for child in children:
                item.addChild(self._row(child, wanted))
        else:
            item.setData(0, _ID_ROLE, thing.id)
            item.setCheckState(0, Qt.CheckState.Checked if thing.id in wanted
                               else Qt.CheckState.Unchecked)
        item.setFlags(flags)
        if kind == "group" and not children:
            item.setCheckState(0, Qt.CheckState.Unchecked)
        return item

    # ------------------------------------------------------------- choosing

    def _sheet_rows(self):
        out = []
        stack = [self.tree.topLevelItem(i)
                 for i in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop(0)
            if item.data(0, _ID_ROLE) is not None:
                out.append(item)
            stack[0:0] = [item.child(i) for i in range(item.childCount())]
        return out

    def chosen(self) -> list:
        """The ticked sheets, in the set's order."""
        ids = {it.data(0, _ID_ROLE) for it in self._sheet_rows()
               if it.checkState(0) == Qt.CheckState.Checked}
        return [lay for lay in self.scene.layouts if lay.id in ids]

    def choose_all(self, on: bool):
        state = Qt.CheckState.Checked if on else Qt.CheckState.Unchecked
        for item in self._sheet_rows():
            item.setCheckState(0, state)

    def _recount(self, *_args):
        n = len(self.chosen())
        self.summary.setText("No sheets ticked" if n == 0 else
                             f"{n} sheet{'s' if n != 1 else ''}, a page each")
        self.ok_button.setEnabled(n > 0)

    # ---------------------------------------------------------- destination


    def _cfg(self):
        return getattr(self.window, "cfg", None)

    def _cfg_get(self, key, default=None):
        cfg = self._cfg()
        return default if cfg is None else cfg.get("print", key,
                                                   default=default)

    def _project_path(self):
        return getattr(getattr(self.window, "ctx", None), "current_path",
                       None)

    def _project_key(self) -> str:
        current = self._project_path()
        return os.path.normcase(os.path.abspath(current)) if current else ""

    def start_folder(self) -> str:
        """Where this project last saved its sheets, else beside the
        project file, else home."""
        folders = self._cfg_get("folders", {}) or {}
        folder = folders.get(self._project_key())
        if folder and os.path.isdir(folder):
            return folder
        current = self._project_path()
        if current and os.path.isdir(os.path.dirname(current)):
            return os.path.dirname(os.path.abspath(current))
        return os.path.expanduser("~")

    def remember(self, path: str):
        cfg = self._cfg()
        if cfg is None:
            return
        folders = dict(self._cfg_get("folders", {}) or {})
        folders[self._project_key()] = os.path.dirname(os.path.abspath(path))
        cfg.set("print", "folders", folders)
        cfg.set("print", "open_after", self.open_after.isChecked())

    def suggested_name(self) -> str:
        sheets = self.chosen()
        current = self._project_path()
        if len(sheets) == 1:
            stem = sheets[0].name
        elif current:
            stem = os.path.splitext(os.path.basename(current))[0]
        else:
            stem = "sheets"
        return _safe(stem) + _EXT[self.format.currentText()]

    def _format_set(self, text: str):
        to_file = text != "Printer"
        self.open_after.setVisible(to_file)
        self.ok_button.setText("Save…" if to_file else "Print…")

    def _ask_path(self):
        kind = self.format.currentText()
        patterns = " ".join("*" + e for e in _extensions(kind))
        path, _filter = QFileDialog.getSaveFileName(
            self, f"Save sheets as {kind}",
            os.path.join(self.start_folder(), self.suggested_name()),
            f"{kind} ({patterns})")
        return path or None

    # ------------------------------------------------------------- printing

    def files_for(self, path: str, sheets: list) -> list:
        """(file, sheets) pairs: a PDF holds every page, any other format
        is a sheet a file, named after the sheet when there are several."""
        path = os.path.abspath(os.path.expanduser(path.strip()))
        if not path.lower().endswith(_extensions(self.format.currentText())):
            path += _EXT[self.format.currentText()]
        ext = os.path.splitext(path)[1]
        if ext == ".pdf" or len(sheets) == 1:
            return [(path, sheets)]
        stem = path[:-len(ext)]
        return [(f"{stem}-{_safe(sheet_label(lay))}{ext}", [lay])
                for lay in sheets]

    def save_to(self, path: str, progress=None) -> list:
        """Write the ticked sheets in the chosen format. Returns the files.
        `progress(fraction, sheet)` is told as it goes; answering False
        stops it, raising Cancelled with nothing half written left behind."""
        sheets = self.chosen()
        if not sheets:
            return []
        kind = self.format.currentText()
        files = self.files_for(path, sheets)
        extras = []
        try:
            if kind == "PDF":
                from ..fileio.pdf import export_layouts_pdf
                export_layouts_pdf(self.window, sheets, files[0][0], progress)
            else:
                for i, (file, (lay,)) in enumerate(files):
                    tell = self._sheet_progress(progress, i, len(files), lay)
                    tell(0.0)
                    extras += self._export_one(kind, lay, file, tell)
        except Cancelled:
            for file in [f for f, _ in files] + extras:
                try:
                    os.remove(file)
                except OSError:
                    pass
            raise
        self.sheet_files = [file for file, _ in files]
        self.written = self.sheet_files + extras
        return self.written

    @staticmethod
    def _sheet_progress(progress, i, n, lay):
        def tell(part):
            if progress is not None and progress((i + part) / n, lay) is False:
                raise Cancelled(lay.name)
        return tell

    def _export_one(self, kind, lay, file, tell) -> list:
        """Write one sheet. Returns any files written beside it."""
        if kind in ("PNG", "JPG"):
            from ..fileio.pdf import export_layout_image
            export_layout_image(self.window, lay, file, tell)
        elif kind == "SVG":
            from ..fileio.svg import export_layout_svg
            export_layout_svg(self.window, lay, file)
        else:
            from ..fileio.dxf import export_layout_dxf
            return export_layout_dxf(self.window, lay, file)[1:]
        return []

    def print_pdf(self, path: str) -> int:
        """Write the ticked sheets to one PDF. Returns the pages."""
        self.format.setCurrentText("PDF")
        return len(self.chosen()) if self.save_to(path) else 0

    def print_to(self, device, progress=None) -> int:
        """Paint the ticked sheets onto a paged device (a printer)."""
        from ..fileio.pdf import paint_layouts
        return paint_layouts(device, self.window, self.chosen(), progress)

    def _busy(self, title: str):
        """The loading card, up and fully drawn before the work starts, and
        `pulse` to keep it answering while hidden lines are worked out, so
        it never freezes into a bare black frame. Returns (card, progress,
        pulse)."""
        from .progress_card import ProgressCard
        card = ProgressCard(self.window, f"{title} sheets", delay=0.0,
                            title=title)
        total = len(self.chosen())
        order = {lay.id: i for i, lay in enumerate(self.chosen())}

        def progress(fraction, lay):
            card.setLabelText(
                f"{sheet_label(lay)} ({order.get(lay.id, 0) + 1} of {total})")
            card.setValue(int(100 * fraction))
            card.repaint()
            QApplication.processEvents()
            return not card.wasCanceled()

        def pulse():
            QApplication.processEvents()
            if card.wasCanceled():
                raise Cancelled(title)

        card.setValue(0)
        for _ in range(3):
            QApplication.processEvents()
        card.repaint()
        return card, progress, pulse

    def _echo(self, text: str):
        echo = getattr(getattr(self.window, "command_line", None),
                       "echo", None)
        if echo is not None:
            echo(text)

    def _go(self):
        if self.format.currentText() == "Printer":
            from PySide6.QtPrintSupport import QPrintDialog, QPrinter
            printer = QPrinter(QPrinter.PrinterMode.HighResolution)
            if QPrintDialog(printer, self).exec() != \
                    QDialog.DialogCode.Accepted:
                return
            self.accept()
            card, progress, pulse = self._busy("Printing")
            try:
                with while_waiting(pulse):
                    self.print_to(printer, progress)
            except Cancelled:
                self._echo("Printing cancelled.")
            finally:
                card.finish()
            return
        path = self._ask_path()
        if not path:
            return
        self.accept()
        card, progress, pulse = self._busy("Saving")
        try:
            with while_waiting(pulse):
                files = self.save_to(path, progress)
        except Cancelled:
            card.finish()
            self._echo("Saving cancelled.")
            return
        except OSError as exc:
            card.finish()
            QMessageBox.warning(self.window, "Print sheets",
                                f"Could not save:\n{exc}")
            return
        card.finish()
        if not files:
            return
        self.remember(files[0])
        n = len(self.chosen())
        # the pictures a DXF places sit beside it and are no reason to open
        # the folder instead of the file
        sheets = self.sheet_files
        where = sheets[0] if len(sheets) == 1 else os.path.dirname(sheets[0])
        self._echo(f"Saved {n} sheet{'s' if n != 1 else ''} to {where}.")
        if self.open_after.isChecked():
            QDesktopServices.openUrl(QUrl.fromLocalFile(where))


FORMATS = ["PDF", "SVG", "DXF", "PNG", "JPG", "Printer"]
_EXT = {"PDF": ".pdf", "SVG": ".svg", "DXF": ".dxf", "PNG": ".png",
        "JPG": ".jpg", "Printer": ""}
_ALSO = {"JPG": (".jpeg",)}


def _safe(name: str) -> str:
    """A file name out of a sheet's name."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return cleaned or "sheet"


def _extensions(kind: str) -> tuple:
    return (_EXT[kind],) + _ALSO.get(kind, ())
