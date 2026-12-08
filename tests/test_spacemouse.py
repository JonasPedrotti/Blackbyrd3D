"""SpaceMouse navigation: protocol parsing, camera mapping, buttons."""

import socket
import struct
import time

import pytest


def _motion(x=0, y=0, z=0, rx=0, ry=0, rz=0, period=16):
    return struct.pack("iiiiiiii", 0, x, y, z, rx, ry, rz, period)


def _button(num, pressed=True):
    return struct.pack("iiiiiiii", 1 if pressed else 2, num, 0, 0, 0, 0,
                       0, 0)


@pytest.fixture
def win_sm(tmp_path, monkeypatch):
    import json
    cfg = tmp_path / "cfg.json"
    cfg.write_text(json.dumps({}))
    monkeypatch.setenv("BYRD3D_CONFIG", str(cfg))
    monkeypatch.setenv("BYRD3D_AUTOSAVE_DIR", str(tmp_path / "as"))
    # keep the navigator off the real daemon in tests
    monkeypatch.setenv("SPNAV_SOCKET", str(tmp_path / "nonexistent.sock"))
    from PySide6.QtWidgets import QApplication
    from blackbyrd3d.app import MainWindow
    import blackbyrd3d.ui.spacemouse as sm_mod
    monkeypatch.setattr(sm_mod, "SPNAV_SOCKET",
                        str(tmp_path / "nonexistent.sock"))
    monkeypatch.setattr(sm_mod.SpaceMouseNavigator, "_open_evdev",
                        lambda self: None)
    from blackbyrd3d.ui import spacemouse_mac, spacemouse_win
    monkeypatch.setattr(spacemouse_win, "listen", lambda nav, hwnd=None: None)
    monkeypatch.setattr(spacemouse_mac, "listen", lambda nav: False)
    w = MainWindow()
    a, b = socket.socketpair()      # AF_UNIX on POSIX, AF_INET on Windows
    w.spacemouse.attach_socket(b)
    app = QApplication.instance()
    yield w, w.spacemouse, a, app
    a.close()
    w._saved_revision = w.scene.revision
    w.close()


def _pump(app, ms=80):
    """Spin the event loop for a fixed spell, for when nothing should happen."""
    end = time.time() + ms / 1000
    while time.time() < end:
        app.processEvents()


def _pump_until(app, done, ms=3000):
    """Spin the event loop until the navigator has acted on what we sent.

    The feed is a socket, and socketpair() is AF_UNIX here but a loopback
    TCP pair on Windows, so bytes that arrive instantly on this machine can
    still be in flight when a fixed 80 ms runs out. That is why these
    passed one at a time and failed in the full run on a loaded box.
    Waiting for the effect rather than for the clock holds either way, and
    costs nothing when the effect is already there.
    """
    end = time.time() + ms / 1000
    while time.time() < end:
        app.processEvents()
        if done():
            return True
    return False


def test_twist_orbits_and_push_zooms(win_sm):
    w, sm, feed, app = win_sm
    cam = w.viewport.camera
    az0, dist0, target0 = cam.azimuth, cam.distance, cam.target.copy()
    feed.sendall(_motion(ry=350))          # full twist
    assert _pump_until(app, lambda: cam.azimuth != az0), "the twist never came"
    feed.sendall(_motion())                # let go
    assert _pump_until(app, lambda: not sm._tick_timer.isActive())
    az1 = cam.azimuth
    feed.sendall(_motion(z=350))           # push away = the model shrinks
    assert _pump_until(app, lambda: cam.distance > dist0), "the push never came"
    assert cam.azimuth == az1              # zoom does not orbit
    feed.sendall(_motion())
    feed.sendall(_motion(x=350, y=200))    # slide pans the target
    assert _pump_until(app, lambda: not (cam.target == target0).all()), (
        "the slide never came")


