"""The STL quality prompt is a slider whose every step says how big the
file gets, and Export hands back the step it is on."""

from PySide6.QtWidgets import QApplication

from blackbyrd3d.ui.card_dialog import CardDialog
from blackbyrd3d.ui.stl_quality import StlQualityPrompt, file_size_text

SIZES = {"draft": 900, "standard": 20_000, "fine": 3_400_000,
         "ultra": 12_000_000}


def _settle():
    for _ in range(3):
        QApplication.processEvents()


def test_each_step_shows_its_file_size():
    asked = []

    def size_of(key):
        asked.append(key)
        return SIZES[key]

    dlg = StlQualityPrompt(None, size_of)
    assert isinstance(dlg, CardDialog)
    _settle()
    assert dlg.key == "fine"
    assert "3.2 MB" in dlg.size.text()
    dlg.slider.setValue(0)
    _settle()
    assert "900 bytes" in dlg.size.text()
    dlg.slider.setValue(2)
    _settle()
    assert asked == ["fine", "draft"], "a step is measured once"
    dlg.slider.setValue(3)
    _settle()
    dlg._export()
    assert dlg.quality == "ultra"


def test_it_starts_on_the_last_choice():
    dlg = StlQualityPrompt(None, SIZES.get, "draft")
    assert dlg.key == "draft"


def test_file_size_text():
    assert file_size_text(512) == "512 bytes"
    assert file_size_text(20_480) == "20 KB"
    assert file_size_text(5 * 1024 ** 2) == "5.0 MB"
