"""Sheets print from a dialog that shows the set (#38).

"When printing layouts there should be a page to define which layouts are
to be printed and any available settings, much like in Rhino." The dialog
lists the set as the Sheets list binds it, with a box for each sheet and
each group, starts with what was asked for (the picked sheets, else the
open one), and saves as PDF, SVG or DXF or prints to a printer. Each sheet keeps its
own paper size and orientation, page by page.
"""

from __future__ import annotations

import os
import re

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from blackbyrd3d.core.layout import Layout, SheetGroup
from blackbyrd3d.ui.print_dialog import PrintDialog


@pytest.fixture
def window(_qapp):
    from blackbyrd3d.app import MainWindow
    w = MainWindow()
    plans = SheetGroup(name="Plans")
    w.scene.sheet_groups = [plans]
    w.scene.layouts = [
        Layout(name="Cover", paper_w=420.0, paper_h=297.0),
        Layout(name="Ground", number="A-101", group=plans.id,
               paper_w=594.0, paper_h=420.0),
        Layout(name="Roof", number="A-102", group=plans.id,
               paper_w=210.0, paper_h=297.0),
    ]
    w.scene.notify()
    yield w
    w.mark_saved()
    w.close()


def _box(dialog, text):
    found = dialog.tree.findItems(text, Qt.MatchFlag.MatchExactly
                                  | Qt.MatchFlag.MatchRecursive)
    assert found, f"no row {text!r}"
    return found[0]


def _ids(w, *names):
    return [lay.id for lay in w.scene.layouts if lay.name in names]


def test_it_starts_with_the_sheets_asked_for(window):
    dialog = PrintDialog(window, _ids(window, "Ground"))
    assert [lay.name for lay in dialog.chosen()] == ["Ground"]


def test_with_nothing_asked_for_it_starts_with_the_open_sheet(window):
    window.switch_space(window.scene.layouts[2].id)
    dialog = PrintDialog(window)
    assert [lay.name for lay in dialog.chosen()] == ["Roof"]


def test_ticking_a_group_ticks_its_sheets(window):
    dialog = PrintDialog(window, [])
    _box(dialog, "Plans").setCheckState(0, Qt.CheckState.Checked)
    assert [lay.name for lay in dialog.chosen()] == ["Ground", "Roof"]
    dialog.choose_all(False)
    assert dialog.chosen() == []
    dialog.choose_all(True)
    assert [lay.name for lay in dialog.chosen()] == ["Cover", "Ground",
                                                     "Roof"]


def test_the_count_says_how_many(window):
    dialog = PrintDialog(window, _ids(window, "Ground", "Roof"))
    assert "2 sheets" in dialog.summary.text()


def _pages(path):
    data = open(path, "rb").read()
    return len(re.findall(rb"/Type\s*/Page(?![s\w])", data))


def test_a_pdf_has_a_page_a_sheet_in_the_set_s_order(window, tmp_path):
    dialog = PrintDialog(window, _ids(window, "Roof", "Cover"))
    path = str(tmp_path / "set.pdf")
    assert dialog.print_pdf(path) == 2
    assert _pages(path) == 2


def test_each_page_keeps_its_sheet_s_paper(window, tmp_path):
    from PySide6.QtGui import QPageLayout
    from blackbyrd3d.fileio.pdf import page_layout
    portrait = page_layout(window.scene.layouts[2])     # A4 portrait
    landscape = page_layout(window.scene.layouts[1])    # A2 landscape
    assert portrait.orientation() == QPageLayout.Orientation.Portrait
    assert landscape.orientation() == QPageLayout.Orientation.Landscape
    size = landscape.fullRect(QPageLayout.Unit.Millimeter)
    assert (round(size.width()), round(size.height())) == (594, 420)


def test_a_printer_gets_the_same_pages(window, tmp_path):
    """A printer is a paged device like the PDF writer; one that writes a
    PDF stands in for a real one here."""
    from PySide6.QtPrintSupport import QPrinter
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    path = str(tmp_path / "printed.pdf")
    printer.setOutputFileName(path)
    dialog = PrintDialog(window, _ids(window, "Cover", "Ground", "Roof"))
    assert dialog.print_to(printer) == 3
    assert _pages(path) == 3


