#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
base="$PWD/.build"
mkdir -p "$base/tmp"
export TMPDIR="$base/tmp" PYINSTALLER_CONFIG_DIR="$base/cache" XDG_CACHE_HOME="$base/cache"
python="${PYTHON:-python3}"
app="$base/Hammer.AppDir"
"$python" -m PyInstaller --noconfirm --onedir --name hammer --log-level WARN \
    --workpath "$base/work" --specpath "$base" --distpath "$app/usr" \
    --add-data "$PWD/assets:assets" --hidden-import PySide6.QtSvg --exclude-module tkinter app.py
mkdir -p "$app/usr/bin" "$app/usr/share/licenses/hammer"
ln -sfn ../hammer/hammer "$app/usr/bin/hammer"
cp assets/hammer.svg "$app/"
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
export ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1
"${APPIMAGETOOL:-appimagetool}" --runtime-file "${RUNTIME:?Set RUNTIME to an AppImage type 2 runtime}" "$app" "$base/Hammer-x86_64.AppImage"
mv -f "$base/Hammer-x86_64.AppImage" "$PWD/Hammer-x86_64.AppImage"
