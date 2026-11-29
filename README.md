# Aqua Preview

Drop a website, see it. Flat, fast, no frameworks, only Python's standard library.

**Open it:** double-click `Aqua Preview.pyw` (or `python preview_app.py [folder-or-file]`).
You can also drop a folder or an HTML file onto `Aqua Preview.pyw`.

## What you can do
- Drop a **folder, an HTML file or a ZIP** anywhere in the window (or press `O`, or paste a folder path).
- It opens on a real address, `http://127.0.0.1:8871/p/<id>/`, in its own port so the page can never touch the app.
- **Live reload**: "Choose a folder" keeps watching it; "Open from a path" reads the folder straight from disk and never changes it.
- Any size: Phone / Tablet / Laptop / Desktop / Fluid, more presets, rotate, type a size, or **drag the edges** (snaps to common breakpoints, hold Shift to not snap).
- **Compare** phone, tablet and laptop side by side (`C`).
- **Console** (logs, warnings, errors with stack), **Problems** (missing files, script errors), **Info** (load time, requests).
- Pop out into its own window at the device size (`P`), open in Chrome / Edge (`E`), screenshot to `Pictures\Aqua Preview` (`S`).
- `Ctrl+K` opens the command palette for everything.

## Any language
Drop a script or a project in any language and press **Run** (`X`). Aqua Preview picks a command (Python, Node.js, PHP, Ruby, Go, Rust, Java, PowerShell, batch, Lua, Perl, Julia, R, Dart, Swift, TypeScript and more), shows it so you can edit it, then runs it inside the project folder.
- What the program prints shows live in a terminal view (red for errors), and you can type lines for its input.
- If it starts a web server (it gets a free port in `PORT` and `{port}`), the page opens in the preview automatically.
- The interpreter must be installed (Aqua Preview tells you which one is missing). Nothing runs until you press Run.
- **No Node.js? No problem.** In the Run box press "Get Node.js here". Aqua Preview downloads the official portable Node.js from nodejs.org (about 30 MB), checks its SHA-256 against nodejs.org's list, and unpacks it into `data\runtimes\node`. No installer, no admin rights, nothing changed on Windows. If Node.js is already installed it is used instead. Delete that folder to remove it.

## Keys
`R` reload, `T` rotate, `C` compare, `G` background, `L` console, `B` files panel, `2`-`6` devices, `0` fit, `1` 100%, `Ctrl+wheel` zoom.

## Safety
Both servers listen on 127.0.0.1 only. The app API needs a per-run token and a localhost Host header, uploads are path-checked (no `..`, no ZIP slip), and the app closes itself when its window is closed.

## Intro
Every time the app opens it plays a 10 second intro (saadvv, saad dissolves, vv becomes the lozenge, zoom in, zoom out onto the logo and name). Click or press any key to skip it. Ctrl+K has Play the intro animation and Turn the intro animation off.

The intro has a deep-space score made live with the Web Audio API (no sound files): a slow drone, glass bell notes for each letter, a veil for the dissolve, a riser and sparkles for the morph, a sub boom when the lozenge forms, a whoosh and impact for the zoom, and a warm pad for the logo. The Sound button (bottom left of the intro) or Ctrl+K turns it off.