def test_nothing_ticked_prints_nothing(window, tmp_path):
    dialog = PrintDialog(window, [])
    assert dialog.print_pdf(str(tmp_path / "none.pdf")) == 0
    assert not (tmp_path / "none.pdf").exists()


def test_the_print_command_opens_the_dialog(window, monkeypatch):
    opened = []
    monkeypatch.setattr(type(window), "print_sheets",
                        lambda self, ids=None: opened.append(ids))
    window.run_command("print")
    QApplication.processEvents()
    assert opened == [None]


def test_pdf_is_the_format_it_starts_with(window):
    dialog = PrintDialog(window)
    assert dialog.format.currentText() == "PDF"
    assert not dialog.open_after.isHidden()
    dialog.format.setCurrentText("Printer")
    assert dialog.open_after.isHidden()


def test_several_sheets_as_svg_are_a_file_each(window, tmp_path):
    dialog = PrintDialog(window, _ids(window, "Cover", "Roof"))
    dialog.format.setCurrentText("SVG")
    told = []
    files = dialog.save_to(str(tmp_path / "set"),
                           lambda fraction, lay: told.append(
                               (fraction, lay.name)))
    assert [os.path.basename(f)[:9] for f in files] == ["set-Cover",
                                                         "set-A-102"]
    assert all(os.path.exists(f) for f in files)
    assert told == [(0.0, "Cover"), (0.5, "Roof")]


def test_one_sheet_as_dxf_is_the_file_asked_for(window, tmp_path):
    dialog = PrintDialog(window, _ids(window, "Ground"))
    dialog.format.setCurrentText("DXF")
    assert dialog.suggested_name() == "Ground.dxf"
    files = dialog.save_to(str(tmp_path / "ground.dxf"))
    assert files == [str(tmp_path / "ground.dxf")]
    assert os.path.exists(files[0])


def test_the_pdf_tells_the_loading_card_each_sheet(window, tmp_path):
    dialog = PrintDialog(window, _ids(window, "Cover", "Ground", "Roof"))
    told = []
    dialog.save_to(str(tmp_path / "set.pdf"),
                   lambda fraction, lay: told.append((fraction, lay.name)))
    assert [t for t in told if t[0] in (0.0, 1 / 3, 2 / 3)] == [
        (0.0, "Cover"), (1 / 3, "Ground"), (2 / 3, "Roof")]
    assert all(a[0] <= b[0] for a, b in zip(told, told[1:]))


@pytest.mark.parametrize("kind, name", [("PDF", "set.pdf"),
                                        ("SVG", "set.svg")])
def test_cancel_stops_and_leaves_no_file(window, tmp_path, kind, name):
    from blackbyrd3d.fileio.progress import Cancelled
    dialog = PrintDialog(window, _ids(window, "Cover", "Ground", "Roof"))
    dialog.format.setCurrentText(kind)
    calls = []

    def stop_on_second_sheet(fraction, lay):
        calls.append(lay.name)
        return lay.name != "Ground"

    with pytest.raises(Cancelled):
        dialog.save_to(str(tmp_path / name), stop_on_second_sheet)
    assert "Roof" not in calls
    assert list(tmp_path.iterdir()) == []


def test_the_dialog_is_the_app_s_own_card(window):
    from blackbyrd3d.ui.card_dialog import CardDialog
    dialog = PrintDialog(window)
    assert isinstance(dialog, CardDialog)
    assert dialog.heading.text() == "Print sheets"
    assert dialog.ok_button.objectName() == "primaryButton"


def test_a_sheet_name_makes_a_safe_file_name():
    from blackbyrd3d.ui.print_dialog import _safe
    assert _safe(r'A/B\C:D*?"<>|') == "A_B_C_D______"


def test_it_remembers_where_this_project_saved_last(window, tmp_path):
    project = tmp_path / "house.byrd"
    project.write_bytes(b"")
    window.ctx.current_path = str(project)
    out = tmp_path / "prints"
    out.mkdir()
    dialog = PrintDialog(window)
    assert dialog.start_folder() == str(tmp_path)
    dialog.remember(str(out / "set.pdf"))
    assert PrintDialog(window).start_folder() == str(out)

    window.ctx.current_path = str(tmp_path / "other.byrd")
    assert PrintDialog(window).start_folder() == str(tmp_path)
    window.ctx.current_path = str(project)
    assert PrintDialog(window).start_folder() == str(out)