def test_events_coalesce_and_disabled_flag(win_sm):
    w, sm, feed, app = win_sm
    cam = w.viewport.camera
    d0 = cam.distance
    feed.sendall(b"".join(_motion(z=350) for _ in range(10)))
    assert _pump_until(app, lambda: cam.distance > d0), "the burst never came"
    _pump(app)                             # and let the rest of it land
    d1 = cam.distance
    w.cfg.set("spacemouse", "enabled", False)
    feed.sendall(_motion(z=350))
    _pump(app)                             # nothing to wait for: it must sit
    assert cam.distance == d1              # disabled: no movement


def test_buttons_run_commands(win_sm):
    w, sm, feed, app = win_sm
    from blackbyrd3d.core import geometry as g
    w.scene.add(g.make_box((100, 100, 0), 5, 5, 5))
    cam = w.viewport.camera
    feed.sendall(_button(0))               # default: zoomextents
    assert _pump_until(app, lambda: abs(float(cam.target[0]) - 102.5) < 1.0), (
        f"zoomextents never ran (target x {float(cam.target[0]):.2f})")
    import math
    feed.sendall(_button(1))               # default: perspective view
    assert _pump_until(
        app, lambda: cam.azimuth == pytest.approx(math.radians(-60), abs=0.01)
    ), f"the perspective view never came (azimuth {cam.azimuth:.4f})"


def test_layout_space_pans_sheet(win_sm):
    w, sm, feed, app = win_sm
    from blackbyrd3d.core.layout import Layout
    lay = Layout(name="Sheet 1")
    w.scene.layouts.append(lay)
    w.viewport.set_space(lay.id)
    lv = w.viewport.layout_view
    pan0 = lv.pan.copy()
    feed.sendall(_motion(x=350))
    assert _pump_until(app, lambda: lv.pan[0] != pan0[0]), "the slide never came"
    w.viewport.set_space("model")


def test_daemon_absent_is_quiet(win_sm):
    # navigator constructed against a nonexistent socket in the fixture:
    # attach_socket switched it on, but a fresh one must just idle
    w, sm, feed, app = win_sm
    import blackbyrd3d.ui.spacemouse as sm_mod
    nav = sm_mod.SpaceMouseNavigator(w)
    assert nav.source is None
    assert "no SpaceMouse source" in nav.status()


# -- how a held deflection becomes motion -------------------------------------

class _Cfg:
    def __init__(self, data=None):
        self.data = {"spacemouse": data or {}}

    def get(self, *keys, default=None):
        node = self.data
        for k in keys:
            if not isinstance(node, dict) or k not in node:
                return default
            node = node[k]
        return node


def test_the_report_rate_does_not_set_the_speed(win_sm):
    """Windows hands over every HID report where evdev drops repeats: a
    hundred reports of one deflection must move the view no further than
    one, or the view races off."""
    import struct as st
    w, sm, feed, app = win_sm
    cam = w.viewport.camera
    report = st.pack("<B6h", 1, 0, 0, 0, 0, 0, 300)
    az0 = cam.azimuth
    sm.hid_report(report)
    assert cam.azimuth == az0, "a report only says where the puck is"
    sm.move(0.1)
    once = cam.azimuth - az0
    for _ in range(100):
        sm.hid_report(report)
    az1 = cam.azimuth
    sm.move(0.1)
    assert cam.azimuth - az1 == pytest.approx(once)
    sm._rest()


def test_a_light_touch_is_ignored_and_full_deflection_is_full():
    from blackbyrd3d.ui.spacemouse import navigation, _FULL
    nav = navigation([5, 0, 0, 0, 0, 0], _Cfg())
    assert not any(nav.values()), "rest noise must not drift the view"
    assert navigation([_FULL, 0, 0, 0, 0, 0], _Cfg())["pan_x"] == 1.0
    half = navigation([_FULL / 2, 0, 0, 0, 0, 0], _Cfg())["pan_x"]
    assert 0 < half < 0.5, "small deflections move finer than linear"


