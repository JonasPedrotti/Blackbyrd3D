"""After a crash: the trace the last session left, ready to report."""

from __future__ import annotations

from urllib.parse import quote

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QFontDatabase
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
    QSizePolicy,
)

from .card_dialog import CardDialog
from .welcome import _GITHUB

ISSUES = f"{_GITHUB}/issues"
_MAX_URL = 7000  # GitHub turns away longer links

_BOX = """
QPlainTextEdit {
    background: #27282c; border: 1px solid #3d3e44; border-radius: 8px;
    color: #d6d6d9; padding: 6px;
}
"""


def report_text(section: str) -> str:
    """The crash and the build it happened on, as an issue wants it."""
    from .about import build_rows
    rows = build_rows()
    width = max(len(k) for k, _ in rows)
    build = "\n".join(f"{k.ljust(width)}  {v}" for k, v in rows)
    return f"{build}\n\nCrash log:\n{section.strip()}\n"


def issue_url(report: str) -> str:
    """A new bug report with the crash filled in, when it fits a link."""
    base = f"{ISSUES}/new?template=bug_report.yml"
    filled = f"{base}&terminal-output={quote(report)}"
    return filled if len(filled) <= _MAX_URL else base


class CrashReportDialog(CardDialog):
    def __init__(self, parent, section: str):
        super().__init__(parent, "Blackbyrd3D crashed last time",
                         title="Crash report")
        self.report = report_text(section)
        card, col = self.card, self.column
        self.heading.setMinimumWidth(520)

        text = QLabel(
            "Sorry about that. Please report it as an issue on "
            f'<a href="{ISSUES}" style="color: #e6bd67;">GitHub</a>, with what you were doing at '
            "the time. The report below says exactly where it broke.", card)
        text.setObjectName("body")
        text.setWordWrap(True)
        text.setOpenExternalLinks(True)
        col.addWidget(text)
        col.addSpacing(8)

        self.box = QPlainTextEdit(self.report, card)
        self.box.setReadOnly(True)
        self.box.setStyleSheet(_BOX)
        self.box.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.box.setFont(QFontDatabase.systemFont(
            QFontDatabase.SystemFont.FixedFont))
        self.box.setMinimumHeight(220)
        col.addWidget(self.box, 1)
        col.addSpacing(10)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.copy_button = QPushButton("Copy report", card)
        report = QPushButton("Copy and open issue", card)
        report.setObjectName("primaryButton")
        report.setDefault(True)
        for b in (self.copy_button, report):
            b.setSizePolicy(QSizePolicy.Policy.Expanding,
                            QSizePolicy.Policy.Fixed)
            row.addWidget(b, 1)
        col.addLayout(row)

        self.copy_button.clicked.connect(self.copy_report)
        report.clicked.connect(self.open_issue)
        report.setFocus()
        self.resize(620, 480)

    def copy_report(self):
        QApplication.clipboard().setText(self.report)
        self.copy_button.setText("Copied")
        QTimer.singleShot(1500, self,
                          lambda: self.copy_button.setText("Copy report"))

    def open_issue(self):
        self.copy_report()
        QDesktopServices.openUrl(QUrl(issue_url(self.report)))
        self.accept()


def offer(parent):
    """Show the last session's crash, once, if it ended in one."""
    import os
    if os.environ.get("BYRD3D_NO_RECOVER") == "1":
        return  # automation: never block startup on a modal card
    from ..utils.crash_log import previous_crash
    section = previous_crash()
    if section:
        CrashReportDialog(parent, section).exec()
