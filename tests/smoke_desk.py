#!/usr/bin/env python3
"""Refract Desk smoke test. Needs a display and a GNOME session; NOT the
glasses.

    .venv/bin/python tests/smoke_desk.py [--outdir DIR]

Brings up the real three-monitor topology -- two Mutter virtual monitors and
a mirror of the laptop panel -- checks frames actually flow, drives the
layout controls, then asserts the virtual monitors are gone again on exit.
Creating and destroying monitors is visible on the desktop while it runs.
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np                                        # noqa: E402

from refract.core import displaymode                      # noqa: E402
from refract.core import settings as S                    # noqa: E402
from refract.core.render import App                       # noqa: E402
from refract.core.vdisplay import VIRTUAL_PRODUCT         # noqa: E402
from refract.desk.scene import DeskScene                  # noqa: E402

STEPS = []


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError("%s FAILED %s" % (name, detail))
    STEPS.append(name)
    print("  ok   %s%s" % (name, ("  " + detail) if detail else ""))


def frame(app, path=None):
    if app.scene:
        app.scene.update(app, 1.0 / 60.0)
    app.render_frame()
    if path:
        app.grab(path, quiet=True)


def virtual_count():
    try:
        return sum(1 for o in displaymode.list_outputs()
                   if VIRTUAL_PRODUCT.lower() in (o["product"] or "").lower())
    except Exception:
        return -1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--outdir", default="/tmp/refract-smoke-desk")
    a = ap.parse_args()
    os.makedirs(a.outdir, exist_ok=True)
    out = lambda n: os.path.join(a.outdir, n)          # noqa: E731

    if virtual_count() != 0:
        import subprocess
        running = subprocess.run(["pgrep", "-af", "python -m refract"],
                                 capture_output=True, text=True).stdout
        hint = ("a Refract session is already running and owns them:\n      %s"
                % running.strip().splitlines()[0]
                if "refract" in running else
                "no Refract is running, so these leaked from an earlier run")
        sys.exit("  %d virtual monitors already exist -- %s\n"
                 "  This test needs the desktop to itself; quit Refract and "
                 "re-run." % (virtual_count(), hint))
    check("no stray virtual monitors before we start", virtual_count() == 0)

    app = App(head=None, windowed=True, size_win=(1920, 540),
              config={"global": {}, "desk": {}})
    app._config_mod = type("N", (), {"save": staticmethod(lambda c: None)})()
    g = app.keys
    desk = DeskScene()
    t_enter = time.time()
    app.push(desk)
    enter_secs = time.time() - t_enter
    # entering must not block: pumping the capture to completion inside
    # enter() would freeze the whole shell for seconds
    check("entering desk does not block the shell", enter_secs < 2.0,
          "enter() took %.2fs" % enter_secs)

    check("desk picked a panel to mirror", bool(desk.mirror_connector),
          desk.mirror_connector or str(desk.failed))
    check("desk mirrors a REAL output, not the glasses",
          desk.mirror_connector != displaymode.glasses_connector(),
          "%s (glasses are %s)" % (desk.mirror_connector,
                                   displaymode.glasses_connector()))

    # -- bring-up ---------------------------------------------------------
    deadline = time.time() + 25.0
    while time.time() < deadline and not (desk.cap and desk.cap.ready()):
        frame(app)
        time.sleep(0.05)
    check("the virtual monitor streams came up", desk.cap.ready(),
          "%d pipelines" % len(desk.cap.pipelines))

    for _ in range(90):                 # let frames flow
        frame(app)
        time.sleep(0.02)
    check("two virtual monitors materialised", virtual_count() == 2,
          "%d virtual" % virtual_count())

    # NOT "is a sample pending right now": a static virtual monitor stops
    # producing buffers once it has painted, so an idle screen legitimately
    # has nothing queued. What matters is that content reached every screen.
    check("every screen has received content",
          all(n > 0 for n in desk.frames_written),
          "frames written: %s" % desk.frames_written)
    # The focus throttle is measured further down, once the pointer checks
    # below have had the quiet desktop they need.

    # Report (do not assert) whether the pointer would cross the screens in
    # the order the wearer sees them. Mutter parks virtual monitors at the
    # far right, so out of the box it does not -- which is what the opt-in
    # "Match desktop layout" setting exists to fix.
    from refract.desk.layout import pointer_order
    live = displaymode.logical_layout()
    order = desk._connector_order()
    crossing = [c for c in pointer_order(live) if c in order]
    matches = crossing == [c for c in order if c]
    print("  %s pointer order %s vs view order %s"
          % ("ok  " if matches else "NOTE", " ".join(crossing),
             " ".join(c or "?" for c in order)))
    check("desk can name the connector behind every screen",
          all(order), str(order))

    # The pointer must be IN the pixels: we re-render these screens in 3D, so
    # a cursor delivered as out-of-band metadata (Mutter cursor-mode 2) is a
    # cursor the wearer never sees -- which made the virtual monitors
    # unusable, since you cannot drag a window to a screen you cannot point
    # at. Warp it to two places and check the picture changes at each.
    def pointer_frame(x, y):
        desk.cap.move_pointer(0, x, y)
        last, n = None, 0
        for _ in range(40):
            desk.cap.pump(0.05)
            got = desk.cap.latest(0)
            if got:
                n += 1
                d, w, h = got
                last = np.frombuffer(d, np.uint8).reshape(h, w, 4)[:, :, :3]
        return None if last is None else last.astype(np.int16), n

    # Drain whatever the monitor's startup left queued, so a frame counted
    # below was caused by the warp.
    for _ in range(40):
        desk.cap.pump(0.05)
        desk.cap.latest(0)
    (pa, na), (pb, nb) = pointer_frame(400, 300), pointer_frame(1500, 800)
    check("the pointer can be placed on a virtual monitor at all",
          desk.cap.move_pointer(0, 960, 540) is True)
    if pa is None or pb is None:
        # KNOWN (GNOME 50.1, 2026-10-05): Mutter does not repaint a virtual
        # monitor when only its embedded cursor moves -- no frame at all,
        # while the same warps on the laptop panel's capture produce one
        # each. The pointer freezes on Desk's side screens until something
        # else on them changes. Reported, not asserted: it is Mutter's.
        print("  KNOWN  pointer moves produced no frame on the virtual "
              "monitor (%d, %d frames) -- Mutter does not repaint for a "
              "cursor-only change" % (na, nb))
    else:
        diff = np.abs(pa - pb).sum(axis=2)
        ys, xs = np.where(diff > 40)
        # Every changed pixel must be near one of the two warp targets: the
        # cursor left one and appeared at the other (plus whatever it
        # highlights). Pinning exact boxes would be pinning the cursor theme.
        near_b = (np.abs(xs - 1500) < 150) & (np.abs(ys - 800) < 150)
        near_a = (np.abs(xs - 400) < 150) & (np.abs(ys - 300) < 150)
        check("the pointer is drawn into the captured frame",
              near_b.any() and (near_a | near_b).all(),
              "%d changed px, %d near the target, %d far from both warps"
              % (len(xs), near_b.sum(), (~(near_a | near_b)).sum()))

    # Rearranging the desktop kills a RecordMonitor stream for good, so the
    # mirror must be started after the arrangement (and restarted on any
    # later one). Assert it is LIVE now, with arranging on by default.
    live_before = desk.frames_written[desk.mirror_index]
    for _ in range(60):
        frame(app)
        time.sleep(0.02)
    check("the mirror is still live after the desktop was rearranged",
          desk.frames_written[desk.mirror_index] > live_before,
          "arrange=%s, mirror frames %d -> %d"
          % (desk._cfg("arrange"), live_before,
             desk.frames_written[desk.mirror_index]))
    check("the mirror has its own capture session",
          desk.mcap is not None and desk.mcap is not desk.cap)

    # Every screen must refresh as often as its stream delivers -- a
    # throttled neighbour made windows dragged across, or text typed on a
    # screen at the edge of the view, lag by up to 125 ms. Measured against
    # a desktop kept deliberately BUSY -- a still panel produces no frames
    # to refresh with. Warping the pointer over the mirrored panel dirties
    # it reliably, since the cursor is composited into the frame. Runs after
    # the pointer checks, which need quiet.
    before = list(desk.frames_written)
    for i in range(90):
        desk.mcap.move_pointer(0, 400 + (i % 40) * 12, 300 + (i % 20) * 12)
        frame(app)
        time.sleep(0.02)
    busy = [desk.frames_written[i] - before[i] for i in range(3)]
    check("a busy screen is not throttled whether or not it is faced",
          busy[desk.mirror_index] >= 10,
          "frames while busy: %s, mirror=%d, facing=%d"
          % (busy, desk.mirror_index, desk._focused_index(app)))

    # Wait for a frame rather than assuming one is queued. A mirror of an
    # idle panel produces buffers only when something on it changes, so
    # "latest()" is legitimately None on a quiet desktop -- which is exactly
    # what this suite sees when it runs after the others rather than alone.
    mirror = None
    deadline = time.time() + 5.0
    while mirror is None and time.time() < deadline:
        frame(app)
        mirror = desk.mcap.latest(0)
        if mirror is None:
            time.sleep(0.02)
    check("the mirror hands back a frame", mirror is not None,
          "no buffer within 5 s")
    data, mw, mh = mirror
    arr = np.frombuffer(data, dtype=np.uint8).reshape(mh, mw, 4)[:, :, :3]
    check("the mirror carries real desktop pixels", float(arr.std()) > 8.0,
          "%dx%d std %.1f" % (mw, mh, arr.std()))

    frame(app, out("01-desk.png"))

    # -- layout -----------------------------------------------------------
    yaws = [s._geom["yaw"] for s in desk.screens]
    check("screens run left to right",
          yaws[0] < yaws[1] < yaws[2],
          "yaw = " + " ".join("%.3f" % y for y in yaws))
    check("the mirror sits in the centre", abs(yaws[desk.mirror_index]) < 1e-6,
          "centre yaw %.3f" % yaws[desk.mirror_index])

    # -- fill the view ----------------------------------------------------
    # A screen you look straight at must cover the whole frustum: that is
    # what puts one source pixel on one panel pixel and makes text readable.
    import math

    from refract.core.render import perspective
    proj = perspective(app.fov, 16.0 / 9.0)
    centre = desk.screens[desk.mirror_index]
    w = centre._geom["width_m"]
    h = w * centre.size_px[1] / centre.size_px[0]
    d = centre._geom["distance"]
    corner = np.array([w / 2.0, h / 2.0, -d, 1.0])
    clip = proj @ corner
    ndc = (clip[0] / clip[3], clip[1] / clip[3])
    check("a centred screen fills the whole view",
          abs(abs(ndc[0]) - 1.0) < 0.01 and abs(abs(ndc[1]) - 1.0) < 0.01,
          "corner lands at NDC %.3f, %.3f (want 1.000)" % ndc)
    check("screens are flat by default", desk._cfg("curve") == 0.0,
          "curve %.2f" % desk._cfg("curve"))

    expected = 2.0 * d * math.tan(math.radians(app.fov) * 0.5) * (16.0 / 9.0)
    check("fill width is derived from fov and distance",
          abs(w - expected) < 1e-6, "%.3f m" % w)

    schema = desk.settings_schema()
    labels = [s.label for s in schema]
    check("desk exposes a settings schema for the HUD",
          all(x in labels for x in ("Distance", "Screen size", "Curve",
                                    "Spacing", "Follow my head",
                                    "Reset layout")), " | ".join(labels))

    check("the size row is read-only while filling",
          next(s for s in schema if s.label == "Screen size").kind == S.INFO)

    dist = next(s for s in schema if s.label == "Distance")
    before = desk.screens[0]._geom["distance"]
    width_before = desk.screens[0]._geom["width_m"]
    S.adjust(app, dist, 1)
    frame(app)
    check("changing distance rebuilds the geometry",
          desk.screens[0]._geom["distance"] > before,
          "%.2f -> %.2f" % (before, desk.screens[0]._geom["distance"]))
    # fill mode keeps ANGULAR size constant: moving a screen away must grow
    # it, or it would shrink in view and stop filling
    check("filling keeps the screen filling when it moves",
          desk.screens[0]._geom["width_m"] > width_before,
          "%.2f -> %.2f m" % (width_before,
                              desk.screens[0]._geom["width_m"]))

    spacing = next(s for s in schema if s.label == "Spacing")
    # measured fresh: the distance change above already altered the arc,
    # because each screen's angular width shrinks as it moves away
    span_before = desk.screens[2]._geom["yaw"] - desk.screens[0]._geom["yaw"]
    S.adjust(app, spacing, 1)
    frame(app)
    span_after = desk.screens[2]._geom["yaw"] - desk.screens[0]._geom["yaw"]
    check("changing spacing widens the arc", span_after > span_before,
          "%.3f -> %.3f rad" % (span_before, span_after))

    # -- layout presets --------------------------------------------------
    import math as _m
    preset = next(s for s in schema if s.label == "Layout preset")

    def step_deg():
        return _m.degrees(desk.screens[1]._geom["yaw"]
                          - desk.screens[0]._geom["yaw"])

    def width_deg():
        g = desk.screens[0]._geom
        return _m.degrees(2 * _m.atan2(g["width_m"] / 2, g["distance"]))

    check("editing a layout row by hand made the preset 'custom'",
          S.get(app, preset) == "custom", str(S.get(app, preset)))
    S.set_value(app, preset, "tight")
    frame(app)
    check("tight: screens 40 deg apart, still filling the view",
          abs(step_deg() - 40.0) < 0.5 and desk._cfg("fill") is True,
          "step %.1f deg" % step_deg())
    S.set_value(app, preset, "compact")
    frame(app)
    check("compact: smaller screens, ~52 deg apart",
          desk._cfg("fill") is False and abs(width_deg() - 50.0) < 1.0
          and abs(step_deg() - 52.0) < 1.0,
          "width %.1f deg, step %.1f deg" % (width_deg(), step_deg()))
    S.set_value(app, preset, "wide")
    frame(app)
    check("wide: back to filling the view, neighbours far apart",
          desk._cfg("fill") is True and step_deg() > 70.0,
          "step %.1f deg" % step_deg())
    check("a preset is not the same as an edit (stays 'wide')",
          S.get(app, preset) == "wide")
    schema = desk.settings_schema()
    S.adjust(app, next(s for s in schema if s.label == "Spacing"), 1)
    check("editing a row afterwards flips it back to custom",
          S.get(app, preset) == "custom")
    S.set_value(app, preset, "wide")
    frame(app)

    # -- keys and control words ------------------------------------------
    # read through _cfg, which falls back to the defaults -- a key only
    # exists in the config once something has written it
    d0 = desk._cfg("distance")
    desk.on_key(app, g.KEY_LEFT_BRACKET, 0, g.PRESS, 0)
    check("[ pulls the screens nearer", desk._cfg("distance") < d0,
          "%.2f -> %.2f" % (d0, desk._cfg("distance")))
    s0 = desk._screen_width()
    desk.on_key(app, g.KEY_EQUAL, 0, g.PRESS, 0)
    check("= leaves fill mode and takes manual control",
          desk._cfg("fill") is False)
    check("= makes them bigger, starting from the filled size",
          desk._screen_width() > s0, "%.2f -> %.2f m" % (s0,
                                                         desk._screen_width()))
    check("smooth lines are on by default",
          all(s.smooth for s in desk.screens))
    app.config["desk"]["smooth"] = False
    frame(app)
    check("...and the setting reaches every screen",
          not any(s.smooth for s in desk.screens))
    del app.config["desk"]["smooth"]
    frame(app)

    c0 = desk._cfg("curve")
    desk.on_key(app, g.KEY_C, 0, g.PRESS, 0)
    check("c toggles the curve", desk._cfg("curve") != c0,
          "%.1f -> %.1f" % (c0, desk._cfg("curve")))

    app.command("follow")
    check("the control file toggles follow", desk._cfg("follow") is True)
    d1, s1 = desk._cfg("distance"), desk._cfg("size")
    app.command("nearer")
    app.command("bigger")
    check("control words drive the layout too",
          desk._cfg("distance") < d1 and desk._cfg("size") > s1,
          "%.2f m, %.2f m" % (desk._cfg("distance"), desk._cfg("size")))

    # follow easing must not move the screens until the head turns past the
    # threshold -- with no head at all it must stay exactly put
    frame(app)
    check("follow does not drift with a still head",
          abs(desk.follow_yaw) < 1e-9, "%.6f deg" % desk.follow_yaw)

    reset = next(s for s in desk.settings_schema()
                 if s.label == "Reset layout")
    S.activate(app, reset)
    frame(app)
    check("reset restores the default layout",
          app.config["desk"] == {} or
          app.config["desk"].get("distance") is None,
          str(app.config["desk"]))
    check("reset re-applies the default distance",
          abs(desk.screens[0]._geom["distance"] - 1.2) < 1e-6,
          "%.2f m" % desk.screens[0]._geom["distance"])

    frame(app, out("02-desk-reset.png"))

    # -- teardown ---------------------------------------------------------
    app.scenes.pop().exit(app)
    time.sleep(1.0)
    check("exiting desk removes the virtual monitors", virtual_count() == 0,
          "%d left" % virtual_count())

    while app.scenes:
        app.scenes.pop().exit(app)
    app.close()
    print("\n  %d checks passed;  frames in %s" % (len(STEPS), a.outdir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