def test_each_axis_turns_off_inverts_and_scales_on_its_own():
    from blackbyrd3d.ui.spacemouse import navigation, _FULL
    held = [0, 0, 0, _FULL, _FULL, 0]
    cfg = _Cfg({"axes": {"twist": {"invert": True, "speed": 0.5},
                         "tilt": {"on": False}}})
    nav = navigation(held, cfg)
    assert nav["twist"] == pytest.approx(-0.5)
    assert nav["tilt"] == 0.0


def test_the_older_group_inverts_still_count():
    from blackbyrd3d.ui.spacemouse import navigation, _FULL
    nav = navigation([0, 0, 0, _FULL, _FULL, 0],
                     _Cfg({"invert_orbit": True}))
    assert nav["tilt"] == -1.0 and nav["twist"] == -1.0
    nav = navigation([0, 0, 0, _FULL, _FULL, 0],
                     _Cfg({"invert_orbit": True,
                           "axes": {"twist": {"invert": False}}}))
    assert nav["tilt"] == -1.0 and nav["twist"] == 1.0


def test_dominant_keeps_only_the_strongest_axis():
    from blackbyrd3d.ui.spacemouse import navigation, _FULL
    held = [_FULL * 0.3, 0, 0, 0, _FULL * 0.8, 0]
    nav = navigation(held, _Cfg({"dominant": True}))
    assert nav["twist"] > 0 and nav["pan_x"] == 0.0


def test_zoom_can_sit_on_lift_instead_of_push():
    from blackbyrd3d.ui.spacemouse import navigation, _FULL
    nav = navigation([0, _FULL, 0, 0, 0, 0], _Cfg({"zoom_axis": "lift"}))
    assert nav["zoom"] == 1.0 and nav["pan_y"] == 0.0


def test_a_lost_release_stops_after_a_while(win_sm):
    w, sm, feed, app = win_sm
    import blackbyrd3d.ui.spacemouse as sm_mod
    sm._apply([0, 0, 0, 0, 300, 0], [])
    assert sm._tick_timer.isActive()
    sm._held_at -= sm_mod._STALE + 1
    sm._tick()
    assert not sm._tick_timer.isActive() and not any(sm.held)


def _screen_x_of_origin(w):
    import numpy as np
    vp = w.viewport
    cam = vp.camera
    right, _ = cam.right_up()
    return float(np.dot(np.zeros(3) - cam.target, right))


def test_the_model_follows_the_hand_and_camera_mode_turns_it_round(win_sm):
    w, sm, feed, app = win_sm
    cam = w.viewport.camera
    before = _screen_x_of_origin(w)
    sm._apply([300, 0, 0, 0, 0, 0], [])
    sm.move(0.1)
    sm._rest()
    assert _screen_x_of_origin(w) > before, "slide right: model goes right"

    w.cfg.set("spacemouse", "moves", "camera")
    dist0 = cam.distance
    sm._apply([0, 0, 300, 0, 0, 0], [])
    sm.move(0.1)
    sm._rest()
    assert cam.distance < dist0, "camera mode: push away flies in"


def test_settings_from_before_object_mode_keep_their_feel():
    from blackbyrd3d.ui.spacemouse import upgrade_settings
    names = ("pan_x", "pan_y", "zoom", "tilt", "twist")
    cad_user = {"axes": {n: {"on": True, "speed": 1.0,
                             "invert": n != "twist"} for n in names}}
    upgrade_settings(cad_user)
    assert cad_user["moves"] == "object"
    assert not any(cad_user["axes"][n]["invert"] for n in names)

    untouched = {"sensitivity": 1.5}
    upgrade_settings(untouched)
    assert untouched == {"sensitivity": 1.5, "moves": "object"}

    legacy = {"invert_orbit": True}
    upgrade_settings(legacy)
    assert "invert_orbit" not in legacy
    assert not legacy["axes"]["tilt"]["invert"]
    assert legacy["axes"]["twist"]["invert"]
    assert legacy["axes"]["pan_x"]["invert"]

    upgrade_settings(cad_user)
    assert not cad_user["axes"]["pan_x"]["invert"], "runs only once"
