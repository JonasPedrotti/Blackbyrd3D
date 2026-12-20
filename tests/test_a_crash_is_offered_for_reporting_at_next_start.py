"""After a crash, the next start shows the trace once, ready to report."""

import os
from pathlib import Path
import subprocess
import sys

from PySide6.QtWidgets import QApplication

from blackbyrd3d.ui import crash_report
from blackbyrd3d.utils.crash_log import last_session_crash

HEAD = "2026-12-20 10:00:00 Blackbyrd3D 0.20.0 pid={} win32\n"
NATIVE = ("Windows fatal exception: access violation\n\n"
          "Current thread 0x00001234 (most recent call first):\n"
          '  File "blackbyrd3d/core/geometry.py", line 7461 in fillet\n')


def _run(tmp_path, source):
    env = dict(os.environ, BYRD3D_CONFIG=str(tmp_path / "settings.json"),
               PYTHONPATH=str(Path(__file__).resolve().parents[1]))
    return subprocess.run([sys.executable, "-c", source], cwd=tmp_path,
                          env=env, capture_output=True, text=True, timeout=30)


def test_only_a_session_that_died_with_a_trace_counts_as_a_crash():
    crashed = HEAD.format(2) + NATIVE
    assert "access violation" in last_session_crash(HEAD.format(1) + crashed)
    assert last_session_crash(crashed + "clean exit\n") is None
    # killed from outside, or a paint error it survived: nothing to report
    assert last_session_crash(HEAD.format(3) + "10:01:02 vao reused\n") is None
    assert last_session_crash(
        HEAD.format(4) + "Traceback (most recent call last):\n") is None
    # only the last session matters
    assert last_session_crash(crashed + HEAD.format(5)) is None


def test_an_uncaught_exception_is_shown_once_at_the_next_start(tmp_path):
    crash = _run(tmp_path, """
from blackbyrd3d.utils.crash_log import enable, record_fatal
enable()
try:
    raise RuntimeError("kernel gave up")
except RuntimeError:
    record_fatal()
""")
    assert crash.returncode == 0, crash.stderr
    check = """
from blackbyrd3d.utils.crash_log import enable, previous_crash
enable()
print(previous_crash() or "none")
"""
    first = _run(tmp_path, check)
    assert "RuntimeError: kernel gave up" in first.stdout, first.stderr
    assert _run(tmp_path, check).stdout.strip() == "none"


def test_a_clean_exit_leaves_nothing_to_report(tmp_path):
    _run(tmp_path, "from blackbyrd3d.utils.crash_log import enable; enable()")
    again = _run(tmp_path, """
from blackbyrd3d.utils.crash_log import enable, previous_crash
enable()
print(previous_crash() or "none")
""")
    assert again.stdout.strip() == "none", again.stderr


def test_the_card_copies_the_report_with_the_build_it_crashed_on():
    QApplication.instance() or QApplication([])
    dlg = crash_report.CrashReportDialog(None, HEAD.format(7) + NATIVE)
    dlg.copy_report()
    copied = QApplication.clipboard().text()
    assert "access violation" in copied
    assert "OpenCASCADE" in copied and "Python" in copied
    assert dlg.box.toPlainText() == copied
    dlg.deleteLater()


def test_the_issue_link_carries_the_report_while_it_fits():
    url = crash_report.issue_url("short trace")
    assert url.startswith(crash_report.ISSUES + "/new?template=bug_report.yml")
    assert "terminal-output=short%20trace" in url
    long = crash_report.issue_url("x" * 20000)
    assert "terminal-output" not in long
