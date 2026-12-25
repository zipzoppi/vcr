#!/usr/bin/env bash
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$HOME/.local/share/vcr-app"
BIN_PATH="$HOME/.local/bin/vcr"
DESKTOP_PATH="$HOME/.local/share/applications/vcr.desktop"
OLD_DESKTOP="$HOME/.local/share/applications/ses-degistirici.desktop"
ICON_PATH="$HOME/.local/share/icons/hicolor/512x512/apps/vcr.png"

mkdir -p "$APP_DIR" "$HOME/.local/bin" "$HOME/.local/share/applications" "$(dirname "$ICON_PATH")"
rm -f "$OLD_DESKTOP" "$HOME/.local/share/icons/hicolor/scalable/apps/vcr.svg"

cp -r "$SRC_DIR/main.py" "$SRC_DIR/run.sh" "$SRC_DIR/backend" "$SRC_DIR/ui" "$SRC_DIR/engine" "$SRC_DIR/assets" "$APP_DIR/"
chmod +x "$APP_DIR/main.py" "$APP_DIR/run.sh"
cp "$SRC_DIR/assets/icon.png" "$ICON_PATH"

cat > "$BIN_PATH" <<EOF
#!/usr/bin/env bash
exec "$APP_DIR/run.sh" "\$@"
EOF
chmod +x "$BIN_PATH"

cat > "$DESKTOP_PATH" <<EOF
[Desktop Entry]
Type=Application
Name=VCR
Comment=Gerçek zamanlı ses değiştirici, ağır çekim, Peter Griffin ve MyInstants Soundboard
Exec=$BIN_PATH
Icon=vcr
Terminal=false
Categories=AudioVideo;Audio;
Keywords=vcr;voice;changer;soundboard;myinstants;discord;whatsapp;
EOF

update-desktop-database "$HOME/.local/share/applications" >/dev/null 2>&1 || true
echo "✅ VCR kuruldu! Uygulama menüsünden 'VCR' yazarak açabilirsin."
