"""Builds the download packages in dist/ from what is committed in git (plus the icons on disk):

    AquaPreview-windows.zip   folder with launchers (double-click "Aqua Preview.pyw" or the .bat)
    AquaPreview-macos.zip     "Aqua Preview.app" (needs Python 3 on the Mac)
    AquaPreview-linux.tar.gz  folder with aqua-preview.sh and a shortcut installer
    AquaPreview-source.zip    just the source, for any other system
    SHA256SUMS.txt            checksums of all of the above

Run:  python tools/make_release.py
"""
import hashlib
import io
import os
import subprocess
import tarfile
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIST = os.path.join(ROOT, "dist")
VERSION = open(os.path.join(ROOT, "VERSION"), encoding="utf-8").read().strip()
CODE = ["preview_app.py", "ui.html", "README.md"]                    # taken from the last commit
ICONS = ["aqua_preview_256.png", "aqua_preview.ico", "aqua_preview.icns"]   # taken from disk


def git_file(name):
    return subprocess.run(["git", "show", "HEAD:" + name], cwd=ROOT, capture_output=True, check=True).stdout


def disk_file(name):
    with open(os.path.join(ROOT, name), "rb") as f:
        return f.read()


def base_files():
    out = {n: git_file(n) for n in CODE}
    out.update({n: disk_file(n) for n in ICONS})
    return out


WIN_BAT = b"""@echo off
rem Starts Aqua Preview with no console window. Needs Python 3 (python.org, or: winget install Python.Python.3.12)
cd /d "%~dp0"
where pythonw >nul 2>nul && (start "" pythonw "Aqua Preview.pyw" & exit /b)
where pyw >nul 2>nul && (start "" pyw -3 "Aqua Preview.pyw" & exit /b)
echo Python 3 was not found. Install it from https://www.python.org/downloads/ (tick "Add python.exe to PATH"), then run this again.
pause
"""
WIN_PYW = b'''"""Double-click to open Aqua Preview (no console window)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import preview_app

if __name__ == "__main__":
    sys.exit(preview_app.main(sys.argv[1:]))
'''
WIN_SHORTCUT = b"""@echo off
rem Puts an "Aqua Preview" shortcut on your Desktop.
powershell -NoProfile -Command "$d='%~dp0'; $w=New-Object -ComObject WScript.Shell; $p=(Get-Command pythonw -ErrorAction SilentlyContinue).Source; if(-not $p){Write-Host 'Python 3 was not found.'; exit 1}; $l=$w.CreateShortcut([Environment]::GetFolderPath('Desktop')+'\\Aqua Preview.lnk'); $l.TargetPath=$p; $l.Arguments='\\\"'+$d+'Aqua Preview.pyw\\\"'; $l.WorkingDirectory=$d; $l.IconLocation=$d+'aqua_preview.ico'; $l.Save(); Write-Host 'Shortcut created on your Desktop.'"
pause
"""

MAC_RUN = b"""#!/bin/bash
# Starts Aqua Preview. It needs Python 3 (python.org, or: brew install python).
RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
export AQUA_PREVIEW_DATA="$HOME/Library/Application Support/Aqua Preview"
PY=""
for c in /opt/homebrew/bin/python3 /usr/local/bin/python3 /Library/Frameworks/Python.framework/Versions/Current/bin/python3 "$(command -v python3)" /usr/bin/python3; do
  if [ -n "$c" ] && [ -x "$c" ]; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then
  osascript -e 'display dialog "Aqua Preview needs Python 3. Install it from python.org (or run: brew install python), then open Aqua Preview again." buttons {"OK"} with icon caution'
  open "https://www.python.org/downloads/macos/"
  exit 1
fi
exec "$PY" "$RES/preview_app.py" "$@"
"""
MAC_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Aqua Preview</string>
<key>CFBundleDisplayName</key><string>Aqua Preview</string>
<key>CFBundleIdentifier</key><string>app.aquapreview.desktop</string>
<key>CFBundleVersion</key><string>%(v)s</string>
<key>CFBundleShortVersionString</key><string>%(v)s</string>
<key>CFBundleExecutable</key><string>AquaPreview</string>
<key>CFBundleIconFile</key><string>AquaPreview</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>LSMinimumSystemVersion</key><string>10.13</string>
<key>NSHighResolutionCapable</key><true/>
</dict></plist>
"""
MAC_README = """Aqua Preview for macOS

1. Drag "Aqua Preview.app" into Applications.
2. The first time, macOS may say it can't verify the app (it is not signed by Apple).
   Right-click the app, choose Open, then Open again. Or run this once in Terminal:
       xattr -dr com.apple.quarantine "/Applications/Aqua Preview.app"
3. It needs Python 3. If you don't have it:  brew install python   (or download from python.org)
4. Chrome or Edge gives the nicest app-style window. Without them it opens in your default browser.

