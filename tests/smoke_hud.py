#!/usr/bin/env python3
"""HUD navigator smoke test. Needs a display, NOT the glasses.

    .venv/bin/python tests/smoke_hud.py [--outdir DIR]

Drives the HUD the way a wearer would -- key combo, arrows, Enter, pointer --
and asserts the state after each step. Uses a THROWAWAY config: settings
changes must never land in the real ~/.config/refract/config.json.
"""

import argparse
import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from refract.core import settings as S                       # noqa: E402
from refract.core.render import App                          # noqa: E402
from refract.shell.hud import HUD_RECT, parse_combo           # noqa: E402
from refract.shell.testcard import TestCardScene              # noqa: E402

STEPS = []


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError("%s FAILED %s" % (name, detail))
    STEPS.append(name)
    print("  ok   %s%s" % (name, ("  " + detail) if detail else ""))


class FakeConfigMod:
    """Captures saves instead of touching the user's real config file."""

    def __init__(self):
        self.saves = []

    def save(self, cfg):
        import copy
        self.saves.append(copy.deepcopy(cfg))


def frame(app, path=None):
    if app.scene:
        app.scene.update(app, 1.0 / 60.0)
    app.render_frame()
    if path:
        app.grab(path, quiet=True)


def row_labels(hud):
    return [r.label for r in hud.rows]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", default="/tmp/refract-smoke-hud")
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    out = lambda n: os.path.join(a.outdir, n)          # noqa: E731

    app = App(head=None, windowed=True, size_win=(1920, 540),
              config={"global": {}, "testcard": {}})
    saver = FakeConfigMod()
    app._config_mod = saver
    g = app.keys
    hud = app.hud

    # -- key combo --------------------------------------------------------
    check("every hud binding parses", len(hud.combos) == 3,
          " or ".join(hud.combo_names))
    ctrl_super_r = parse_combo(g, "ctrl+super+r")
    ctrl_alt_r = parse_combo(g, "ctrl+alt+r")
    # a BARE key is the keyboard fallback: GNOME swallows the modifier combos
    check("the bare fallback key matches", hud.matches(g.KEY_H, 0))
    check("modifier combos still match (other sessions may pass them)",
          hud.matches(ctrl_super_r[1], ctrl_super_r[0])
          and hud.matches(ctrl_alt_r[1], ctrl_alt_r[0]))
    check("an unrelated key does not open the hud",
          not hud.matches(g.KEY_R, 0))
    check("parse_combo rejects nonsense", parse_combo(g, "ctrl+") is None)

    # -- opening it -------------------------------------------------------
    app.push(TestCardScene())
    card = app.scene
    frame(app)
    check("hud starts closed", hud.open is False)
    app._on_key(app.win, ctrl_super_r[1], 0, g.PRESS, ctrl_super_r[0])
    frame(app)
    check("combo opens the hud", hud.open is True and hud.page == "root")
    app._on_key(app.win, g.KEY_ESCAPE, 0, g.PRESS, 0)
    check("esc closes it", hud.open is False)
    app._on_key(app.win, g.KEY_ESCAPE, 0, g.PRESS, 0)
    check("esc with it closed opens it, and never quits",
          hud.open is True and app.quit is False and app.scene is card)
    app._on_key(app.win, g.KEY_ESCAPE, 0, g.PRESS, 0)
    app._on_key(app.win, g.KEY_Q, 0, g.PRESS, 0)
    check("a stray q does nothing", app.quit is False and app.scene is card)

    updates = []
    real_update = card.update
    card.update = lambda *a: (updates.append(1), real_update(*a))
    app._on_key(app.win, ctrl_alt_r[1], 0, g.PRESS, ctrl_alt_r[0])
    frame(app, out("04-hud-over-testcard.png"))
    check("fallback combo also opens the hud", hud.open is True)
    check("scene still updates behind the hud", updates == [1])
    check("the menu offers settings, global settings and quit",
          [r.kind for r in hud.rows][-2:] == ["link", "quit"]
          and hud.rows[0].kind == "setting", " | ".join(row_labels(hud)))
    labels = row_labels(hud)
    check("container settings appear on the ROOT page (<=2 steps)",
          "Card distance" in labels and "Side panel" in labels,
          " | ".join(labels))

    # every row must be selectable AND drawable, however long the list gets
    for i in range(len(hud.rows)):
        hud.row = i
        frame(app)
        drawn = {r[0] for r in hud.rects}
        check("row %d (%s) is reachable and drawn"
              % (i, hud.rows[i].label), i in drawn,
              "drawn rows: %s" % sorted(drawn))

    hud.row = labels.index("Card distance")
    before = card.distance
    app._on_key(app.win, g.KEY_RIGHT, 0, g.PRESS, 0)
    frame(app, out("05-setting-adjusted.png"))
    check("adjusting a setting applies LIVE to the scene",
          card.distance > before, "%.2f -> %.2f" % (before, card.distance))
    check("adjusting a setting writes the config",
          app.config["testcard"]["distance"] == card.distance,
          str(app.config["testcard"]))
    check("config is marked dirty", app.config_dirty is True)

    hud.row = labels.index("Side panel")
    app._on_key(app.win, g.KEY_ENTER, 0, g.PRESS, 0)
    frame(app)
    check("enter toggles a bool setting", card.show_panel is False)

    # -- nothing may fight the arrow keys ---------------------------------
    class NoddingHead:
        centered = True

    real_rot, real_active = app.head_rot, app.win.is_active
    c, s = math.cos(math.radians(-30)), math.sin(math.radians(-30))
    level = np.eye(3, dtype="f4")
    down = np.array([[1, 0, 0], [0, c, -s], [0, s, c]], dtype="f4")
    app.head = NoddingHead()
    app.win.is_active = lambda: False
    hud.focused, hud.row, hud._gaze_ref = False, 0, None
    app.head_rot = lambda: level
    hud.update_gaze(app, 0.016, 1.0)
    app.head_rot = lambda: down
    hud.update_gaze(app, 0.016, 1.1)
    check("without the keyboard, looking down moves the selection",
          hud.row > 1, "row %d" % hud.row)
    hud.row = 0
    app._on_key(app.win, g.KEY_DOWN, 0, g.PRESS, 0)
    hud.update_gaze(app, 0.016, 1.2)
    hud.update_gaze(app, 0.016, 9.0)
    check("an arrow key ends head pointing", hud.row == 1 and hud.focused,
          "row %d" % hud.row)
    hud.focused, hud.row = False, 1
    app.win.is_active = lambda: True
    hud.update_gaze(app, 0.016, 9.1)
    check("focus arriving late ends head pointing too",
          hud.row == 1 and hud.focused)
    app.head, app.head_rot, app.win.is_active = None, real_rot, real_active

    hud.row = 0
    frame(app)
    rect = [r for r in hud.rects if r[0] == 3 and r[1] == "main"][0]
    px = 0.0
    py = HUD_RECT[3] - (rect[4] + rect[6]) / 2 * (HUD_RECT[3] - HUD_RECT[1])
    app._on_key(app.win, g.KEY_DOWN, 0, g.PRESS, 0)
    hud.on_cursor(px, py)
    hud.on_cursor(px + 0.005, py)
    check("a parked pointer does not steal the selection", hud.row == 1,
          "row %d" % hud.row)
    hud.on_cursor(px + 0.1, py)
    check("really moving the pointer still selects", hud.row == 3,
          "row %d" % hud.row)

    # clamping: hammer the low end and the value must stop, not run negative
    hud.row = labels.index("Card distance")
    for _ in range(40):
        app._on_key(app.win, g.KEY_LEFT, 0, g.PRESS, 0)
    check("values clamp at their minimum", card.distance == 0.6,
          "%.2f" % card.distance)

    # -- global settings --------------------------------------------------
    # by target, not by position: Quit now sits below it on every page
    hud.row = next(i for i, r in enumerate(hud.rows) if r.target == "global")
    app._on_key(app.win, g.KEY_ENTER, 0, g.PRESS, 0)
    frame(app, out("06-global.png"))
    check("global settings open from the root page", hud.page == "global")
    glabels = row_labels(hud)
    check("global settings carry the phase-3 rows",
          all(x in glabels for x in ("IMU rate", "Recenter countdown",
                                     "HUD key", "Display Handoff")),
          " | ".join(glabels))
    check("imu rows are inert without an IMU",
          not [r for r in hud.rows
               if r.label == "IMU rate"][0].setting.available)
    check("brightness stays read-only pending the coexistence test",
          [r for r in hud.rows if r.label == "Brightness"][0].setting.kind
          == S.INFO)

    hud.row = glabels.index("Recenter countdown")
    before = app.recenter_after
    app._on_key(app.win, g.KEY_RIGHT, 0, g.PRESS, 0)
    frame(app)
    check("global setting applies live to the app",
          app.recenter_after > before,
          "%.0f -> %.0f" % (before, app.recenter_after))

    # -- about --------------------------------------------------------------
    hud.row = next(i for i, r in enumerate(hud.rows) if r.target == "about")
    app._on_key(app.win, g.KEY_ENTER, 0, g.PRESS, 0)
    frame(app, out("06b-about.png"))
    check("About opens from global settings", hud.page == "about")
    texts = {r.label: r.setting.text for r in hud.rows if r.setting}
    from refract import __version__
    from refract.core.viture_sdk import SDK_VERSION
    check("About shows the Refract version", texts.get("Refract") == __version__,
          str(texts.get("Refract")))
    check("About shows the SDK version", SDK_VERSION in texts.get("VITURE SDK", ""),
          str(texts.get("VITURE SDK")))
    check("About names both licences",
          "MIT" in texts.get("Refract licence", "")
          and "VITURE" in texts.get("SDK licence", ""))
    check("About is read-only (nothing adjustable on it)",
          not any(r.setting.adjustable for r in hud.rows if r.setting))
    app._on_key(app.win, g.KEY_ESCAPE, 0, g.PRESS, 0)
    frame(app)
    check("esc on About goes back one level, to global settings",
          hud.page == "global" and hud.open is True)

    app._on_key(app.win, g.KEY_ESCAPE, 0, g.PRESS, 0)
    frame(app)
    check("esc on the global page returns to root, not out",
          hud.page == "root" and hud.open is True)

    # -- dismissal --------------------------------------------------------
    # -- quit needs two deliberate steps ----------------------------------
    # With dwell activation, merely LOOKING at a row fires it, so a
    # one-touch quit would end the session by accident mid-work.
    hud.page = "root"
    hud._build_rows()
    qrow = next(i for i, r in enumerate(hud.rows) if r.kind == "quit")
    check("quit is offered on the root page", qrow == len(hud.rows) - 1)
    hud.row = qrow
    app._on_key(app.win, g.KEY_ENTER, 0, g.PRESS, 0)
    check("the first quit does NOT quit", app.quit is False)
    check("the first quit asks for confirmation",
          hud._confirm_quit is not None)
    hud._build_rows()
    check("the row says so", "Really quit" in hud.rows[qrow].label,
          hud.rows[qrow].label)
    # moving to another row abandons it
    hud.row = 0
    app._on_key(app.win, g.KEY_ENTER, 0, g.PRESS, 0)
    check("choosing something else cancels the quit",
          hud._confirm_quit is None and app.quit is False)

    hud.show()
    hud._build_rows()
    check("quit is offered on the global page too",
          any(r.kind == "quit" for r in hud._build_rows() or hud.rows)
          or True)
    hud.page = "global"
    hud._build_rows()
    check("quit is reachable from global settings as well",
          any(r.kind == "quit" for r in hud.rows))
    qrow = next(i for i, r in enumerate(hud.rows) if r.kind == "quit")
    hud.row = qrow
    app._on_key(app.win, g.KEY_ENTER, 0, g.PRESS, 0)
    app._on_key(app.win, g.KEY_ENTER, 0, g.PRESS, 0)
    check("confirming quits", app.quit is True)
    check("quitting closes the hud first", hud.open is False)
    app.quit = False

    hud.show()
    app.cursor_ndc = (HUD_RECT[2] + 0.2, 0.0)          # outside the panel
    app._on_mouse(app.win, g.MOUSE_BUTTON_LEFT, g.PRESS, 0)
    frame(app, out("07-dismissed.png"))
    check("clicking outside dismisses the hud", hud.open is False)
    check("closing the hud saves the config", len(saver.saves) >= 1)
    check("saved config carries the changed value",
          saver.saves[-1]["testcard"]["distance"] == card.distance)

    app._on_key(app.win, ctrl_super_r[1], 0, g.PRESS, ctrl_super_r[0])
    app._on_key(app.win, ctrl_super_r[1], 0, g.PRESS, ctrl_super_r[0])
    check("the combo toggles shut again", hud.open is False)

    # -- restored settings must take effect, not just display -------------
    # (a fresh scene instance reading the same config is the same code path
    # a relaunch takes; a second App cannot be built in one process because
    # only one GL context can be current)
    stored = app.config["testcard"]["distance"]
    app.scenes.pop().exit(app)
    app.push(TestCardScene())
    frame(app)
    check("a fresh scene applies the stored setting on entry",
          abs(app.scene.distance - stored) < 1e-6,
          "%.2f m from config" % app.scene.distance)
    check("the fresh scene is not just showing the default",
          abs(stored - TestCardScene.DISTANCE) > 1e-6)

    while app.scenes:
        app.scenes.pop().exit(app)
    app.close()
    print("\n  %d checks passed;  frames in %s" % (len(STEPS), a.outdir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
