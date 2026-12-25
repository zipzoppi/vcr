#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="1.0.0"
PKG_NAME="vcr"
STAGE="$ROOT_DIR/dist/${PKG_NAME}_${VERSION}_amd64"
OUT_DEB="$ROOT_DIR/dist/${PKG_NAME}_${VERSION}_amd64.deb"

rm -rf "$STAGE" "$OUT_DEB"
mkdir -p "$STAGE/DEBIAN"
mkdir -p "$STAGE/opt/vcr"
mkdir -p "$STAGE/usr/bin"
mkdir -p "$STAGE/usr/share/applications"
mkdir -p "$STAGE/usr/share/icons/hicolor/scalable/apps"

# Rebuild C engine cleanly
gcc -O3 -Wall -Wextra -shared -fPIC \
  "$ROOT_DIR/engine/audio_engine.c" \
  -o "$ROOT_DIR/engine/audio_engine.so" \
  -lm -lpthread -ldl

# Copy app payload (excluding __pycache__)
cp "$ROOT_DIR/main.py" "$ROOT_DIR/run.sh" "$STAGE/opt/vcr/"
cp -r "$ROOT_DIR/backend" "$ROOT_DIR/ui" "$ROOT_DIR/engine" "$ROOT_DIR/assets" "$STAGE/opt/vcr/"
find "$STAGE/opt/vcr" -name "__pycache__" -type d -exec rm -rf {} +
find "$STAGE/opt/vcr" -name "*.pyc" -delete
chmod +x "$STAGE/opt/vcr/main.py" "$STAGE/opt/vcr/run.sh"

# Launcher binary
cat > "$STAGE/usr/bin/vcr" <<'EOF'
#!/usr/bin/env bash
exec /opt/vcr/run.sh "$@"
EOF
chmod 755 "$STAGE/usr/bin/vcr"

# Icon & desktop entry
cp "$ROOT_DIR/assets/icon.svg" "$STAGE/usr/share/icons/hicolor/scalable/apps/vcr.svg"
cat > "$STAGE/usr/share/applications/vcr.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=VCR
Comment=Gerçek zamanlı ses değiştirici, ağır çekim, Peter Griffin ve MyInstants Soundboard
Exec=/usr/bin/vcr
Icon=vcr
Terminal=false
Categories=AudioVideo;Audio;
Keywords=vcr;voice;changer;soundboard;myinstants;discord;whatsapp;
EOF

# Debian control metadata
cat > "$STAGE/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: sound
Priority: optional
Architecture: amd64
Maintainer: VCR <local@vcr.app>
Depends: python3, python3-pyqt6, python3-numpy, python3-requests, python3-bs4, python3-xlib, ffmpeg, pulseaudio-utils
Description: VCR - Gercek zamanli ses degistirici ve MyInstants soundboard
 PipeWire/PulseAudio sanal mikrofon uzerinden WhatsApp Web, Discord, Zoom ve
 oyunlarda degismis ses (Pitch, Boğaz/Formant, Peter Griffin, Agir Cekim, Robot)
 ve MyInstants ses efektleri calmayi saglar.
EOF

dpkg-deb --build "$STAGE" "$OUT_DEB"
rm -rf "$STAGE"
echo "✅ DEB paketi hazır: $OUT_DEB"