def test_open_after_saving_opens_the_file_and_is_remembered(
        window, tmp_path, monkeypatch):
    from blackbyrd3d.ui import print_dialog
    opened = []
    monkeypatch.setattr(print_dialog.QDesktopServices, "openUrl",
                        lambda url: opened.append(url.toLocalFile()))
    path = str(tmp_path / "set.pdf")
    monkeypatch.setattr(print_dialog.QFileDialog, "getSaveFileName",
                        lambda *a, **k: (path, ""))
    dialog = PrintDialog(window, _ids(window, "Cover"))
    dialog.open_after.setChecked(True)
    dialog._go()
    assert os.path.exists(path)
    assert [os.path.normcase(os.path.abspath(p)) for p in opened] == [
        os.path.normcase(path)]
    assert PrintDialog(window).open_after.isChecked()


def test_a_dxf_with_a_picture_beside_it_opens_the_dxf(
        window, tmp_path, monkeypatch):
    """A shaded detail goes out as a PNG beside the DXF; the DXF is still
    the one file saved, so it is the file that opens, not the folder."""
    from PySide6.QtGui import QImage

    from blackbyrd3d.core.layout import DetailView
    from blackbyrd3d.ui import print_dialog
    lay = window.scene.layouts[0]
    lay.details.append(DetailView(display_mode="shaded"))

    def picture(_detail, px_w, px_h):
        img = QImage(px_w, px_h, QImage.Format.Format_RGB32)
        img.fill(0xFFFFFF)
        return img
    monkeypatch.setattr(window.viewport, "render_detail_image", picture)
    opened = []
    monkeypatch.setattr(print_dialog.QDesktopServices, "openUrl",
                        lambda url: opened.append(url.toLocalFile()))
    path = str(tmp_path / "cover.dxf")
    monkeypatch.setattr(print_dialog.QFileDialog, "getSaveFileName",
                        lambda *a, **k: (path, ""))
    dialog = PrintDialog(window, _ids(window, "Cover"))
    dialog.format.setCurrentText("DXF")
    dialog.open_after.setChecked(True)
    dialog._go()
    assert len(dialog.written) == 2
    assert [os.path.normcase(os.path.abspath(p)) for p in opened] == [
        os.path.normcase(path)]


@pytest.mark.parametrize("kind", ["PNG", "JPG"])
def test_a_sheet_saves_as_an_image_at_its_paper_size(window, tmp_path, kind):
    from PySide6.QtGui import QImage
    dialog = PrintDialog(window, _ids(window, "Roof"))     # A4 portrait
    dialog.format.setCurrentText(kind)
    assert dialog.suggested_name() == "Roof." + kind.lower()
    (path,) = dialog.save_to(str(tmp_path / "roof"))
    image = QImage(path)
    assert not image.isNull()
    assert (image.width(), image.height()) == (2480, 3508)   # 300 dpi
    assert image.pixelColor(5, 5).name() == "#ffffff"


def test_a_jpeg_ending_is_kept(window, tmp_path):
    dialog = PrintDialog(window, _ids(window, "Roof"))
    dialog.format.setCurrentText("JPG")
    assert dialog.files_for(str(tmp_path / "roof.jpeg"),
                            dialog.chosen())[0][0].endswith("roof.jpeg")


def test_a_huge_sheet_is_held_to_a_size_memory_can_take(window, tmp_path):
    from PySide6.QtGui import QImage
    from blackbyrd3d.core.layout import Layout
    from blackbyrd3d.fileio.pdf import RASTER_MAX_PIXELS, export_layout_image
    a0 = Layout(name="A0", paper_w=1189.0, paper_h=841.0)
    w, h = export_layout_image(window, a0, str(tmp_path / "a0.png"))
    assert w * h <= RASTER_MAX_PIXELS * 1.01
    assert abs(w / h - 1189 / 841) < 0.01
    assert not QImage(str(tmp_path / "a0.png")).isNull()
