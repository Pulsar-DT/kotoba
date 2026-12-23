#!/usr/bin/env bash
# Install Kotoba on a Denial phone reached over SSH.
# Usage: scripts/install_phone.sh /path/to/kotoba-gpui-aarch64 [root@phone]
set -euo pipefail
PHONE="${2:-${PHONE_HOST:-root@192.168.5.180}}"
BIN="${1:?path to aarch64 kotoba-gpui binary}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
DESKTOP="$ROOT/app/packaging/io.github.coffeecode3d.Kotoba.desktop"
ICON="$ROOT/app/packaging/io.github.coffeecode3d.Kotoba.png"
SETTINGS="$ROOT/packaging/kotoba-phone-settings.json"

scp -q "$BIN" "$PHONE:/tmp/kotoba-gpui"
scp -q "$DESKTOP" "$PHONE:/tmp/io.github.coffeecode3d.Kotoba.desktop"
scp -q "$ICON" "$PHONE:/tmp/io.github.coffeecode3d.Kotoba.png"
scp -q "$SETTINGS" "$PHONE:/tmp/kotoba-phone-settings.json"

ssh "$PHONE" 'set -e
install -Dm755 /tmp/kotoba-gpui /usr/lib/kotoba-gpui/kotoba-gpui
install -Dm644 /tmp/io.github.coffeecode3d.Kotoba.desktop /usr/share/applications/io.github.coffeecode3d.Kotoba.desktop
install -Dm644 /tmp/io.github.coffeecode3d.Kotoba.png /usr/share/icons/hicolor/512x512/apps/io.github.coffeecode3d.Kotoba.png
if [ ! -f /home/coffee/.config/kotoba/settings.json ]; then
  install -Dm644 -o coffee -g coffee /tmp/kotoba-phone-settings.json /home/coffee/.config/kotoba/settings.json
fi
gtk-update-icon-cache -f /usr/share/icons/hicolor >/dev/null 2>&1 || true
update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
rm -f /tmp/kotoba-gpui /tmp/io.github.coffeecode3d.Kotoba.desktop /tmp/io.github.coffeecode3d.Kotoba.png /tmp/kotoba-phone-settings.json
echo installed-kotoba'