Your projects are kept in ~/Library/Application Support/Aqua Preview. Delete that folder and the app to remove everything.
"""

LIN_RUN = b"""#!/bin/sh
# Starts Aqua Preview. It needs Python 3 (sudo apt install python3 / dnf install python3).
HERE="$(cd "$(dirname "$0")" && pwd)"
export AQUA_PREVIEW_DATA="${XDG_DATA_HOME:-$HOME/.local/share}/aqua-preview"
if ! command -v python3 >/dev/null 2>&1; then echo "Python 3 was not found. Install it first (for example: sudo apt install python3)."; exit 1; fi
exec python3 "$HERE/preview_app.py" "$@"
"""
LIN_SHORTCUT = b"""#!/bin/sh
# Adds Aqua Preview to your applications menu and puts an "aqua-preview" command in ~/.local/bin
HERE="$(cd "$(dirname "$0")" && pwd)"
mkdir -p "$HOME/.local/share/applications" "$HOME/.local/bin"
cat > "$HOME/.local/share/applications/aqua-preview.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Aqua Preview
Comment=Drop a website, folder or ZIP and preview it
Exec="$HERE/aqua-preview.sh"
Icon=$HERE/aqua_preview_256.png
Terminal=false
Categories=Development;WebDevelopment;
EOF
ln -sf "$HERE/aqua-preview.sh" "$HOME/.local/bin/aqua-preview"
echo "Done. Find Aqua Preview in your applications menu, or run: aqua-preview"
"""


def zip_add(z, name, data, exe=False):
    zi = zipfile.ZipInfo(name, date_time=time.localtime()[:6])
    zi.compress_type = zipfile.ZIP_DEFLATED
    zi.external_attr = ((0o755 if exe else 0o644) << 16)
    z.writestr(zi, data if isinstance(data, bytes) else data.encode("utf-8"))


def tar_add(t, name, data, exe=False):
    ti = tarfile.TarInfo(name)
    ti.size = len(data)
    ti.mode = 0o755 if exe else 0o644
    ti.mtime = int(time.time())
    t.addfile(ti, io.BytesIO(data))


def main():
    os.makedirs(DIST, exist_ok=True)
    b = base_files()
    out = {}
    # Windows
    p = os.path.join(DIST, "AquaPreview-windows.zip")
    with zipfile.ZipFile(p, "w") as z:
        for n in ("preview_app.py", "ui.html", "README.md", "aqua_preview_256.png", "aqua_preview.ico"):
            zip_add(z, "AquaPreview/" + n, b[n])
        zip_add(z, "AquaPreview/Aqua Preview.pyw", WIN_PYW)
        zip_add(z, "AquaPreview/Start Aqua Preview.bat", WIN_BAT)
        zip_add(z, "AquaPreview/Add Desktop Shortcut.bat", WIN_SHORTCUT)
    out[p] = 1
    # macOS
    p = os.path.join(DIST, "AquaPreview-macos.zip")
    app = "Aqua Preview.app/Contents/"
    with zipfile.ZipFile(p, "w") as z:
        zip_add(z, app + "Info.plist", MAC_PLIST % {"v": VERSION})
        zip_add(z, app + "MacOS/AquaPreview", MAC_RUN, exe=True)
        zip_add(z, app + "Resources/preview_app.py", b["preview_app.py"])
        zip_add(z, app + "Resources/ui.html", b["ui.html"])
        zip_add(z, app + "Resources/aqua_preview_256.png", b["aqua_preview_256.png"])
        zip_add(z, app + "Resources/AquaPreview.icns", b["aqua_preview.icns"])
        zip_add(z, "READ ME FIRST.txt", MAC_README)
    out[p] = 1
    # Linux
    p = os.path.join(DIST, "AquaPreview-linux.tar.gz")
    with tarfile.open(p, "w:gz") as t:
        for n in ("preview_app.py", "ui.html", "README.md", "aqua_preview_256.png"):
            tar_add(t, "AquaPreview/" + n, b[n])
        tar_add(t, "AquaPreview/aqua-preview.sh", LIN_RUN, exe=True)
        tar_add(t, "AquaPreview/install-shortcut.sh", LIN_SHORTCUT, exe=True)
    out[p] = 1
    # source only
    p = os.path.join(DIST, "AquaPreview-source.zip")
    with zipfile.ZipFile(p, "w") as z:
        for n in ("preview_app.py", "ui.html", "README.md", "aqua_preview_256.png", "aqua_preview.ico"):
            zip_add(z, "AquaPreview/" + n, b[n])
    out[p] = 1
    for n in ("install.ps1", "install.sh"):          # the one-line installers are release files too
        p = os.path.join(DIST, n)
        with open(p, "wb") as f:
            f.write(git_file("install/" + n).replace(b"\r\n", b"\n") if n.endswith(".sh") else git_file("install/" + n))
        out[p] = 1
    with open(os.path.join(DIST, "SHA256SUMS.txt"), "w", newline="\n") as f:
        for p in sorted(out):
            with open(p, "rb") as fh:
                f.write("%s  %s\n" % (hashlib.sha256(fh.read()).hexdigest(), os.path.basename(p)))
    for p in sorted(out):
        print("%-28s %6.1f KB" % (os.path.basename(p), os.path.getsize(p) / 1024))
    print("version", VERSION)


if __name__ == "__main__":
    main()
