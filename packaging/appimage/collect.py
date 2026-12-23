"""Copy from a conda environment only what Refract needs.

    collect.py ENV APPDIR

Starts from the Python modules, GStreamer plugins, typelibs and PipeWire
modules Refract loads, then follows library dependencies (read from the
files, not guessed). The host's graphics stack is left out: the driver has
to match the machine.
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys

env, app = map(os.path.abspath, sys.argv[1:3])
elib, alib = env + "/lib", app + "/usr/lib"
HOST = re.compile(r"lib(EGL|GL|GLX|GLdispatch|OpenGL|GLESv\d.*|gbm|drm(_\w+)?)\.so")
PLUGINS = ["coreelements", "app", "videoconvertscale", "typefindfunctions"]
MODULES = ["gi", "cairo", "numpy", "PIL", "moderngl", "_moderngl",
           "glcontext"]
TYPELIBS = ["Gtk-4.0", "Gdk-4.0", "Gsk-4.0", "Graphene-1.0", "Pango-1.0",
            "PangoCairo-1.0", "GdkPixbuf-2.0", "HarfBuzz-0.0", "cairo-1.0",
            "freetype2-2.0", "GdkWayland-4.0", "GdkX11-4.0", "xlib-2.0",
            "Gst*", "GLib*", "GObject*", "Gio*", "GModule*", "GIRepository*"]

copied = set()


def put(src):
    dst = app + "/usr" + src[len(env):]
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    real = os.path.realpath(src)
    if real != src and real.startswith(elib + "/lib") and \
            os.path.dirname(real) == os.path.dirname(src):
        put(real)                 # one copy, however many names it has
        if not os.path.lexists(dst):
            os.symlink(os.path.basename(real), dst)
        return
    shutil.copy2(real, dst)
    if ".so" in os.path.basename(src) or "/bin/" in src:
        copied.add(dst)


def tree(rel, skip=()):
    for root, dirs, files in os.walk(env + "/" + rel):
        dirs[:] = [d for d in dirs if d not in ("__pycache__",) + tuple(skip)]
        for f in files:
            if not f.endswith((".a", ".pyc", ".pyi", ".h")):
                put(os.path.join(root, f))


py = "python%d.%d" % sys.version_info[:2]
put(env + "/bin/python3")
tree("lib/" + py, skip=("site-packages", "test", "tests", "idlelib",
                        "tkinter", "turtledemo", "ensurepip", "lib2to3",
                        "config-3.13-x86_64-linux-gnu"))
for m in MODULES:
    site = "lib/%s/site-packages/" % py
    if os.path.isdir(env + "/" + site + m):
        tree(site + m, skip=("tests",))
    for f in glob.glob(env + "/" + site + m + ".*"):
        if os.path.isfile(f):
            put(f)
for p in PLUGINS:
    put("%s/gstreamer-1.0/libgst%s.so" % (elib, p))
tree("lib/pipewire-0.3")
tree("lib/spa-0.2/support")
tree("lib/spa-0.2/videoconvert")
tree("share/pipewire")
tree("share/xkeyboard-config-2")
tree("etc/fonts")

wanted = []
for t in TYPELIBS:
    for f in glob.glob("%s/girepository-1.0/%s.typelib" % (elib, t)):
        put(f)
        wanted += re.findall(rb"lib[\w.+-]+\.so[.\d]*", open(f, "rb").read())
schemas = env + "/share/glib-2.0/schemas"
dst = app + "/usr/share/glib-2.0/schemas"
os.makedirs(dst, exist_ok=True)
for f in glob.glob(schemas + "/org.gtk.gtk4.*.xml"):
    shutil.copy(f, dst)
subprocess.run([env + "/bin/glib-compile-schemas", dst], check=True)

# -- library dependencies ----------------------------------------------------
objdump = os.path.dirname(env) + "/build/bin/x86_64-conda-linux-gnu-objdump"


def needed(path):
    out = subprocess.run([objdump, "-p", path], capture_output=True,
                         text=True).stdout
    return re.findall(r"NEEDED\s+(\S+)", out)


todo = {w.decode() for w in wanted}
for root, _d, files in os.walk(alib):
    for f in files:
        if ".so" in f:
            copied.add(os.path.join(root, f))
done, host = set(), set()
for path in list(copied):
    todo.update(needed(path))
while todo:
    name = todo.pop()
    if name in done:
        continue
    done.add(name)
    if HOST.match(name) or not os.path.exists("%s/%s" % (elib, name)):
        host.add(name)
        continue
    put("%s/%s" % (elib, name))
    todo.update(needed("%s/%s" % (elib, name)))
print("  from the host:", " ".join(sorted(host)))

# -- licences ----------------------------------------------------------------
n = 0
for meta in glob.glob(env + "/conda-meta/*.json"):
    pkg = os.path.basename(meta)[:-5]
    with open(meta) as f:
        src = json.load(f)["extracted_package_dir"] + "/info/licenses"
    if os.path.isdir(src):
        shutil.copytree(src, "%s/usr/share/licenses/%s" % (app, pkg),
                        dirs_exist_ok=True)
        n += 1
print("  licences from %d packages" % n)
if not n:
    sys.exit("no licence files found")
