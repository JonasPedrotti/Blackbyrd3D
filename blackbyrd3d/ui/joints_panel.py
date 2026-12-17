"""The Joints panel: a slider for every hinge and slider in the drawing.

It only shows and moves joints. A joint whose parts were moved apart by hand
says so in its row and leaves them as they are.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QScrollArea, QSlider,
                               QVBoxLayout, QWidget)

from ..commands.joint import light, read_value, show, value_text, why_short
from ..core import joints
from ..core.geometry import GeometryError
from . import icons, theme
from .list_buttons import button_row, list_button

_STEPS = 2000
_ENDS = {"home": "Home", "low": "Min", "high": "Max"}
_STYLE = f"""
QFrame#jointRow {{ border: none; border-bottom: 1px solid {theme.SEAM}; }}
QFrame#jointRow:hover {{ background: #2b2c30; }}
QFrame#jointRow QLabel, QFrame#jointRow QSlider {{ background: transparent; }}
QFrame#jointRow QLineEdit {{ padding: 2px 6px; }}
QFrame#jointRow QLineEdit#name {{
    background: transparent; border-color: transparent; padding: 2px 2px; }}
QFrame#jointRow QLineEdit#name:focus {{
    background: #1e1f22; border-color: {theme.ACCENT}; }}
QFrame#jointRow QPushButton#answer {{ padding: 2px 10px; }}
QLabel#muted {{ color: {theme.TEXT_MUTED}; }}
"""


class _Slider(QSlider):
    """The wheel scrolls the list, not the joint under the cursor."""

    def wheelEvent(self, ev):
        ev.ignore()


class _Row(QFrame):
    def __init__(self, panel, joint):
        super().__init__()
        self.setObjectName("jointRow")
        self.panel, self.joint = panel, joint
        self._filling = False
        self._range = (0.0, 1.0)

        mark = QLabel()
        mark.setPixmap(icons.joint_mark(joint.kind))
        mark.setToolTip(joint.kind)
        self.name = QLineEdit()
        self.name.setObjectName("name")
        self.name.editingFinished.connect(self._rename)
        self.value = QLineEdit()
        self.value.setFixedWidth(76)
        self.value.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.value.editingFinished.connect(self._typed)
        self.home = list_button("home", "",
                                lambda: self._go(self.joint.home))
        self.more = list_button("limits", "Home and limits",
                                self._toggle_limits)
        self.delete = list_button("delete", "Delete this joint, the parts "
                                  "stay", self._remove)
        top = QHBoxLayout()
        top.setSpacing(4)
        for widget, stretch in ((mark, 0), (self.name, 1), (self.value, 0),
                                (self.home, 0), (self.more, 0),
                                (self.delete, 0)):
            top.addWidget(widget, stretch)

        self.slider = _Slider(Qt.Orientation.Horizontal)
        self.slider.setRange(0, _STEPS)
        self.slider.setPageStep(_STEPS // 20)
        self.slider.setSingleStep(_STEPS // 200)
        self.slider.valueChanged.connect(self._slid)
        self.slider.sliderReleased.connect(self._released)

        self.limits = QWidget()
        grid = QGridLayout(self.limits)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        self.ends, self.sets = {}, {}
        for at, (key, label) in enumerate(_ENDS.items()):
            text = QLabel(label)
            text.setObjectName("muted")
            field = QLineEdit()
            field.setPlaceholderText("none")
            field.editingFinished.connect(lambda key=key: self._limit(key))
            here = QPushButton("Set")
            here.setObjectName("answer")
            here.setToolTip(f"Where it stands now is its {label}")
            here.clicked.connect(lambda _on=False, key=key: self._set(key))
            self.ends[key], self.sets[key] = field, here
            for column, widget in enumerate((text, field, here)):
                grid.addWidget(widget, at, column)
        self.limits.hide()

        self.warning = QWidget()
        row = QVBoxLayout(self.warning)
        row.setContentsMargins(0, 0, 0, 2)
        row.setSpacing(4)
        self.why = QLabel()
        self.why.setObjectName("muted")
        self.why.setWordWrap(True)
        row.addWidget(self.why)
        answers = QHBoxLayout()
        self.update_btn = QPushButton("Update")
        self.update_btn.setToolTip("Take the parts as they stand now for 0")
        self.update_btn.clicked.connect(self._update)
        remove = QPushButton("Remove")
        remove.setToolTip("Remove this joint, the parts stay")
        remove.clicked.connect(self._remove)
        for button in (self.update_btn, remove):
            button.setObjectName("answer")
            answers.addWidget(button)
        answers.addStretch(1)
        row.addLayout(answers)

        column = QVBoxLayout(self)
        column.setContentsMargins(theme.PANEL_INSET, 6, 6, 8)
        column.setSpacing(4)
        column.addLayout(top)
        for widget in (self.slider, self.limits, self.warning):
            column.addWidget(widget)

    # -- showing --

    def fill(self, joint, trouble):
        self.joint = joint
        if not self.name.hasFocus():
            self.name.setText(joint.name)
            self.name.setCursorPosition(0)      # a long one from its start
            self.name.setToolTip(f"{joint.name}\nClick to rename")
        for key, field in self.ends.items():
            if not field.hasFocus():
                end = getattr(joint, key)
                field.setText("" if end is None else self._text(end))
        self.home.setToolTip(f"Back to {self._text(joint.home)}")
        for button in self.sets.values():
            button.setEnabled(trouble is None)
        self.warning.setVisible(trouble is not None)
        self.why.setText(trouble or "")
        self.update_btn.setVisible(trouble == joints.APART)
        self.slider.setVisible(trouble is None)
        self.value.setEnabled(trouble is None)
        self.home.setEnabled(trouble in (None, joints.APART))
        if trouble is not None:
            self.value.setText("")
        elif not self.slider.isSliderDown():
            self._range = self._reach(joint.value())
            self.show_value(joint.value())

    def _reach(self, value) -> tuple:
        joint, size = self.joint, 180.0
        if joint.kind == joints.SLIDER:
            lo, hi = joint.part.box or ((0, 0, 0), (1, 1, 1))
            size = sum((b - a) ** 2 for a, b in zip(lo, hi)) ** 0.5 or 1.0
        low = min(-size, value) if joint.low is None else joint.low
        high = max(size, value) if joint.high is None else joint.high
        return (low, high) if high > low else (low, low + 1e-9)

    def show_value(self, value):
        low, high = self._range
        self._filling = True
        self.slider.setValue(round(_STEPS * (value - low) / (high - low)))
        self._filling = False
        if not self.value.hasFocus() or self.slider.isSliderDown():
            self.value.setText(self._text(value))

    def _text(self, value) -> str:
        return value_text(self.panel.scene, self.joint, value)

    # -- answering --

    def _at_slider(self) -> float:
        low, high = self._range
        value = low + (high - low) * self.slider.value() / _STEPS
        return round(value, 1) if self.joint.kind == joints.HINGE else value

    def _slid(self):
        if self._filling:
            return
        if not self.slider.isSliderDown():
            self._go(self._at_slider())
            return
        value = self._at_slider()
        done = self.panel.preview(self.joint, value)
        self.value.setText(self._text(value if done is None else done.value))

    def _released(self):
        self._go(self._at_slider())

    def _typed(self):
        if self.value.text() == self._text(self.joint.value()):
            return
        value = read_value(self.panel.scene, self.joint, self.value.text())
        if value is None:
            self.value.setText(self._text(self.joint.value()))
        else:
            self._go(value)

    def _go(self, value):
        self.panel.set_value(self.joint, value)

    def _toggle_limits(self):
        self.limits.setVisible(self.limits.isHidden())

    def _limit(self, key):
        text = self.ends[key].text().strip()
        now = getattr(self.joint, key)
        shown = "" if now is None else self._text(now)
        if text == shown:
            return
        value = (read_value(self.panel.scene, self.joint, text) if text
                 else 0.0 if key == "home" else None)
        if (text and value is None) or not self._take(key, value):
            self.ends[key].setText(shown)

    def _set(self, key):
        joints.follow(self.panel.scene)
        self._take(key, round(self.joint.value(), 6) + 0.0)

    def _take(self, key, value) -> bool:
        """Set an end or the home, False where Min would reach Max."""
        ends = {"low": self.joint.low, "high": self.joint.high, key: value}
        if None not in (ends["low"], ends["high"]) and (
                ends["low"] >= ends["high"]):
            self.panel.window_.ctx.echo("Min has to be less than Max.")
            return False
        self.panel.change(self.joint, **{key: value})
        return True

    def _rename(self):
        name = self.name.text().strip()
        self.name.setCursorPosition(0)
        if name == self.joint.name:
            return
        if not name or "=" in name or joints.find(self.panel.scene, name):
            self.name.setText(self.joint.name)
            return
        self.panel.change(self.joint, name=name)

    def _update(self):
        self.panel.update_joint(self.joint)

    def _remove(self):
        self.panel.remove(self.joint)

    def enterEvent(self, ev):
        light(self.panel.window_.ctx, self.joint.id)
        super().enterEvent(ev)

    def leaveEvent(self, ev):
        light(self.panel.window_.ctx, None)
        super().leaveEvent(ev)


class JointsPanel(QWidget):
    def __init__(self, window, history):
        super().__init__()
        self.window_, self.history = window, history
        self.scene = window.scene
        self.rows: dict = {}
        self.setStyleSheet(_STYLE)
        self.empty = QLabel("No joints yet. Join two parts with Hinge or "
                            "Slider and move them here or with Pose.")
        self.empty.setObjectName("muted")
        self.empty.setWordWrap(True)
        self.empty.setContentsMargins(theme.PANEL_INSET, 10, 10, 10)
        inner = QWidget()
        self._list = QVBoxLayout(inner)
        self._list.setContentsMargins(0, 0, 0, 0)
        self._list.setSpacing(0)
        self._list.addWidget(self.empty)
        self._list.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(inner)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(scroll, 1)
        layout.addLayout(button_row(
            (("hinge", "Hinge: a part turns on another",
              lambda: window.run_command("hinge")),
             ("slider", "Slider: a part slides along another",
              lambda: window.run_command("slider"))),
            (("pose", "Drag parts on their joints in the model",
              lambda: window.run_command("pose")),),
            (("home", "Every joint back to its home", self.all_home),)))
        self._due = QTimer(self)
        self._due.setSingleShot(True)
        self._due.timeout.connect(self.refresh)
        self.scene.add_listener(self._soon, ("objects", "layers"))

    def _soon(self):
        if self.scene.joints or self.rows:
            self._due.start(0)

    def refresh(self):
        found = joints.follow(self.scene)
        for gone in set(self.rows) - {j.id for j in found}:
            row = self.rows.pop(gone)
            if getattr(self.window_.selection, "joint_lit", None) == gone:
                light(self.window_.ctx, None)
            row.hide()
            row.deleteLater()
        for at, joint in enumerate(found):
            row = self.rows.get(joint.id)
            if row is None:
                row = self.rows[joint.id] = _Row(self, joint)
                self._list.insertWidget(at, row)
            row.fill(joint, joints.problem(self.scene, joint))
        self.empty.setVisible(not found)
        self.window_.joints_changed(len(found))

    def show_value(self, joint_id, value):
        row = self.rows.get(joint_id)
        if row is not None:
            row.show_value(value)

    # -- moving --

    def preview(self, joint, value):
        try:
            done = show(self.window_.ctx, joint, value, in_panel=False)
        except GeometryError:
            return None
        light(self.window_.ctx, (done.blocker or joint).id)
        return done

    def set_value(self, joint, value):
        """Through Pose while it runs, so Esc there takes this back too."""
        window = self.window_
        proc = window.processor
        window.selection.live_preview = None
        if proc.active is not None and proc.active.name == "pose":
            proc.provide_text(f"{joint.name}={value:.9f}")
            return

        def work():
            short = why_short(self.scene, joint,
                              joints.set_value(self.scene, joint, value))
            if short:
                window.ctx.echo(short)
        self._edit("pose", work)

    def all_home(self):
        proc = self.window_.processor
        if proc.active is not None and proc.active.name == "pose":
            proc.provide_text("Home")
            return
        self._edit("pose", lambda: joints.all_home(self.scene))

    def change(self, joint, **fields):
        self._edit("joint",
                   lambda: joints.change(self.scene, joint.id, **fields))

    def update_joint(self, joint):
        self._edit("joint", lambda: joints.update(self.scene, joint.id))

    def remove(self, joint):
        self._edit("joint", lambda: joints.remove(self.scene, joint.id))

    def _edit(self, label, work):
        """One undo step, ending whatever command is asking something. Pose
        keeps what it has done and goes on after."""
        proc = self.window_.processor
        posing = proc.active is not None and proc.active.name == "pose"
        if posing:
            proc.provide_text("Done")
        elif proc.busy:
            proc.cancel()
        self.history.checkpoint(label)
        revision = self.scene.revision
        try:
            with self.scene.batched():
                work()
        except GeometryError as exc:
            self.window_.ctx.echo(str(exc))
        if self.scene.revision == revision:
            self.history.discard_checkpoint()
        self.refresh()
        for pane in self.window_.all_viewports():
            pane.update()
        if posing and self.scene.joints:
            self.window_.run_command("pose")
