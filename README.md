# Aqua Preview

A small desktop app I made for looking at websites quickly. You drop a folder, an HTML file or a ZIP on it and the site opens on a local address, where you can change the screen size, read the console and fix things as you go. It's plain Python with no packages to install, and the interface is one HTML file.

## Download

Pick whichever is easiest. Everything needs Python 3 (and Edge or Chrome for the app-style window).

| System | Download | One command |
| --- | --- | --- |
| Windows | [AquaPreview-windows.zip](https://github.com/saadvvsaadvv344-star/aqua-preview/releases/latest/download/AquaPreview-windows.zip) | `irm https://github.com/saadvvsaadvv344-star/aqua-preview/releases/latest/download/install.ps1 \| iex` |
| macOS | [AquaPreview-macos.zip](https://github.com/saadvvsaadvv344-star/aqua-preview/releases/latest/download/AquaPreview-macos.zip) | `curl -fsSL https://github.com/saadvvsaadvv344-star/aqua-preview/releases/latest/download/install.sh \| sh` |
| Linux | [AquaPreview-linux.tar.gz](https://github.com/saadvvsaadvv344-star/aqua-preview/releases/latest/download/AquaPreview-linux.tar.gz) | `curl -fsSL https://github.com/saadvvsaadvv344-star/aqua-preview/releases/latest/download/install.sh \| sh` |
| Anything else | [AquaPreview-source.zip](https://github.com/saadvvsaadvv344-star/aqua-preview/releases/latest/download/AquaPreview-source.zip) | `git clone https://github.com/saadvvsaadvv344-star/aqua-preview.git` then `python3 preview_app.py` |

There's also a download page with a button for your system: https://saadvvsaadvv344-star.github.io/aqua-preview/

The installers check each download against `SHA256SUMS.txt` before installing, and nothing needs admin rights. On a Mac the app isn't signed by Apple, so the first time right-click it and choose Open. It can't run on iPhone, iPad or Android, because it needs to run a small local program, which those systems don't allow.

To build the packages yourself: `python tools/make_release.py`.
## Starting it

Double-click `Aqua Preview.pyw`. You can also run `python preview_app.py` from a terminal, with a folder or HTML file after it if you want to open something straight away. It needs Python 3 and Edge or Chrome. It runs on Windows, and the code should work on Mac and Linux too, but I've only tried Windows.

## What it does

- Takes a folder, a single file or a ZIP. Drag it in, or press `O` to pick one, or paste a folder path.
- Serves the site at `http://127.0.0.1:8871/p/<id>/`. That's on a different port from the app itself, so the page you're previewing can't reach the app.
- Reloads when files change. A folder you open from a path is read straight from disk and never modified.
- Resizes the preview: phone, tablet, laptop, desktop or fluid, plus a few more presets. You can rotate it, type an exact size or drag the edges. Dragging snaps to common breakpoints, and holding Shift turns that off.
- Shows a phone, a tablet and a laptop side by side in compare mode, with the scrolling synced between them.
- Has a console that shows your page's logs and errors, and lets you run a line of JavaScript in the page. The Problems tab lists missing files and script errors, and Info shows load time and request counts.
- Has an element inspector. Click something in the page and it tells you the size, font, colours, margin and padding.
- Opens the page in its own window at the device size, opens it in Chrome or Edge, or saves a screenshot to `Pictures\Aqua Preview`.
- Handles odd files too. Images, PDFs, text, Markdown and JSON open directly. Anything the browser can't show gets a small card with a download button.
- Projects built with Vite or React that already have a `dist` folder show the built site, because a browser can't run the source.

`Ctrl+K` opens a command palette with everything in it.

## Running code

If you drop a script or a project and press **Run** (`X`), Aqua Preview works out a command for it and shows it to you first, so you can change it. It covers Python, Node.js, PHP, Ruby, Go, Rust, Java, PowerShell, batch files, Lua, Perl, Julia, R, Dart, Swift, TypeScript and a few others. For anything else you can type your own command, and write `{port}` where a port number should go.

Output shows up in a terminal view, with errors in red, and you can type lines for the program to read. If the program starts a web server, its page opens in the preview. Nothing runs until you press Run, and it runs with your normal permissions, so only run code you trust.

The program has to be installed on your computer already. The one exception is Node.js: if it's missing, the Run box has a "Get Node.js here" button. It downloads the official portable build from nodejs.org (about 30 MB), checks it against nodejs.org's published SHA-256 checksum and unpacks it into `data\runtimes\node`. There's no installer and no admin rights, and nothing outside that folder changes. If Node.js is already installed, that copy is used. Delete the folder to remove it.

## Shortcuts

`R` reload, `T` rotate, `C` compare, `G` change the background, `L` console, `B` files panel, `I` inspect, `X` run, `2` to `6` pick a device, `0` fit to window, `1` actual size, `Ctrl` + mouse wheel to zoom.

## Safety

Both servers only listen on 127.0.0.1. The app's API needs a token that's made fresh each time it starts, and it also checks the Host header. Uploaded paths are checked, so `..` and ZIP slip tricks don't work. When you close the window the app shuts itself down and stops anything it was running.

## The intro

When the app opens it plays a ten second intro. The text "saadvv" appears, "saad" fades away, the two V's turn into a lozenge, the camera zooms in and then back out onto the logo and name. The sound is made live with the Web Audio API, so there are no audio files in the project. Click or press any key to skip it. The Sound button in the corner, or `Ctrl+K`, turns the sound or the whole intro off.

