#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
set -euo pipefail
cd "$(dirname "$0")"
base="$PWD/.build"
mkdir -p "$base/tmp"
export TMPDIR="$base/tmp" PYINSTALLER_CONFIG_DIR="$base/cache" XDG_CACHE_HOME="$base/cache"
python="${PYTHON:-python3}"
app="$base/Hammer.AppDir"
"$python" -m PyInstaller --noconfirm --onedir --name hammer --log-level WARN \
    --workpath "$base/work" --specpath "$base" --distpath "$app/usr" \
    --paths src --add-data "$PWD/src/assets:assets" --hidden-import PySide6.QtSvg --exclude-module tkinter \
    --exclude-module PySide6.QtDBus --optimize 2 src/app.py
mkdir -p "$app/usr/bin" "$app/usr/share/licenses/hammer"
cp LICENSE "$app/usr/share/licenses/hammer/LICENSE"
ln -sfn ../hammer/hammer "$app/usr/bin/hammer"
cp src/assets/hammer.svg "$app/"
cat > "$app/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/hammer/hammer" "$@"
EOF
chmod +x "$app/AppRun"
ln -sfn hammer.svg "$app/.DirIcon"
cat > "$app/hammer.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Hammer
Comment=Manage Darktide mods and profiles
Exec=hammer %u
Icon=hammer
Terminal=false
Categories=Game;
MimeType=x-scheme-handler/nxm;
EOF
if [[ -n "${LICENSES:-}" ]]; then
 cp "$LICENSES"/{python.txt,*GPL*.txt} "$app/usr/share/licenses/hammer/"
fi
if [[ -f README.md ]]; then cp README.md "$app/usr/share/"; fi

# Browser sign-in uses Qt WebSockets and its TLS backend. Other requests use Python.
libs="$app/usr/hammer/_internal"
qt="$libs/PySide6/Qt"
plugins="$qt/plugins"
rm -rf "$qt/translations" "$plugins"/{egldeviceintegrations,generic,networkinformation} \
    "$plugins/wayland-graphics-integration-server"
rm -f "$plugins/platformthemes/libqgtk3.so" "$plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so" \
    "$plugins"/imageformats/libq{pdf,tiff,tga,wbmp,icns,ico}.so "$libs"/PySide6/QtDBus.abi3.so
test -f "$plugins/tls/libqopensslbackend.so"
for plugin in "$plugins"/platforms/*.so; do
    case "${plugin##*/}" in
        libqxcb.so|libqwayland-*.so|libqoffscreen.so) ;;
        *) rm -f "$plugin" ;;
    esac
done

# Libraries that every Linux desktop has, and that the PySide6 wheel expects there. Copies from the computer
# that builds would only run on a system at least as new.
desktop=" libGL.so.1 libEGL.so.1 libX11.so.6 libX11-xcb.so.1 libxcb.so.1 libstdc++.so.6 libgcc_s.so.1 \
libXau.so.6 libzstd.so.1 libglib-2.0.so.0 libgthread-2.0.so.0 libdbus-1.so.3 libfontconfig.so.1 libfreetype.so.6 libz.so.1 \
libxkbcommon.so.0 libxkbcommon-x11.so.0 libwayland-client.so.0 libwayland-cursor.so.0 libwayland-egl.so.1 "
# Only QtNetwork needs GSSAPI. Load the system's Kerberos stack with optional browser login.
desktop+="libgssapi_krb5.so.2 "
glibc=" libc.so.6 libm.so.6 libdl.so.2 libpthread.so.0 librt.so.1 libutil.so.1 libresolv.so.2 ld-linux-x86-64.so.2 "
for name in $desktop; do rm -f "$libs/$name" "$qt/lib/$name"; done
# Qt needs these on X11, and many systems lack some of them. Debian 11 builds run on old and new systems.
debian="$base/cache/debian"
mkdir -p "$debian" "$app/usr/share/licenses/hammer"
while read -r checksum path; do
    package="$debian/${path##*/}"
    if ! sha256sum --check --status <<< "$checksum  $package" 2>/dev/null; then
        curl -fsSL --retry 3 -o "$package" "https://snapshot.debian.org/archive/debian/20240101T000000Z/$path"
        sha256sum --check --quiet <<< "$checksum  $package"
    fi
    unpacked=$(mktemp -d)
    (cd "$unpacked" && ar x "$package" data.tar.xz && tar -xf data.tar.xz)
    for library in "$unpacked"/usr/lib/x86_64-linux-gnu/libxcb-*.so.?; do
        rm -f "$libs/${library##*/}"
        cp -L "$library" "$libs/"
    done
    cp "$unpacked"/usr/share/doc/*/copyright "$app/usr/share/licenses/hammer/$(basename "${path%%_*}").txt"
    rm -rf "$unpacked"
done < tools/xcb-packages.txt

# Then drop every library that nothing left here needs, until none is found.
needs() { LC_ALL=C readelf -d "$1" | awk -F'[][]' '/\(NEEDED\)/ {print $2}'; }
while :; do
    needed=" $(find "$app" -type f \( -name '*.so*' -o -name hammer \) | while IFS= read -r file; do needs "$file"; done | sort -u | tr '\n' ' ')"
    # The program loads libpython by itself, so no file names it.
    unused=$(find "$libs" -maxdepth 1 -name 'lib*.so*' ! -name 'libpython*'; find "$qt/lib" -name 'lib*.so*')
    removed=0
    while IFS= read -r library; do
        [[ "$needed" == *" ${library##*/} "* ]] || { rm -f "$library"; removed=1; }
    done <<< "$unused"
    ((removed)) || break
done

# Strip the staged ELF files, keeping dynamic exports. --strip-unneeded leaves
# libpython's static relocation tables and the symbols they reference.
find "$app" -type f -name '*.so*' -exec strip --strip-all -- {} +
"$python" tools/trim_icu.py "$qt"/lib/libicudata.so.*
while IFS= read -r library; do
    for name in $(needs "$library"); do
        if [[ "$desktop$glibc" != *" $name "* && ! -e "$libs/$name" && ! -e "$qt/lib/$name" ]] &&
            [[ -z $(find "$libs" -name "$name" -print -quit) ]]; then
            printf '%s needs %s, missing from the AppDir\n' "$library" "$name" >&2
            exit 1
        fi
    done
    # The PySide6 wheel runs from glibc 2.28 on. Nothing from this computer may raise that.
    newer=$(LC_ALL=C objdump -p "$library" | grep -oE 'GLIBC_(2\.[0-9]+|ABI_\w+)' | sort -uV | tail -1 || true)
    if [[ $(printf '%s\nGLIBC_2.28\n' "$newer" | sort -V | tail -1) != GLIBC_2.28 ]]; then
        printf '%s needs %s\n' "$library" "$newer" >&2
        exit 1
    fi
done < <(find "$app" -type f -name '*.so*')

export ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1
"${APPIMAGETOOL:-appimagetool}" --comp zstd --mksquashfs-opt -Xcompression-level --mksquashfs-opt 22 \
    --runtime-file "${RUNTIME:?Set RUNTIME to an AppImage type 2 runtime}" "$app" "$base/Hammer-x86_64.AppImage"
mkdir -p dist
mv -f "$base/Hammer-x86_64.AppImage" dist/Hammer-x86_64.AppImage
(cd dist && sha256sum Hammer-x86_64.AppImage > SHA256SUMS)
