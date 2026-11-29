#!/bin/sh
# Installs Aqua Preview on macOS or Linux for the current user. No sudo needed.
#   curl -fsSL https://github.com/saadvvsaadvv344-star/aqua-preview/releases/latest/download/install.sh | sh
# It downloads the package for your system from the latest release, checks it against SHA256SUMS.txt, and installs it:
#   macOS : ~/Applications/Aqua Preview.app
#   Linux : ~/.local/share/aqua-preview-app, an applications-menu entry and the command  aqua-preview
set -eu
REPO="saadvvsaadvv344-star/aqua-preview"
BASE="${AQP_BASE:-https://github.com/$REPO/releases/latest/download}"
OS="${AQP_OS:-$(uname -s)}"

case "$OS" in
  Darwin|mac|macos) FILE="AquaPreview-macos.zip"; KIND=mac ;;
  Linux|linux)      FILE="AquaPreview-linux.tar.gz"; KIND=linux ;;
  *) echo "This installer is for macOS and Linux. On Windows use the PowerShell command from the download page."; exit 1 ;;
esac

if ! command -v python3 >/dev/null 2>&1; then
  echo "Note: Python 3 was not found. Aqua Preview needs it."
  if [ "$KIND" = mac ]; then echo "  Install it with:  brew install python   (or from https://www.python.org/downloads/macos/)"
  else echo "  Install it with:  sudo apt install python3   (or your system's package manager)"; fi
fi

fetch() { if command -v curl >/dev/null 2>&1; then curl -fsSL "$1" -o "$2"; elif command -v wget >/dev/null 2>&1; then wget -q "$1" -O "$2"; else echo "Need curl or wget."; exit 1; fi; }
sha() { if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi; }

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "Downloading $FILE ..."
fetch "$BASE/$FILE" "$TMP/$FILE"
fetch "$BASE/SHA256SUMS.txt" "$TMP/SHA256SUMS.txt"
WANT="$(grep " $FILE\$" "$TMP/SHA256SUMS.txt" | head -n1 | cut -d' ' -f1)"
GOT="$(sha "$TMP/$FILE")"
if [ -z "$WANT" ] || [ "$WANT" != "$GOT" ]; then echo "The download does not match its published checksum, so it was not installed."; exit 1; fi
echo "Checksum OK."

if [ "$KIND" = mac ]; then
  DEST="${AQP_APPS:-$HOME/Applications}"
  mkdir -p "$DEST"
  rm -rf "$DEST/Aqua Preview.app"
  unzip -q "$TMP/$FILE" -d "$TMP/x"
  mv "$TMP/x/Aqua Preview.app" "$DEST/"
  chmod +x "$DEST/Aqua Preview.app/Contents/MacOS/AquaPreview"
  echo "Installed: $DEST/Aqua Preview.app"
  echo "Open it with:  open -a \"$DEST/Aqua Preview.app\"   (or find it in Launchpad / Finder)"
else
  DEST="${AQP_HOME:-$HOME/.local/share}/aqua-preview-app"
  rm -rf "$DEST"
  mkdir -p "$DEST"
  tar -xzf "$TMP/$FILE" -C "$TMP"
  cp -R "$TMP/AquaPreview/." "$DEST/"
  chmod +x "$DEST/aqua-preview.sh" "$DEST/install-shortcut.sh"
  "$DEST/install-shortcut.sh"
  echo "Installed in $DEST"
fi
echo "To remove it later, delete that app or folder (your projects are kept separately in the app's data folder)."
