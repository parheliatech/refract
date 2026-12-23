"""Laptop panel backlight, for working in privacy.

Desk's centre screen is a MIRROR of the laptop panel, which rules out the
obvious implementation: turning the output off would kill the very thing the
wearer is looking at, and disabling a monitor in Mutter's config leaves
anyone whose glasses then fail with no usable display at all.

Killing the BACKLIGHT instead leaves the compositor untouched. Mutter still
paints the panel and our capture still reads those pixels, so the centre
screen keeps working while the physical panel goes dark to anyone nearby.
It is also recoverable by hand: the brightness keys still work, so a crash
with the light off is an annoyance rather than a blind terminal.

Two ways to do it, tried in this order:

  logind   Session.SetBrightness, which lets the logged-in user set
           /sys/class/backlight without root. Not tied to any desktop, and
           goes all the way to 0.
  Mutter   DisplayConfig.SetBacklight, for systems without logind. Stops at
           Mutter's minimum (about 1%), so the panel is very dim, not dark.

(GNOME's settings daemon offered this until GNOME 49 removed it.)
"""

import glob
import os

SYSFS = "/sys/class/backlight"


def _read(path):
    with open(path) as f:
        return f.read().strip()


def _panel_device():
    """The sysfs backlight that drives the built-in panel, or None.

    There can be several: firmware ones are preferred over raw ones, as the
    kernel documentation asks, and one whose connector is not in use (the
    other GPU of a hybrid laptop) is passed over.
    """
    rank = {"firmware": 0, "platform": 1, "raw": 2}
    found = []
    for d in sorted(glob.glob(os.path.join(SYSFS, "*"))):
        try:
            kind = _read(os.path.join(d, "type"))
        except OSError:
            continue
        try:
            unused = _read(os.path.join(d, "device", "enabled")) == "disabled"
        except OSError:
            unused = False
        found.append((unused, rank.get(kind, 3), d))
    return min(found)[2] if found else None


class Logind:
    name = "logind"
    floor = 0

    def get(self):
        """(level, maximum) in the panel's own units, or None."""
        d = _panel_device()
        if d is None:
            return None
        try:
            return (int(_read(os.path.join(d, "brightness"))),
                    int(_read(os.path.join(d, "max_brightness"))))
        except (OSError, ValueError):
            return None

    def set(self, level):
        try:
            from gi.repository import Gio, GLib
            d = _panel_device()
            if d is None:
                return False
            Gio.bus_get_sync(Gio.BusType.SYSTEM, None).call_sync(
                "org.freedesktop.login1",
                "/org/freedesktop/login1/session/auto",
                "org.freedesktop.login1.Session", "SetBrightness",
                GLib.Variant("(ssu)", ("backlight", os.path.basename(d),
                                       int(level))),
                None, Gio.DBusCallFlags.NONE, 2000, None)
            return True
        except Exception:                                 # noqa: BLE001
            return False


class Mutter:
    name = "mutter"
    floor = 0               # the panel's minimum, once get() has seen it

    BUS = "org.gnome.Mutter.DisplayConfig"
    PATH = "/org/gnome/Mutter/DisplayConfig"

    def _call(self, iface, method, args):
        from gi.repository import Gio
        return Gio.bus_get_sync(Gio.BusType.SESSION, None).call_sync(
            self.BUS, self.PATH, iface, method, args, None,
            Gio.DBusCallFlags.NONE, 2000, None)

    def _panel(self):
        from gi.repository import GLib
        serial, panels = self._call(
            "org.freedesktop.DBus.Properties", "Get",
            GLib.Variant("(ss)", (self.BUS, "Backlight"))).unpack()[0]
        return serial, next(p for p in panels if p.get("value", -1) >= 0)

    def get(self):
        try:
            _serial, p = self._panel()
            self.floor = int(p.get("min", 0))
            return int(p["value"]), int(p["max"])
        except Exception:                                 # noqa: BLE001
            return None

    def set(self, level):
        try:
            from gi.repository import GLib
            serial, p = self._panel()
            self._call(self.BUS, "SetBacklight", GLib.Variant(
                "(usi)", (serial, p["connector"], int(level))))
            return True
        except Exception:                                 # noqa: BLE001
            return False


CONTROLS = (Logind(), Mutter())


def _marker_path():
    from refract.core.config import runtime_dir
    return os.path.join(runtime_dir(), "refract.backlight")


def _drop_marker():
    try:
        os.unlink(_marker_path())
    except OSError:
        pass


def recover_stale():
    """Undo a blanking that outlived the process that did it.

    A normal exit, an exception and now SIGTERM all restore the panel. A
    SIGKILL cannot: no code of ours runs. So blanking also drops a marker
    recording the previous level, and this puts it back the next time
    Refract starts. The brightness keys are the other way out, and they keep
    working throughout -- that is the reason this feature dims the panel
    instead of switching the output off, which would leave no way back.
    """
    try:
        name, level = _read(_marker_path()).split()
        level = int(level)
    except (OSError, ValueError):
        _drop_marker()
        return False
    _drop_marker()
    control = next((c for c in CONTROLS if c.name == name), None)
    now = control.get() if control else None
    # above the floor means someone already turned it back up by hand
    if now and now[0] <= control.floor < level and control.set(level):
        print("  backlight: restored after an unclean exit", flush=True)
        return True
    return False


class Backlight:
    """Blank and restore, remembering what it was.

    Restoring is the important half: never leave someone staring at a dark
    laptop because a scene exited badly. exit(), park(), quit and SIGTERM
    all call restore(), and it is safe to call when nothing was blanked.
    """

    def __init__(self):
        self.saved = None           # the level to go back to
        self._control = None        # whichever of CONTROLS blanked it

    @property
    def blanked(self):
        return self.saved is not None

    def blank(self):
        if self.blanked:
            return True
        for control in CONTROLS:
            now = control.get()
            if now is None:
                continue
            level, top = now
            # the marker goes down FIRST, so there is no moment at which a
            # SIGKILL leaves a dark panel and no record of how it was
            try:
                with open(_marker_path(), "w") as f:
                    f.write("%s %d" % (control.name, level))
            except OSError:
                pass
            if control.set(control.floor):
                self.saved, self._control = level, control
                print("  backlight: laptop panel blanked through %s "
                      "(was %d%%)" % (control.name,
                                      round(100.0 * level / max(1, top))),
                      flush=True)
                return True
            _drop_marker()
        print("  backlight: no brightness control on this panel", flush=True)
        return False

    def restore(self):
        if not self.blanked:
            return False
        level, self.saved = self.saved, None
        if not self._control.set(level):
            # keep the marker: the next start tries again
            print("  backlight: could not restore the laptop panel -- use "
                  "the brightness keys", flush=True)
            return False
        _drop_marker()
        print("  backlight: laptop panel restored", flush=True)
        return True
