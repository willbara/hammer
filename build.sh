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
    --paths src --add-data "$PWD/src/assets:assets" --hidden-import PySide6.QtSvg --exclude-module tkinter src/app.py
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

# Trim only PyInstaller's staged files. Hammer uses Fusion, Qt Widgets and the desktop portal.
libs="$app/usr/hammer/_internal"
qt="$libs/PySide6/Qt"
plugins="$qt/plugins"
# Remember what PyInstaller supplied. ldd alone can hide an accidental removal
# when the build host happens to provide the same SONAME.
declare -A staged=()
while IFS= read -r -d '' library; do
    staged["${library##*/}"]=1
done < <(find "$app" -name '*.so*' -print0)

rm -f "$plugins/platformthemes/libqgtk3.so" \
    "$plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so" \
    "$plugins/imageformats/libqpdf.so"
rm -rf "$qt/translations" "$plugins/egldeviceintegrations"
for plugin in "$plugins"/platforms/*.so; do
    case "${plugin##*/}" in
        libqxcb.so|libqwayland-*.so|libqoffscreen.so) ;;
        *) rm -f "$plugin" ;;
    esac
done
# Remove both the Qt libraries and PyInstaller's matching top-level symlinks.
for dir in "$qt/lib" "$libs"; do
    rm -f "$dir"/libQt6{Quick*,Qml*,VirtualKeyboard,Pdf,EglFS*,EglFs*}.so*
done
# GTK, PDF and their private dependencies. Keep libxml2 for Fontconfig.
rm -f "$libs"/lib{gtk-3,gdk-3,gdk_pixbuf-2.0,glycin-2,tinysparql-3.0,sqlite3}.so* \
    "$libs"/lib{cairo,cairo-gobject,pango-1.0,pangocairo-1.0,pangoft2-1.0,pixman-1}.so* \
    "$libs"/lib{atk-1.0,atk-bridge-2.0,atspi,epoxy,lcms2,cloudproviders,json-glib-1.0}.so* \
    "$libs"/lib{thai,datrie,fribidi,seccomp,atomic}.so* \
    "$libs"/libX{composite,cursor,damage,ext,fixes,i,inerama,randr,render}.so*

# Strip the staged ELF files, keeping dynamic exports. --strip-unneeded leaves
# libpython's static relocation tables and the symbols they reference.
find "$app" -type f -name '*.so*' -exec strip --strip-all -- {} +
declare -A bundled=()
while IFS= read -r -d '' library; do
    bundled["${library##*/}"]=1
done < <(find "$app" -name '*.so*' -print0)
while IFS= read -r -d '' library; do
    needed=$(LC_ALL=C readelf -d "$library" | awk -F'[][]' '/\(NEEDED\)/ {print $2}')
    while IFS= read -r name; do
        case "$name" in
            ""|libc.so.6|libm.so.6|libGL.so.1|libEGL.so.1|libX11.so.6|libxcb.so.1) continue ;;
        esac
        if [[ -z ${bundled[$name]:-} && ( -n ${staged[$name]:-} || ${library##*/} == libfontconfig.so.* ) ]]; then
            printf '%s needs %s, missing from the AppDir\n' "$library" "$name" >&2
            exit 1
        fi
    done <<< "$needed"
    if ! deps=$(LC_ALL=C LD_LIBRARY_PATH="$libs:$qt/lib" ldd "$library" 2>&1) ||
        [[ "$deps" == *"not found"* ]]; then
        printf 'Unresolved dependencies in %s\n%s\n' "$library" "$deps" >&2
        exit 1
    fi
done < <(find "$app" -name '*.so*' -print0)

export ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1
"${APPIMAGETOOL:-appimagetool}" --runtime-file "${RUNTIME:?Set RUNTIME to an AppImage type 2 runtime}" "$app" "$base/Hammer-x86_64.AppImage"
mkdir -p dist
mv -f "$base/Hammer-x86_64.AppImage" dist/Hammer-x86_64.AppImage
(cd dist && sha256sum Hammer-x86_64.AppImage > SHA256SUMS)
