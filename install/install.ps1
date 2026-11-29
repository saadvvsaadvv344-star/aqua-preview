# Installs Aqua Preview for the current Windows user. No admin rights needed.
#   irm https://github.com/saadvvsaadvv344-star/aqua-preview/releases/latest/download/install.ps1 | iex
# It downloads AquaPreview-windows.zip from the latest release, checks it against SHA256SUMS.txt,
# unpacks it to %LOCALAPPDATA%\AquaPreview and adds Desktop and Start Menu shortcuts.
param(
    [string]$Dir = (Join-Path $env:LOCALAPPDATA "AquaPreview"),
    [string]$Source = "",          # a local zip to install instead of downloading (for testing)
    [switch]$NoShortcut
)
$ErrorActionPreference = "Stop"
$base = "https://github.com/saadvvsaadvv344-star/aqua-preview/releases/latest/download"
$tmp = Join-Path ([IO.Path]::GetTempPath()) ("aqp_install_" + [guid]::NewGuid().ToString("N").Substring(0, 8))
New-Item -ItemType Directory -Force $tmp | Out-Null

$py = Get-Command pythonw -ErrorAction SilentlyContinue
if (-not $py) {
    Write-Host "Aqua Preview needs Python 3, and it was not found." -ForegroundColor Yellow
    Write-Host "Install it with:  winget install Python.Python.3.12   (or from https://www.python.org/downloads/)"
    Write-Host "Then run this installer again."
    exit 1
}

$zip = Join-Path $tmp "AquaPreview-windows.zip"
if ($Source) {
    Copy-Item $Source $zip
    Write-Host "Using the local file $Source (checksum not checked)."
} else {
    Write-Host "Downloading Aqua Preview..."
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Invoke-WebRequest "$base/AquaPreview-windows.zip" -OutFile $zip -UseBasicParsing
    Invoke-WebRequest "$base/SHA256SUMS.txt" -OutFile (Join-Path $tmp "SHA256SUMS.txt") -UseBasicParsing
    $want = ((Get-Content (Join-Path $tmp "SHA256SUMS.txt")) | Where-Object { $_ -match "AquaPreview-windows.zip" } | Select-Object -First 1) -split "\s+" | Select-Object -First 1
    $got = (Get-FileHash $zip -Algorithm SHA256).Hash.ToLower()
    if (-not $want -or $got -ne $want.ToLower()) { throw "The download does not match its published checksum, so it was not installed." }
    Write-Host "Checksum OK."
}

$x = Join-Path $tmp "x"
Expand-Archive $zip -DestinationPath $x -Force
$src = Join-Path $x "AquaPreview"
New-Item -ItemType Directory -Force $Dir | Out-Null
Get-ChildItem $src -Force | ForEach-Object { Copy-Item $_.FullName -Destination $Dir -Recurse -Force }   # your data\ folder (if any) is left alone
Remove-Item $tmp -Recurse -Force -ErrorAction SilentlyContinue

if (-not $NoShortcut) {
    $ws = New-Object -ComObject WScript.Shell
    foreach ($where in @([Environment]::GetFolderPath("Desktop"), (Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"))) {
        $l = $ws.CreateShortcut((Join-Path $where "Aqua Preview.lnk"))
        $l.TargetPath = $py.Source
        $l.Arguments = '"' + (Join-Path $Dir "Aqua Preview.pyw") + '"'
        $l.WorkingDirectory = $Dir
        $l.IconLocation = (Join-Path $Dir "aqua_preview.ico")
        $l.Save()
    }
    Write-Host "Shortcuts added to your Desktop and Start Menu."
}
Write-Host "Aqua Preview is installed in $Dir" -ForegroundColor Green
Write-Host "To remove it later: delete that folder and the two shortcuts."
