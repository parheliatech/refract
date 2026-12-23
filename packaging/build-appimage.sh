#!/usr/bin/env bash
# Build Refract as an AppImage: one file, no installation, for distributions
# the .deb does not cover.
#
#   packaging/build-appimage.sh    -> dist/Refract-<version>-x86_64.AppImage
#
# Built from the COMMITTED tree, on top of the .deb's staging folder
# (in a work folder: dist/ keeps its .deb). GTK,
# GStreamer, PipeWire's client and Python come from conda-forge, which builds
# them against an old glibc; the graphics driver stack (EGL, GL, gbm, drm) must
# be the host's and is left out. VITURE's library sets the floor: glibc 2.34.
#
# Needs what build-deb.sh needs, plus curl. Every download is pinned by hash.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
REPO=$PWD
HERE=$REPO/packaging/appimage
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/refract-build"
# A fixed path without a user name: conda writes it into the binaries.
WORK=/tmp/refract-appimage-build
say() { printf '  %s\n' "$*"; }
die() { printf 'build-appimage: %s\n' "$*" >&2; exit 1; }

PW_VERSION=1.6.12      # the pipewire in runtime.lock
fetch() {  # name sha256 url
  local f=$CACHE/$1
  [ -s "$f" ] && echo "$2  $f" | sha256sum --quiet -c - 2>/dev/null && return
  say "downloading $1"
  curl -fsSL --retry 2 -o "$f" "$3"
  echo "$2  $f" | sha256sum --quiet -c - || { rm -f "$f"; die "$1 does not match its pinned hash"; }
}
mkdir -p "$CACHE"
fetch micromamba-2.10.0 443d1d661dae658b6759b11202ab3f914678e4a0fff571d27c0d574182d1b520 \
  https://github.com/mamba-org/micromamba-releases/releases/download/2.10.0-0/micromamba-linux-64
fetch pipewire-$PW_VERSION.tar.gz 73dd5d5c7e67993d33de0930df5189bd5cb8883d8e3c81ab7866b1370f029eb3 \
  https://github.com/PipeWire/pipewire/archive/refs/tags/$PW_VERSION.tar.gz
fetch dejavu-2.37.tar.bz2 fa9ca4d13871dd122f61258a80d01751d603b4d3ee14095d65453b4e846e17d7 \
  https://github.com/dejavu-fonts/dejavu-fonts/releases/download/version_2_37/dejavu-fonts-ttf-2.37.tar.bz2
fetch appimagetool-1.9.1 ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0 \
  https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage
fetch appimage-runtime-20251108 2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d \
  https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64
chmod +x "$CACHE/micromamba-2.10.0" "$CACHE/appimagetool-1.9.1"

rm -rf "$WORK"; mkdir -p "$WORK"; trap 'rm -rf "$WORK"' EXIT
DIST=$WORK/deb packaging/build-deb.sh
VERSION=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' refract/__init__.py)
STAGE=$WORK/deb/stage/refract_${VERSION}_amd64

export MAMBA_ROOT_PREFIX=$CACHE/mamba
for part in runtime build; do
  say "unpacking the $part packages"
  HOME=$WORK "$CACHE/micromamba-2.10.0" create -y -q --no-rc -p "$WORK/$part" \
    --file "$HERE/$part.lock" >"$WORK/$part.log" 2>&1 || { tail -5 "$WORK/$part.log"; die "$part packages"; }
done
ENV=$WORK/runtime
CC=$WORK/build/bin/x86_64-conda-linux-gnu-gcc

APP=$WORK/AppDir; L=$APP/usr/lib
mkdir -p "$APP/usr/bin" "$L/refract-boot" "$APP/usr/share/fonts" "$APP/usr/share/glib-2.0"

say "compiling PipeWire's GStreamer plugin and the capture fast path"
mkdir -p "$WORK/pw/cfg" "$L/gstreamer-1.0"
tar -xzf "$CACHE/pipewire-$PW_VERSION.tar.gz" -C "$WORK/pw" --strip-components=1
printf '#define PACKAGE "pipewire"\n#define PACKAGE_VERSION "%s"\n' "$PW_VERSION" > "$WORK/pw/cfg/config.h"
src=(); for f in core clock format pool sink src stream; do src+=("$WORK/pw/src/gst/gstpipewire$f.c"); done
"$CC" -std=gnu11 -O2 -fPIC -shared -w -D_GNU_SOURCE \
  -DHAVE_GSTREAMER_DMA_DRM -DHAVE_GSTREAMER_SHM_ALLOCATOR \
  -I"$WORK/pw/cfg" -I"$WORK/pw/src" -I"$ENV/include/pipewire-0.3" -I"$ENV/include/spa-0.2" \
  -I"$ENV/include/gstreamer-1.0" -I"$ENV/include/glib-2.0" -I"$ENV/lib/glib-2.0/include" \
  "$WORK/pw/src/gst/gstpipewire.c" "${src[@]}" \
  -L"$ENV/lib" -Wl,-rpath-link,"$ENV/lib" -Wl,-rpath,'$ORIGIN/..' \
  -lpipewire-0.3 -lgstvideo-1.0 -lgstaudio-1.0 -lgstallocators-1.0 -lgstbase-1.0 \
  -lgstreamer-1.0 -lgobject-2.0 -lglib-2.0 -lm -o "$L/gstreamer-1.0/libgstpipewire.so"

cp -a "$STAGE/usr/lib/refract" "$L/"
find "$L/refract" -name __pycache__ -prune -exec rm -rf {} +
"$CC" -O2 -fPIC -shared -w -I"$ENV/include" -o "$L/refract/refract/core/librefract_blit.so" \
  csrc/refract_blit.c -L"$ENV/lib" -Wl,-rpath-link,"$ENV/lib" -lGL
cp "$HERE/sitecustomize.py" "$L/refract-boot/"

say "collecting what Refract uses"
"$ENV/bin/python3" "$HERE/collect.py" "$ENV" "$APP"
floor=$(find "$APP/usr" -type f \( -name '*.so*' -o -name python3 \) -exec objdump -T {} + 2>/dev/null \
  | grep -o 'GLIBC_[0-9.]*' | sort -uV | tail -1)
[ "$floor" = GLIBC_2.34 ] || die "needs $floor; expected GLIBC_2.34 (VITURE's library)"
mkdir -p "$WORK/dj"; tar -xjf "$CACHE/dejavu-2.37.tar.bz2" -C "$WORK/dj" --strip-components=1
cp "$WORK/dj/ttf/DejaVuSans-Bold.ttf" "$APP/usr/share/fonts/"

cp -a "$STAGE/usr/share/." "$APP/usr/share/"
mkdir -p "$L/udev/rules.d"; cp udev/70-refract.rules "$L/udev/rules.d/"
mkdir -p "$APP/usr/share/licenses/dejavu" "$APP/usr/share/licenses/pipewire"
cp "$WORK/dj/LICENSE" "$APP/usr/share/licenses/dejavu/"
cp "$WORK/pw/COPYING" "$APP/usr/share/licenses/pipewire/"
cp packaging/deb/refract.desktop "$APP/refract.desktop"
cp "$APP/usr/share/icons/hicolor/256x256/apps/refract.png" "$APP/refract.png"
ln -sf refract.png "$APP/.DirIcon"
install -m755 "$HERE/AppRun" "$APP/AppRun"

OUT=$REPO/dist/Refract-$VERSION-x86_64.AppImage
say "packing"
rm -f "$OUT"
(cd "$WORK" && ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$CACHE/appimagetool-1.9.1" --no-appstream \
  --runtime-file "$CACHE/appimage-runtime-20251108" AppDir "$OUT" >pack.log 2>&1) || { tail -20 "$WORK/pack.log"; die "packing"; }
[ -n "${KEEP_APPDIR:-}" ] && { rm -rf "$KEEP_APPDIR"; cp -a "$APP" "$KEEP_APPDIR"; }
say "built $OUT"
say "$(du -h "$OUT" | cut -f1), sha256 $(sha256sum "$OUT" | cut -d' ' -f1)"
