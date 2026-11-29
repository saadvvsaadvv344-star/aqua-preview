"""Aqua Preview: drop a website (an HTML file, a folder, a ZIP) and see it at once, on a real localhost address, in any device size.

    pythonw preview_app.py            opens the app in its own window (no console)
    python  preview_app.py [folder-or-file] [--port 8870] [--no-window]

Only Python's standard library. Two local servers, both on 127.0.0.1 only:
  * the app (the interface, the API)            http://127.0.0.1:8870
  * the previewed site, on ANOTHER port, so a page you preview can never reach the app    http://127.0.0.1:8871/p/<id>/
Every page you preview gets a tiny script that reports its console and errors back and reloads it when files change.
"""
import argparse
import collections
import hashlib
import hmac
import http.server
import io
import json
import mimetypes
import os
import platform
import queue
import re
import secrets
import shutil
import socket
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("AQUA_PREVIEW_DATA") or os.path.join(HERE, "data")
PROJ_DIR = os.path.join(DATA, "projects")
META = os.path.join(DATA, "projects.json")
TOKEN = secrets.token_urlsafe(18)                       # the interface carries it; a previewed page cannot read it
MAX_FILE = 60 * 1024 * 1024
MAX_PROJECT = 500 * 1024 * 1024
MAX_FILES = 8000
KEEP_UPLOADS = 14
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".DS_Store"}
for ext, mt in ((".wasm", "application/wasm"), (".glb", "model/gltf-binary"), (".gltf", "model/gltf+json"), (".mjs", "text/javascript"), (".js", "text/javascript"),
                (".webmanifest", "application/manifest+json"), (".woff2", "font/woff2"), (".woff", "font/woff"), (".svg", "image/svg+xml"), (".mp4", "video/mp4"),
                (".webm", "video/webm"), (".ico", "image/x-icon"), (".avif", "image/avif"), (".json", "application/json"), (".css", "text/css"), (".map", "application/json")):
    mimetypes.add_type(mt, ext)

lock = threading.RLock()
PORTS = {"ui": 8870, "pv": 8871}
PROJECTS = {}                                           # id -> project dict
LAST_PING = [0.0, 0.0]                                  # [last ping, first ping]


# ----------------------------------------------------------------------------- small helpers
def now_ms():
    return int(time.time() * 1000)


def read_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def safe_join(root, rel):
    """A path that came from outside can never leave the project folder."""
    rel = str(rel or "").replace("\\", "/").lstrip("/")
    if not rel or re.match(r"^[A-Za-z]:", rel) or any(p in ("..", "") for p in rel.split("/")):
        raise ValueError("unsafe path: %r" % rel)
    full = os.path.normpath(os.path.join(root, *rel.split("/")))
    rr = os.path.normcase(os.path.realpath(root))
    if not os.path.normcase(os.path.realpath(full)).startswith(rr + os.sep):
        raise ValueError("unsafe path: %r" % rel)
    return full


def clean_name(s, default="Site"):
    s = re.sub(r"[\x00-\x1f<>:\"/\\|?*]+", " ", str(s or "")).strip()
    return s[:60] or default


def free_port(start):
    for p in range(start, start + 40):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise SystemExit("No free port near %d" % start)


class Bus:
    """Pushes events to every open interface (Server-Sent Events)."""

    def __init__(self):
        self.subs = []

    def sub(self):
        q = queue.Queue(maxsize=2000)
        with lock:
            self.subs.append(q)
        return q

    def unsub(self, q):
        with lock:
            if q in self.subs:
                self.subs.remove(q)

    def pub(self, type_, **kw):
        msg = dict(kw, type=type_)
        with lock:
            subs = list(self.subs)
        for q in subs:
            try:
                q.put_nowait(msg)
            except queue.Full:
                pass


BUS = Bus()
LIVE = {}                                               # project id -> list of queues of previewed pages waiting for "reload"


# ----------------------------------------------------------------------------- projects
def pictures_dir():
    d = os.path.join(os.path.expanduser("~"), "Pictures", "Aqua Preview")
    os.makedirs(d, exist_ok=True)
    return d


def root_of(p):
    return p["root"]


def list_tree(p):
    out, n = [], 0
    root = root_of(p)
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS)
        for fn in sorted(fns):
            if fn in SKIP_DIRS:
                continue
            ap = os.path.join(dp, fn)
            try:
                size = os.path.getsize(ap)
            except OSError:
                continue
            out.append({"p": os.path.relpath(ap, root).replace(os.sep, "/"), "s": size})
            n += 1
            if n >= MAX_FILES:
                return out
    return out


VIEWABLE = (".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".avif", ".svg", ".ico", ".bmp", ".mp4", ".webm", ".mp3", ".wav", ".ogg", ".txt", ".md", ".markdown",
            ".json", ".csv", ".log", ".xml", ".css", ".js", ".mjs", ".ts", ".py", ".yml", ".yaml", ".glb")
for _e in (".md", ".markdown", ".log", ".csv", ".ts", ".tsx", ".jsx", ".py", ".yml", ".yaml", ".toml", ".ini", ".txt"):
    mimetypes.add_type("text/plain", _e)


def guess_entry(tree, prefer=None):
    paths = [t["p"] for t in tree]
    if prefer and prefer in paths:
        return prefer
    if not any(x.lower().endswith((".html", ".htm")) for x in paths):
        view = [x for x in paths if x.lower().endswith(VIEWABLE)]
        if not view and paths:
            return sorted(paths, key=lambda x: (x.count("/"), x))[0]          # anything else: shown as a file card
        if view:
            return sorted(view, key=lambda x: (x.count("/"), VIEWABLE.index(os.path.splitext(x.lower())[1]) if os.path.splitext(x.lower())[1] in VIEWABLE else 99, x))[0]
    htmls = [x for x in paths if x.lower().endswith((".html", ".htm"))]
    for name in ("index.html", "index.htm"):
        if name in paths:
            return name
    root_html = [x for x in htmls if "/" not in x]
    if len(root_html) == 1:
        return root_html[0]
    if root_html:
        return sorted(root_html)[0]
    if htmls:
        return sorted(htmls, key=lambda x: (x.count("/"), x))[0]
    return ""


def web_base(p):
    """A source project (Vite, React...) next to its built folder: show the built site, because a browser cannot run the source."""
    root = root_of(p)
    try:
        if not os.path.isfile(os.path.join(root, "package.json")):
            return ""
        idx = os.path.join(root, "index.html")
        src_like = True
        if os.path.isfile(idx):
            with open(idx, encoding="utf-8", errors="replace") as f:
                head = f.read(20000)
            src_like = bool(re.search(r'<script[^>]+src=["\']/?src/[^"\']+\.(jsx|tsx|ts|vue|svelte)', head, re.I))
        if not src_like:
            return ""
        for b in ("dist", "build", "out", "public_html"):
            bi = os.path.join(root, b, "index.html")
            if os.path.isfile(bi) and os.path.getsize(bi) > 50:
                return b
    except OSError:
        pass
    return ""


def is_source(p):
    """True for a project whose start page needs a build step (Vite, React, Vue...) and has no built folder."""
    root = root_of(p)
    try:
        if web_base(p) or not os.path.isfile(os.path.join(root, "package.json")):
            return False
        with open(os.path.join(root, "index.html"), encoding="utf-8", errors="replace") as f:
            return bool(re.search(r'<script[^>]+src=["\']/?src/[^"\']+\.(jsx|tsx|ts|vue|svelte)', f.read(20000), re.I))
    except OSError:
        return False


def pick_root(p, rel):
    root = root_of(p)
    base = web_base(p)
    if not base:
        return root
    b = os.path.join(root, base)
    if not rel:
        return b
    try:
        if os.path.exists(safe_join(b, rel)):
            return b
    except ValueError:
        return root
    return b if "." not in os.path.basename(rel) else root


def public(p):
    tree = list_tree(p)
    return {"id": p["id"], "name": p["name"], "source": p["source"], "path": p.get("path", ""), "entry": p.get("entry", ""), "version": p["version"],
            "files": tree, "bytes": sum(t["s"] for t in tree), "created": p["created"], "watching": p["source"] == "path",
            "detect": detect(p, tree), "run": run_info(p), "base": web_base(p), "source": is_source(p)}


# ----------------------------------------------------------------------------- running code in any language
RUNS = {}                                               # project id -> running program
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
PORT_RX = re.compile(r"(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1?\]|::):(\d{2,5})|[Pp]ort[ :]+(\d{2,5})")
COMMON_PORTS = (3000, 3001, 4000, 4200, 5000, 5173, 5500, 8000, 8080, 8081, 8888, 9000)
EXT_RUN = {".py": ("Python", 'python "{f}"'), ".js": ("Node.js", 'node "{f}"'), ".mjs": ("Node.js", 'node "{f}"'), ".cjs": ("Node.js", 'node "{f}"'),
           ".ts": ("TypeScript", 'npx --yes tsx "{f}"'), ".php": ("PHP", 'php "{f}"'), ".rb": ("Ruby", 'ruby "{f}"'), ".pl": ("Perl", 'perl "{f}"'),
           ".lua": ("Lua", 'lua "{f}"'), ".ps1": ("PowerShell", 'powershell -NoProfile -ExecutionPolicy Bypass -File "{f}"'), ".bat": ("Batch", 'call ".\\{f}"'),
           ".cmd": ("Batch", 'call ".\\{f}"'), ".sh": ("Shell", 'bash "{f}"'), ".go": ("Go", 'go run "{f}"'), ".java": ("Java", 'java "{f}"'),
           ".jl": ("Julia", 'julia "{f}"'), ".r": ("R", 'Rscript "{f}"'), ".dart": ("Dart", 'dart run "{f}"'), ".swift": ("Swift", 'swift "{f}"'),
           ".vbs": ("VBScript", 'cscript //nologo "{f}"'), ".groovy": ("Groovy", 'groovy "{f}"'), ".coffee": ("CoffeeScript", 'npx --yes coffee "{f}"'),
           ".tcl": ("Tcl", 'tclsh "{f}"'), ".awk": ("AWK", 'awk -f "{f}"'), ".kts": ("Kotlin script", 'kotlin "{f}"'), ".ex": ("Elixir", 'elixir "{f}"'),
           ".exs": ("Elixir", 'elixir "{f}"'), ".zig": ("Zig", 'zig run "{f}"'), ".nim": ("Nim", 'nim r "{f}"'), ".rs": ("Rust", 'cargo run')}
HINTS = {"node": "Install Node.js from nodejs.org", "npm": "Install Node.js from nodejs.org", "npx": "Install Node.js from nodejs.org", "php": "Install PHP from php.net",
         "ruby": "Install Ruby from rubyinstaller.org", "bundle": "Install Ruby from rubyinstaller.org", "go": "Install Go from go.dev/dl", "java": "Install Java from adoptium.net",
         "cargo": "Install Rust from rustup.rs", "perl": "Install Perl from strawberryperl.com", "lua": "Install Lua from lua.org", "julia": "Install Julia from julialang.org",
         "rscript": "Install R from r-project.org", "dart": "Install Dart from dart.dev", "swift": "Install Swift from swift.org", "bash": "Install Git for Windows (it brings bash)",
         "deno": "Install Deno from deno.com", "dotnet": "Install .NET from dotnet.microsoft.com"}


def pyexe():
    exe = sys.executable or "python"
    if os.path.basename(exe).lower() == "pythonw.exe":
        alt = os.path.join(os.path.dirname(exe), "python.exe")
        exe = alt if os.path.exists(alt) else "python"
    return exe


NODE_DIR = os.path.join(DATA, "runtimes", "node")
NODE_STATE = {"state": "idle", "pct": 0, "msg": ""}


def node_bin():
    """The folder of the portable Node.js that Aqua Preview downloaded (empty text if there is none)."""
    d = NODE_DIR if os.name == "nt" else os.path.join(NODE_DIR, "bin")
    return d if os.path.isfile(os.path.join(d, "node.exe" if os.name == "nt" else "node")) else ""


def tool_path():
    nb = node_bin()
    return (nb + os.pathsep if nb else "") + os.environ.get("PATH", "")


def node_status():
    return {"portable": bool(node_bin()), "system": bool(shutil.which("node")), "job": dict(NODE_STATE)}


def _node_set(state, pct, msg):
    NODE_STATE.update(state=state, pct=pct, msg=msg)
    BUS.pub("node", **NODE_STATE)


def _http_get(url, limit=1 << 20):
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": "AquaPreview"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(limit)


def _get_node():
    import urllib.request
    try:
        mirror = os.environ.get("AQP_NODE_MIRROR", "https://nodejs.org/dist").rstrip("/")
        _node_set("downloading", 0, "Asking nodejs.org for the current version")
        idx = json.loads(_http_get(mirror + "/index.json", 8 << 20).decode("utf-8"))
        ver = next(v["version"] for v in idx if v.get("lts"))
        mach = platform.machine().lower()
        arch = "arm64" if mach in ("arm64", "aarch64") else "x64"
        sysn = platform.system()
        fname = "node-%s-%s-%s" % (ver, "win" if sysn == "Windows" else "darwin" if sysn == "Darwin" else "linux", arch) + (".zip" if sysn == "Windows" else ".tar.gz" if sysn == "Darwin" else ".tar.xz")
        sums = _http_get("%s/%s/SHASUMS256.txt" % (mirror, ver)).decode("utf-8", "replace")
        want = next((ln.split()[0] for ln in sums.splitlines() if ln.strip().endswith(" " + fname) or ln.strip().endswith("  " + fname)), "")
        if not want:
            raise ValueError("nodejs.org has no download for this computer (%s)." % fname)
        tmpdir = tempfile.mkdtemp(prefix="aqp_node_")
        arc = os.path.join(tmpdir, fname)
        h = hashlib.sha256()
        req = urllib.request.Request("%s/%s/%s" % (mirror, ver, fname), headers={"User-Agent": "AquaPreview"})
        with urllib.request.urlopen(req, timeout=30) as r, open(arc, "wb") as out:
            total = int(r.headers.get("Content-Length") or 0)
            got = 0
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                out.write(chunk)
                h.update(chunk)
                got += len(chunk)
                if got > 400 << 20:
                    raise ValueError("The download is bigger than expected, stopped.")
                _node_set("downloading", int(got * 90 / total) if total else 50, "Downloading Node.js %s (%d MB)" % (ver, got >> 20))
        _node_set("verifying", 92, "Checking the download is genuine")
        if not hmac.compare_digest(h.hexdigest().lower(), want.lower()):
            raise ValueError("The download did not match nodejs.org's checksum, so it was thrown away.")
        _node_set("extracting", 95, "Unpacking")
        stage = os.path.join(tmpdir, "x")
        os.makedirs(stage)
        if fname.endswith(".zip"):
            with zipfile.ZipFile(arc) as z:
                for i in z.infolist():
                    if i.is_dir():
                        continue
                    dst = safe_join(stage, i.filename.replace("\\", "/"))
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    with z.open(i) as s, open(dst, "wb") as o:
                        shutil.copyfileobj(s, o)
        else:
            import tarfile
            with tarfile.open(arc) as t:
                try:
                    t.extractall(stage, filter="data")
                except TypeError:
                    t.extractall(stage)
        tops = os.listdir(stage)
        src = os.path.join(stage, tops[0]) if len(tops) == 1 and os.path.isdir(os.path.join(stage, tops[0])) else stage
        shutil.rmtree(NODE_DIR, ignore_errors=True)
        os.makedirs(os.path.dirname(NODE_DIR), exist_ok=True)
        shutil.move(src, NODE_DIR)
        shutil.rmtree(tmpdir, ignore_errors=True)
        if not node_bin():
            raise ValueError("Node.js was unpacked but node was not found inside.")
        _node_set("done", 100, "Node.js %s is ready" % ver)
    except Exception as e:
        _node_set("error", 0, "%s: %s" % (type(e).__name__, e) if not isinstance(e, ValueError) else str(e))


def get_node():
    if NODE_STATE["state"] in ("downloading", "verifying", "extracting"):
        return
    _node_set("downloading", 0, "Starting")
    threading.Thread(target=_get_node, daemon=True).start()


def which_ok(cmd):
    first = cmd.strip().split(" ")[0].strip('"')
    if first.lower() in ("python", "python3", "py", "cmd"):
        return True, ""
    ok = bool(shutil.which(first, path=tool_path()))
    return ok, ("" if ok else HINTS.get(first.lower(), "Install %s, then run again" % first))


def detect(p, tree):
    paths = [t["p"] for t in tree]
    low = {x.lower() for x in paths}
    entry = p.get("entry") or ""
    root = root_of(p)
    cands = []

    def add(lang, cmd, kind="script"):
        if not any(c["cmd"] == cmd for c in cands):
            cands.append({"lang": lang, "cmd": cmd, "kind": kind})
    if "package.json" in low:
        try:
            with open(os.path.join(root, "package.json"), encoding="utf-8-sig") as f:
                pj = json.load(f)
        except Exception:
            pj = {}
        sc = pj.get("scripts") or {}
        pre = "" if os.path.isdir(os.path.join(root, "node_modules")) else "npm install && "
        if "start" in sc:
            add("Node.js", pre + "npm start", "server")
        elif "dev" in sc:
            add("Node.js", pre + "npm run dev", "server")
        elif pj.get("main") and pj["main"] in paths:
            add("Node.js", pre + 'node "%s"' % pj["main"], "server")
    if "manage.py" in low:
        add("Django", "python manage.py runserver {port}", "server")
    pm = next((x for x in ("app.py", "main.py", "server.py", "run.py", "wsgi.py") if x in low), None)
    if pm:
        add("Python", ("python -m pip install -r requirements.txt && " if "requirements.txt" in low else "") + 'python "%s"' % pm, "server")
    if any(x.endswith(".php") for x in low):
        add("PHP", "php -S 127.0.0.1:{port}", "server")
    if "config.ru" in low:
        add("Ruby", "bundle exec rackup -p {port}", "server")
    if "go.mod" in low:
        add("Go", "go run .", "server")
    if "cargo.toml" in low:
        add("Rust", "cargo run", "server")
    ext = os.path.splitext(entry.lower())[1]
    if entry and ext in EXT_RUN and ext not in (".html", ".htm"):
        add(EXT_RUN[ext][0], EXT_RUN[ext][1].replace("{f}", entry.replace("/", os.sep)))
    for x in sorted(paths, key=lambda s: (s.count("/"), s)):
        e = os.path.splitext(x.lower())[1]
        if e in EXT_RUN and e != ".rs" and len(cands) < 5:
            add(EXT_RUN[e][0], EXT_RUN[e][1].replace("{f}", x.replace("/", os.sep)))
    if not cands:
        return None
    first = cands[0]
    ok, hint = which_ok(first["cmd"].split("&&")[0])
    tok = first["cmd"].split("&&")[0].strip().split(" ")[0].lower()
    return dict(first, alts=cands[1:5], missing=not ok, hint=hint, getnode=(not ok and tok in ("node", "npm", "npx")), page=entry if entry.lower().endswith(".php") and entry.lower() != "index.php" else "")


def run_info(p):
    r = RUNS.get(p["id"])
    if not r:
        return None
    return {"state": r["state"], "cmd": r["cmd"], "url": r["url"], "code": r["code"], "port": r["port"], "t0": r["t0"]}


def log_line(p, level, msg, kind="run"):
    with lock:
        p["seq"] += 1
        ent = {"seq": p["seq"], "level": level, "msg": msg[:4000], "t": now_ms(), "page": "", "src": "", "stack": "", "kind": kind}
        p["logs"].append(ent)
    BUS.pub("log", id=p["id"], entry=ent)


def port_open(port):
    for host in ("127.0.0.1", "::1"):
        try:
            with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as s:
                s.settimeout(0.08)
                if s.connect_ex((host, port)) == 0:
                    return host
        except OSError:
            pass
    return None


def kill_tree(proc):
    try:
        if proc.poll() is not None:
            return
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True, creationflags=0x08000000)
        else:
            import signal
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
    except Exception:
        pass


def run_stop(pid):
    r = RUNS.get(pid)
    if r and r["proc"].poll() is None:
        r["stopping"] = True
        kill_tree(r["proc"])


def kill_all():
    for pid in list(RUNS):
        run_stop(pid)


def run_start(p, cmd):
    run_stop(p["id"])
    cmd = (cmd or "").strip()
    if not cmd or len(cmd) > 2000:
        raise ValueError("Type a command to run.")
    port = free_port(9100)
    full = re.sub(r"(^|&& )python ", lambda m: m.group(1) + '"%s" ' % pyexe(), cmd.replace("{port}", str(port)))
    env = dict(os.environ, PATH=tool_path(), PORT=str(port), HOST="127.0.0.1", PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8", FORCE_COLOR="0", NO_COLOR="1", BROWSER="none")
    kw = {"creationflags": 0x08000000 | 0x00000200} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen('cmd.exe /d /s /c "%s"' % full if os.name == "nt" else full, shell=os.name != "nt", cwd=root_of(p), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw)
    r = {"proc": proc, "cmd": cmd, "state": "running", "url": "", "code": None, "port": port, "t0": now_ms(), "seen": set(), "stopping": False,
         "before": {c for c in (port,) + COMMON_PORTS if port_open(c)}}
    RUNS[p["id"]] = r
    p["logs"].clear()
    BUS.pub("cleared", id=p["id"])
    log_line(p, "debug", "$ " + cmd)

    def pump(stream, level):
        for raw in iter(stream.readline, b""):
            try:
                txt = raw.decode("utf-8")
            except UnicodeDecodeError:
                try:
                    import ctypes
                    txt = raw.decode("cp%d" % ctypes.windll.kernel32.GetOEMCP(), "replace") if os.name == "nt" else raw.decode("latin-1")
                except Exception:
                    txt = raw.decode("latin-1")
            line = ANSI.sub("", txt.rstrip("\r\n"))
            for m in PORT_RX.finditer(line):
                try:
                    r["seen"].add(int(m.group(1) or m.group(2)))
                except ValueError:
                    pass
            log_line(p, level, line)

    def watch():
        while True:
            if proc.poll() is not None:
                time.sleep(0.25)
                r["code"] = proc.returncode
                r["state"] = "stopped" if r["stopping"] else "exited"
                log_line(p, "debug", "[%s%s]" % ("stopped" if r["stopping"] else "finished with code ", "" if r["stopping"] else proc.returncode))
                r["url"] = "" if r["state"] != "serving" else r["url"]
                BUS.pub("run", id=p["id"], run=run_info(p))
                return
            if not r["url"]:
                for c in [port] + sorted(r["seen"]) + list(COMMON_PORTS):
                    if c in r["before"] and c != port:
                        continue
                    host = port_open(c)
                    if host and (c == port or c in r["seen"] or c not in r["before"]):
                        r["url"] = "http://%s:%d/" % ("127.0.0.1" if host == "127.0.0.1" else "[::1]", c) + (detect_page(p) if True else "")
                        r["state"] = "serving"
                        r["port"] = c
                        log_line(p, "debug", "[serving on %s]" % r["url"])
                        BUS.pub("run", id=p["id"], run=run_info(p))
                        break
            time.sleep(0.35)
    for s, lv in ((proc.stdout, "log"), (proc.stderr, "error")):
        threading.Thread(target=pump, args=(s, lv), daemon=True).start()
    threading.Thread(target=watch, daemon=True).start()
    BUS.pub("run", id=p["id"], run=run_info(p))
    return run_info(p)


def detect_page(p):
    d = detect(p, list_tree(p))
    return (d or {}).get("page", "") or ""


def save_meta():
    items = [{"id": p["id"], "name": p["name"], "source": p["source"], "path": p.get("path", ""), "root": p["root"], "entry": p.get("entry", ""), "created": p["created"]}
             for p in PROJECTS.values()]
    items.sort(key=lambda x: -x["created"])
    write_json(META, items[:40])


def load_meta():
    for it in read_json(META, []):
        if os.path.isdir(it.get("root", "")):
            PROJECTS[it["id"]] = dict(it, version=1, logs=collections.deque(maxlen=600), missing=set(), seq=0, perf={})


def new_project(name, source="upload", root=None, path=""):
    pid = secrets.token_hex(4)
    if source == "upload":
        root = os.path.join(PROJ_DIR, pid)
        os.makedirs(root, exist_ok=True)
    p = {"id": pid, "name": clean_name(name), "source": source, "path": path, "root": root, "entry": "", "created": now_ms(), "version": 1,
         "logs": collections.deque(maxlen=600), "missing": set(), "seq": 0, "perf": {}}
    with lock:
        PROJECTS[pid] = p
        uploads = sorted((x for x in PROJECTS.values() if x["source"] == "upload"), key=lambda x: x["created"])
        for old in uploads[:-KEEP_UPLOADS]:              # only the newest uploads are kept; a path project is never touched
            shutil.rmtree(old["root"], ignore_errors=True)
            PROJECTS.pop(old["id"], None)
        save_meta()
    return p


def bump(p, why=""):
    with lock:
        p["version"] += 1
        p["missing"].clear()
        p["logs"].clear()
        qs = list(LIVE.get(p["id"], []))
    for q in qs:
        try:
            q.put_nowait("reload")
        except queue.Full:
            pass
    BUS.pub("reload", id=p["id"], version=p["version"], why=why, t=now_ms())


def commit(p, prefer=None):
    tree = list_tree(p)
    p["entry"] = guess_entry(tree, prefer or p.get("entry"))
    if web_base(p) and not prefer:
        p["entry"] = "index.html"
    with lock:
        save_meta()
    bump(p, "files")
    return public(p)


def extract_zip(p, data):
    z = zipfile.ZipFile(io.BytesIO(data))
    infos = [i for i in z.infolist() if not i.is_dir() and not i.filename.startswith("__MACOSX/") and os.path.basename(i.filename) != ".DS_Store"]
    if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_PROJECT or any(i.file_size > MAX_FILE for i in infos):
        raise ValueError("The ZIP is too big (limits: %d files, %d MB)." % (MAX_FILES, MAX_PROJECT // 1048576))
    names = [i.filename.replace("\\", "/") for i in infos]
    tops = {n.split("/", 1)[0] for n in names if "/" in n}
    strip = len(tops) == 1 and all("/" in n for n in names)           # a ZIP that holds one folder: look inside it
    for i, n in zip(infos, names):
        rel = n.split("/", 1)[1] if strip else n
        dst = safe_join(root_of(p), rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        with z.open(i) as src, open(dst, "wb") as out:
            shutil.copyfileobj(src, out)
    return len(infos)


DEMO = {
    "index.html": """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Demo site</title>
<link rel="stylesheet" href="theme.css"></head><body>
<header><b>Demo</b><nav><a href="#a">Why</a><a href="#b">How</a><a href="about.html">About</a></nav></header>
<section class="hero"><h1>Your site, <em>alive</em>.</h1><p>Resize the frame, rotate it, open it on localhost. Edit these files and watch it reload.</p>
<button id="b" onclick="hit()">Click me (watch the Console)</button></section>
<section id="a" class="cards"><div><h3>Any size</h3><p>Phone, tablet, laptop, desktop, or drag the edge.</p></div><div><h3>Console</h3><p>Logs and errors show up in the dock.</p></div><div><h3>Live</h3><p>Change a file, the page reloads by itself.</p></div></section>
<img src="contact.png" alt="A picture that is missing on purpose, see the Problems tab">
<script src="app.js"></script></body></html>""",
    "theme.css": """*{box-sizing:border-box}body{margin:0;font:16px/1.5 system-ui,sans-serif;background:#f6f3ee;color:#1b1b1f}
header{display:flex;justify-content:space-between;align-items:center;padding:18px 6vw;border-bottom:2px solid #1b1b1f;position:sticky;top:0;background:#f6f3ee}
nav a{margin-left:18px;color:inherit;font-weight:600;text-decoration:none}nav a:hover{text-decoration:underline}
.hero{padding:9vh 6vw}.hero h1{font-size:clamp(34px,8vw,84px);line-height:1;margin:0 0 14px;letter-spacing:-2px}.hero em{background:#ffd23d;font-style:normal;padding:0 .12em}
button{font:inherit;font-weight:700;padding:14px 22px;border:2px solid #1b1b1f;background:#1b1b1f;color:#fff;cursor:pointer;box-shadow:5px 5px 0 #ff5a36;transition:.15s}button:hover{transform:translate(-2px,-2px);box-shadow:7px 7px 0 #ff5a36}
.cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:16px;padding:0 6vw 6vh}.cards div{border:2px solid #1b1b1f;padding:20px;background:#fff}
img{display:block;margin:0 6vw 6vh;max-width:60%}""",
    "app.js": """let n=0;function hit(){n++;console.log('clicked',n,'times');if(n===3)console.warn('You clicked 3 times: this is a demo warning');if(n===5)setTimeout(function(){null.oops()},50)}
console.info('Demo site loaded');""",
    "about.html": """<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>About</title><link rel="stylesheet" href="theme.css">
<header><b>Demo</b><nav><a href="index.html">Home</a></nav></header><section class="hero"><h1>About <em>this</em></h1><p>A second page, to show that links inside the preview work.</p></section>""",
}


def make_demo():
    p = new_project("Demo site")
    for rel, body in DEMO.items():
        with open(safe_join(root_of(p), rel), "w", encoding="utf-8") as f:
            f.write(body)
    return p


# ----------------------------------------------------------------------------- browser helpers
def find_browser(prefer=None):
    cands = []
    if os.name == "nt":
        for env in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA"):
            base = os.environ.get(env)
            if base:
                edge = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
                chrome = os.path.join(base, "Google", "Chrome", "Application", "chrome.exe")
                cands += ([chrome, edge] if prefer == "chrome" else [edge, chrome])
    else:
        for n in (("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser") if prefer == "chrome" else
                  ("microsoft-edge", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser")):
            pth = shutil.which(n)
            if pth:
                cands.append(pth)
        cands += ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
                  "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser", "/Applications/Chromium.app/Contents/MacOS/Chromium"]
    return next((c for c in cands if os.path.exists(c)), None)


def open_window(url):
    exe = find_browser()
    if not exe:
        webbrowser.open(url)
        return None
    prof = os.path.join(DATA, "window-profile")
    os.makedirs(prof, exist_ok=True)
    return subprocess.Popen([exe, "--app=" + url, "--user-data-dir=" + prof, "--window-size=1440,900", "--no-first-run", "--no-default-browser-check",
                             "--autoplay-policy=no-user-gesture-required", "--disable-features=Translate,msEdgeShopping"])


def open_external(url, which):
    if not re.match(r"^https?://[^\s]+$", url or ""):
        return {"ok": False, "error": "Only http and https addresses can be opened."}
    if which in ("chrome", "edge"):
        exe = find_browser("chrome" if which == "chrome" else "edge")
        want = "chrome" if which == "chrome" else "msedge" if os.name == "nt" else "edge"
        if exe and (want in os.path.basename(exe).lower() or os.name != "nt" and which in exe.lower()):
            subprocess.Popen([exe, url])                  # list arguments, no shell: the address cannot run anything
            return {"ok": True, "browser": which}
    webbrowser.open(url)
    return {"ok": True, "browser": "default"}


def screenshot(url, w, h):
    exe = find_browser()
    if not exe:
        return {"ok": False, "error": "No Edge or Chrome was found to take the picture."}
    w, h = max(200, min(int(w), 4000)), max(200, min(int(h), 6000))
    name = "aqua-preview-%s-%dx%d.png" % (time.strftime("%Y%m%d-%H%M%S"), w, h)
    out = os.path.join(pictures_dir(), name)
    prof = tempfile.mkdtemp(prefix="aqp_shot_")
    try:
        args = [exe, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--user-data-dir=" + prof, "--window-size=%d,%d" % (w, h),
                "--run-all-compositor-stages-before-draw", "--screenshot=" + out, url]
        subprocess.run(args, capture_output=True, timeout=60, creationflags=0x08000000 if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "The picture took too long."}
    finally:
        shutil.rmtree(prof, ignore_errors=True)
    if not os.path.isfile(out) or os.path.getsize(out) < 500:
        return {"ok": False, "error": "The browser did not make a picture."}
    return {"ok": True, "path": out, "name": name, "bytes": os.path.getsize(out)}


def reveal(path):
    path = os.path.abspath(path)
    if not path.startswith(os.path.abspath(pictures_dir())) or not os.path.exists(path):
        return False
    if os.name == "nt":
        subprocess.Popen(["explorer", "/select,", path])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", path])
    else:
        subprocess.Popen(["xdg-open", os.path.dirname(path)])
    return True


# ----------------------------------------------------------------------------- the script every previewed page gets
INJECT_JS = r"""(function(){
if(window.__aqp)return;window.__aqp=1;
var ID=(document.currentScript&&new URL(document.currentScript.src).searchParams.get('id'))||'';
var q=[],timer=null,seq=0;
function ser(v,d){d=d||0;try{
 if(v===null)return 'null';if(v===undefined)return 'undefined';
 if(typeof v==='string')return d?JSON.stringify(v):v;
 if(typeof v==='function')return 'function '+(v.name||'');
 if(v instanceof Error)return (v.stack||v.name+': '+v.message);
 if(typeof Node!=='undefined'&&v instanceof Node)return '<'+(v.nodeName||'').toLowerCase()+(v.id?'#'+v.id:'')+'>';
 if(typeof v==='object'){if(d>2)return Array.isArray(v)?'[...]':'{...}';
  if(Array.isArray(v))return '['+v.slice(0,30).map(function(x){return ser(x,d+1)}).join(', ')+(v.length>30?', ...':'')+']';
  var o=[],k=Object.keys(v).slice(0,30);for(var i=0;i<k.length;i++)o.push(k[i]+': '+ser(v[k[i]],d+1));return '{'+o.join(', ')+'}'}
 return String(v)}catch(e){return '[unprintable]'}}
function send(level,msg,extra){var m={level:level,msg:String(msg).slice(0,4000),t:Date.now(),page:location.pathname+location.search,n:++seq};if(extra)for(var k in extra)m[k]=extra[k];q.push(m);
 if(!timer)timer=setTimeout(flush,60)}
function flush(){timer=null;if(!q.length)return;var b=JSON.stringify({id:ID,items:q.splice(0,50)});
 try{if(navigator.sendBeacon&&navigator.sendBeacon('/__aqp/log',new Blob([b],{type:'text/plain'})))return}catch(e){}
 try{fetch('/__aqp/log',{method:'POST',body:b,keepalive:true})}catch(e){}}
['log','info','warn','error','debug'].forEach(function(l){var o=console[l];console[l]=function(){try{send(l,Array.prototype.map.call(arguments,function(a){return ser(a)}).join(' '))}catch(e){}return o.apply(console,arguments)}});
addEventListener('error',function(e){if(e.target&&e.target!==window&&(e.target.src||e.target.href)){send('error','Failed to load '+(e.target.src||e.target.href),{kind:'resource'});return}
 send('error',(e.message||'Error'),{stack:e.error&&e.error.stack,src:(e.filename||'').replace(location.origin,'')+(e.lineno?':'+e.lineno+':'+e.colno:''),kind:'js'})},true);
addEventListener('unhandledrejection',function(e){var r=e.reason;send('error','Unhandled promise rejection: '+ser(r),{stack:r&&r.stack,kind:'js'})});
addEventListener('securitypolicyviolation',function(e){send('warn','Blocked by security policy: '+e.violatedDirective+' '+e.blockedURI,{kind:'csp'})});
addEventListener('load',function(){setTimeout(function(){try{var n=performance.getEntriesByType('navigation')[0],r=performance.getEntriesByType('resource'),b=0;r.forEach(function(x){b+=x.encodedBodySize||0});
 send('perf','',{dcl:n?Math.round(n.domContentLoadedEventEnd):0,load:n?Math.round(n.loadEventEnd):0,res:r.length,bytes:b,title:document.title})}catch(e){}},0)});
addEventListener('pagehide',flush);
try{var y=sessionStorage.getItem('aqp_y');if(y){sessionStorage.removeItem('aqp_y');addEventListener('load',function(){scrollTo(0,+y)})}}catch(e){}
var insp=false,hl=null,syncing=0;
document.addEventListener('dragenter',function(e){e.preventDefault();try{parent.postMessage({aqp:'drag'},'*')}catch(x){}},true);
document.addEventListener('dragover',function(e){e.preventDefault()},true);
document.addEventListener('drop',function(e){e.preventDefault()},true);
function sel(el){if(el.id)return '#'+el.id;var s=el.tagName.toLowerCase();if(el.className&&typeof el.className==='string'&&el.className.trim())s+='.'+el.className.trim().split(/\s+/).slice(0,2).join('.');return s}
function hbox(){if(!hl){hl=document.createElement('div');hl.style.cssText='position:fixed;pointer-events:none;z-index:2147483647;border:2px solid #3dd6c6;background:rgba(61,214,198,.18)';document.documentElement.appendChild(hl)}return hl}
document.addEventListener('mousemove',function(e){if(!insp||!e.target.getBoundingClientRect)return;var r=e.target.getBoundingClientRect(),b=hbox();b.style.display='block';b.style.left=r.left+'px';b.style.top=r.top+'px';b.style.width=r.width+'px';b.style.height=r.height+'px'},true);
document.addEventListener('click',function(e){if(!insp)return;e.preventDefault();e.stopPropagation();var t=e.target,r=t.getBoundingClientRect(),c=getComputedStyle(t);
 send('info','Inspect  '+sel(t)+'   '+Math.round(r.width)+' x '+Math.round(r.height)+'   font '+c.fontSize+' '+(c.fontFamily||'').split(',')[0]+'   color '+c.color+'   background '+c.backgroundColor+'   margin '+c.margin+'   padding '+c.padding,{kind:'inspect'});
 insp=false;if(hl)hl.style.display='none';document.documentElement.style.cursor='';try{parent.postMessage({aqp:'inspected'},'*')}catch(x){}},true);
addEventListener('message',function(e){var d=e.data;if(!d||!d.aqp)return;
 if(d.aqp==='eval'){send('debug','> '+d.code);try{var r=(0,eval)(d.code);send('result',ser(r))}catch(x){send('error',String(x&&x.stack||x),{kind:'js'})}}
 else if(d.aqp==='inspect'){insp=!!d.on;if(!insp&&hl)hl.style.display='none';document.documentElement.style.cursor=insp?'crosshair':''}
 else if(d.aqp==='scroll'){syncing=1;var m=document.documentElement.scrollHeight-innerHeight;scrollTo(0,d.r*m);setTimeout(function(){syncing=0},80)}});
addEventListener('scroll',function(){if(syncing)return;var m=document.documentElement.scrollHeight-innerHeight;try{parent.postMessage({aqp:'scroll',r:m>0?scrollY/m:0},'*')}catch(x){}},{passive:true});
try{var es=new EventSource('/__aqp/live?id='+encodeURIComponent(ID));es.onmessage=function(e){if(e.data==='reload'){try{sessionStorage.setItem('aqp_y',scrollY)}catch(x){}location.reload()}}}catch(e){}
})();"""


# ----------------------------------------------------------------------------- HTTP: shared pieces
class Quiet(http.server.BaseHTTPRequestHandler):
    server_version = "AquaPreview/1.0"

    def log_message(self, *a):
        pass

    def send_bytes(self, code, body, ctype="application/octet-stream", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, obj, code=200):
        self.send_bytes(code, json.dumps(obj), "application/json; charset=utf-8")

    def read_body(self, limit=MAX_FILE):
        n = int(self.headers.get("Content-Length") or 0)
        if n > limit:
            raise ValueError("The file is too big (limit %d MB)." % (limit // 1048576))
        return self.rfile.read(n) if n else b""

    def stream_sse(self, q, first=None, on_close=None):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            if first is not None:
                self.wfile.write(("data: %s\n\n" % (first if isinstance(first, str) else json.dumps(first))).encode())
                self.wfile.flush()
            while True:
                try:
                    msg = q.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                self.wfile.write(("data: %s\n\n" % (msg if isinstance(msg, str) else json.dumps(msg))).encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionError, OSError):
            pass
        finally:
            if on_close:
                on_close()


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


# ----------------------------------------------------------------------------- HTTP: the app (interface + API)
class AppHandler(Quiet):
    def _host_ok(self):
        return (self.headers.get("Host") or "").split(":")[0] in ("127.0.0.1", "localhost")      # blocks DNS-rebinding

    def _auth(self):
        return self._host_ok() and hmac.compare_digest(self.headers.get("X-AQP-Token", ""), TOKEN)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if not self._host_ok():
            return self.send_bytes(403, "Forbidden")
        if u.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "ui.html"), encoding="utf-8") as f:
                html = f.read().replace("__TOKEN__", TOKEN).replace("__PV__", str(PORTS["pv"])).replace("__PLATFORM__", platform.system())
            return self.send_bytes(200, html, "text/html; charset=utf-8")
        if u.path == "/icon.png":
            try:
                with open(os.path.join(HERE, "aqua_preview_256.png"), "rb") as f:
                    return self.send_bytes(200, f.read(), "image/png")
            except OSError:
                return self.send_bytes(404, "")
        if u.path == "/api/ping":
            LAST_PING[0] = time.time()
            LAST_PING[1] = LAST_PING[1] or LAST_PING[0]
            return self.send_json({"ok": True, "app": "aqua-preview"})
        if u.path == "/api/events":
            if not hmac.compare_digest(q.get("t", ""), TOKEN):
                return self.send_bytes(403, "Forbidden")
            qq = BUS.sub()
            return self.stream_sse(qq, {"type": "hello"}, lambda: BUS.unsub(qq))
        if not self._auth():
            return self.send_bytes(403, "Forbidden")
        if u.path == "/api/projects":
            with lock:
                items = sorted(PROJECTS.values(), key=lambda p: -p["created"])
                return self.send_json({"projects": [{"id": p["id"], "name": p["name"], "source": p["source"], "path": p.get("path", ""), "entry": p.get("entry", ""), "created": p["created"],
                                                     "alive": os.path.isdir(p["root"])} for p in items], "pictures": pictures_dir(), "browser": bool(find_browser()), "node": node_status()})
        if u.path == "/api/node":
            return self.send_json(node_status())
        m = re.match(r"^/api/project/([0-9a-f]{8})$", u.path)
        if m:
            p = PROJECTS.get(m.group(1))
            return self.send_json(public(p)) if p else self.send_json({"error": "No such project"}, 404)
        m = re.match(r"^/api/project/([0-9a-f]{8})/logs$", u.path)
        if m and m.group(1) in PROJECTS:
            return self.send_json({"logs": list(PROJECTS[m.group(1)]["logs"]), "missing": sorted(PROJECTS[m.group(1)]["missing"]), "perf": PROJECTS[m.group(1)]["perf"]})
        self.send_bytes(404, "Not found")

    def do_POST(self):
        self._write()

    do_PUT = do_POST

    def do_DELETE(self):
        self._write()

    def _write(self):
        if not self._auth():
            return self.send_bytes(403, "Forbidden")
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        try:
            return self._route(u.path, q)
        except ValueError as e:
            return self.send_json({"ok": False, "error": str(e)}, 400)
        except Exception as e:
            return self.send_json({"ok": False, "error": "%s: %s" % (type(e).__name__, e)}, 500)

    def _route(self, path, q):
        m = re.match(r"^/api/project/([0-9a-f]{8})/(file|zip|commit|remove|rename|logs|run|stop|stdin)$", path)
        if path == "/api/project/new":
            b = json.loads(self.read_body(1 << 20) or b"{}")
            p = new_project(b.get("name") or "Site")
            return self.send_json({"ok": True, "id": p["id"]})
        if path == "/api/project/open-path":
            b = json.loads(self.read_body(1 << 20) or b"{}")
            raw = str(b.get("path") or "").strip().strip('"')
            raw = os.path.expanduser(raw)
            if not os.path.exists(raw):
                raise ValueError("That path does not exist: %s" % raw)
            raw = os.path.abspath(raw)
            if os.path.isfile(raw):
                root, prefer = os.path.dirname(raw), os.path.basename(raw)
            else:
                root, prefer = raw, None
            if os.path.normcase(root) in (os.path.normcase(os.path.abspath(os.sep)), os.path.normcase(os.path.expanduser("~"))):
                raise ValueError("Pick a folder that holds the site, not a whole drive or your home folder.")
            with lock:
                same = next((x for x in PROJECTS.values() if x["source"] == "path" and os.path.normcase(x["root"]) == os.path.normcase(root)), None)
            p = same or new_project(os.path.basename(root) or "Site", "path", root, raw)
            return self.send_json({"ok": True, "project": commit(p, prefer)})
        if path == "/api/get-node":
            get_node()
            return self.send_json({"ok": True, "node": node_status()})
        if path == "/api/demo":
            p = make_demo()
            return self.send_json({"ok": True, "project": commit(p, "index.html")})
        if path == "/api/screenshot":
            b = json.loads(self.read_body(1 << 20) or b"{}")
            return self.send_json(screenshot(b.get("url", ""), b.get("w", 1280), b.get("h", 800)))
        if path == "/api/open-external":
            b = json.loads(self.read_body(1 << 20) or b"{}")
            return self.send_json(open_external(b.get("url", ""), b.get("browser", "default")))
        if path == "/api/reveal":
            b = json.loads(self.read_body(1 << 20) or b"{}")
            return self.send_json({"ok": reveal(b.get("path", ""))})
        if m:
            p = PROJECTS.get(m.group(1))
            if not p:
                return self.send_json({"ok": False, "error": "No such project"}, 404)
            act = m.group(2)
            if p["source"] == "path" and act in ("file", "zip", "remove"):
                raise ValueError("This project is a real folder on your computer: it is read live and never changed.")
            if act == "file":
                rel = q.get("path", "")
                data = self.read_body()
                dst = safe_join(root_of(p), rel)
                if sum(t["s"] for t in list_tree(p)) + len(data) > MAX_PROJECT:
                    raise ValueError("The project is too big (limit %d MB)." % (MAX_PROJECT // 1048576))
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                with open(dst, "wb") as f:
                    f.write(data)
                return self.send_json({"ok": True})
            if act == "zip":
                n = extract_zip(p, self.read_body(MAX_PROJECT))
                return self.send_json({"ok": True, "files": n})
            if act == "run":
                b = json.loads(self.read_body(1 << 20) or b"{}")
                cmd = str(b.get("cmd") or "").strip() or (detect(p, list_tree(p)) or {}).get("cmd", "")
                return self.send_json({"ok": True, "run": run_start(p, cmd)})
            if act == "stop":
                run_stop(p["id"])
                return self.send_json({"ok": True})
            if act == "stdin":
                b = json.loads(self.read_body(1 << 20) or b"{}")
                r = RUNS.get(p["id"])
                if not r or r["proc"].poll() is not None:
                    raise ValueError("Nothing is running.")
                txt = str(b.get("text", ""))[:2000]
                log_line(p, "debug", "> " + txt)
                try:
                    r["proc"].stdin.write((txt + "\n").encode("utf-8"))
                    r["proc"].stdin.flush()
                except OSError:
                    raise ValueError("The program is not reading input.")
                return self.send_json({"ok": True})
            if act == "commit":
                b = json.loads(self.read_body(1 << 20) or b"{}")
                return self.send_json({"ok": True, "project": commit(p, b.get("entry"))})
            if act == "remove":
                b = json.loads(self.read_body(1 << 20) or b"{}")
                for rel in b.get("paths", [])[:2000]:
                    try:
                        fp = safe_join(root_of(p), rel)
                        if os.path.isfile(fp):
                            os.remove(fp)
                    except ValueError:
                        pass
                return self.send_json({"ok": True})
            if act == "rename":
                b = json.loads(self.read_body(1 << 20) or b"{}")
                p["name"] = clean_name(b.get("name"), p["name"])
                with lock:
                    save_meta()
                return self.send_json({"ok": True, "name": p["name"]})
            if act == "logs":
                p["logs"].clear()
                p["missing"].clear()
                BUS.pub("cleared", id=p["id"])
                return self.send_json({"ok": True})
        m = re.match(r"^/api/project/([0-9a-f]{8})$", path)
        if m and self.command == "DELETE":
            p = PROJECTS.get(m.group(1))
            if p:
                run_stop(p["id"])
                with lock:
                    PROJECTS.pop(p["id"], None)
                    save_meta()
                if p["source"] == "upload":
                    shutil.rmtree(p["root"], ignore_errors=True)
            return self.send_json({"ok": True})
        self.send_bytes(404, "Not found")


# ----------------------------------------------------------------------------- HTTP: the previewed site (its own port)
class PreviewHandler(Quiet):
    def _serve_file(self, p, rel):
        root = pick_root(p, rel)
        try:
            fp = safe_join(root, rel) if rel else root
        except ValueError:
            return self.send_bytes(400, "Bad path")
        if os.path.isdir(fp):
            for idx in ("index.html", "index.htm"):
                if os.path.isfile(os.path.join(fp, idx)):
                    fp = os.path.join(fp, idx)
                    break
            else:
                if not rel and p.get("entry") and os.path.isfile(os.path.join(root, p["entry"])):
                    fp = os.path.join(root, p["entry"])
                else:
                    return self._listing(p, fp, rel)
        if not os.path.isfile(fp) and rel and "." not in os.path.basename(rel):          # clean links: /about -> about.html, or a single-page app -> its start page
            for cand in (rel + ".html", rel + "/index.html", p.get("entry") or ""):
                try:
                    cp = safe_join(root, cand) if cand else ""
                except ValueError:
                    cp = ""
                if cp and os.path.isfile(cp) and cand.lower().endswith((".html", ".htm")):
                    fp = cp
                    break
        if not os.path.isfile(fp):
            if not rel.lower().endswith("favicon.ico"):
                with lock:
                    new = rel not in p["missing"]
                    p["missing"].add(rel)
                if new:
                    BUS.pub("missing", id=p["id"], path=rel, t=now_ms())
            return self.send_bytes(404, "Not found: %s\n(Aqua Preview: this file is not in the project.)" % rel, "text/plain; charset=utf-8")
        ctype = mimetypes.guess_type(fp)[0] or "application/octet-stream"
        dest = self.headers.get("Sec-Fetch-Dest", "")
        if dest in ("iframe", "document") and "raw=1" not in (self.path.split("?", 1) + [""])[1] and not fp.lower().endswith(VIEWABLE + (".html", ".htm")) \
                and not ctype.startswith(("text/", "image/", "video/", "audio/")) and ctype not in ("application/json", "application/pdf", "application/javascript"):
            return self._card(p, rel, fp, ctype)
        if ctype.startswith("text/") or ctype in ("application/json", "application/javascript", "image/svg+xml"):
            ctype += "; charset=utf-8" if "charset" not in ctype else ""
        if fp.lower().endswith((".html", ".htm")):
            with open(fp, "rb") as f:
                raw = f.read()
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("latin-1")
            tag = '<script src="/__aqp/inject.js?id=%s" data-aqp></script>' % p["id"]
            mm = re.search(r"<head[^>]*>", text, re.I) or re.search(r"<html[^>]*>", text, re.I)
            if mm:
                text = text[:mm.end()] + tag + text[mm.end():]
            else:
                dm = re.match(r"\s*<!doctype[^>]*>", text, re.I)
                text = (text[:dm.end()] + tag + text[dm.end():]) if dm else tag + text
            return self.send_bytes(200, text, "text/html; charset=utf-8", {"Set-Cookie": "aqp=%s; Path=/; SameSite=Lax" % p["id"]})
        size = os.path.getsize(fp)
        rng = re.match(r"bytes=(\d*)-(\d*)$", self.headers.get("Range", ""))
        start, end, code = 0, size - 1, 200
        if rng and size:
            a, b = rng.groups()
            if a == "" and b:
                start = max(0, size - int(b))
            else:
                start = int(a or 0)
                end = min(int(b), size - 1) if b else size - 1
            code = 206
        if start > end or start >= size:
            return self.send_bytes(416, "", "text/plain", {"Content-Range": "bytes */%d" % size})
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-store")
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(fp, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(65536, left))
                if not chunk:
                    break
                try:
                    self.wfile.write(chunk)
                except (BrokenPipeError, ConnectionError, OSError):
                    return
                left -= len(chunk)

    def _card(self, p, rel, fp, ctype):
        size = os.path.getsize(fp)
        name = os.path.basename(fp)
        ext = (os.path.splitext(name)[1] or "FILE").upper().lstrip(".")[:6]
        sz = "%.1f MB" % (size / 1048576) if size > 1048576 else "%.1f KB" % (size / 1024) if size > 1024 else "%d B" % size
        href = "/p/%s/%s?raw=1" % (p["id"], urllib.parse.quote(rel))
        e = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        body = ("<!doctype html><meta charset=utf-8><title>%s</title><body style=\"margin:0;height:100vh;display:grid;place-items:center;background:#15171b;color:#e8e9ec;font:16px 'Segoe UI',sans-serif\">"
                "<div style=\"text-align:center;padding:30px\"><div style=\"width:110px;height:130px;margin:0 auto 18px;border:3px solid #3dd6c6;display:grid;place-items:center;font:700 22px Consolas,monospace;color:#3dd6c6\">%s</div>"
                "<div style=\"font-size:22px;font-weight:700;word-break:break-all\">%s</div><div style=\"color:#8a909a;margin:6px 0 18px\">%s, %s</div>"
                "<p style=\"color:#8a909a;max-width:360px;margin:0 auto 20px\">A browser cannot show this kind of file, so here are its details.</p>"
                "<a href=\"%s\" download=\"%s\" style=\"display:inline-block;padding:11px 22px;background:#3dd6c6;color:#04201d;font-weight:700;text-decoration:none\">Download</a></div>") % (
            e(name), e(ext), e(name), e(ctype), sz, href, e(name))
        return self.send_bytes(200, body, "text/html; charset=utf-8")

    def _listing(self, p, fp, rel):
        names = sorted(os.listdir(fp))
        base = "/p/%s/%s" % (p["id"], (rel.rstrip("/") + "/") if rel else "")
        rows = "".join('<li><a href="%s%s">%s</a></li>' % (base, urllib.parse.quote(n) + ("/" if os.path.isdir(os.path.join(fp, n)) else ""), n) for n in names)
        return self.send_bytes(200, "<!doctype html><meta charset=utf-8><title>Files</title><style>body{font:16px system-ui;padding:30px}li{margin:6px 0}</style><h2>Files here</h2><ul>%s</ul>" % rows,
                               "text/html; charset=utf-8")

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(u.query))
        if u.path == "/__aqp/inject.js":
            return self.send_bytes(200, INJECT_JS, "text/javascript; charset=utf-8")
        if u.path == "/__aqp/live":
            pid = q.get("id", "")
            qq = queue.Queue(maxsize=50)
            with lock:
                LIVE.setdefault(pid, []).append(qq)

            def off():
                with lock:
                    if qq in LIVE.get(pid, []):
                        LIVE[pid].remove(qq)
            return self.stream_sse(qq, "hello", off)
        m = re.match(r"^/p/([0-9a-f]{8})(/.*)?$", u.path)
        if not m:
            # a page that asks for "/style.css" (a path from the site root): serve it from the project that page belongs to
            ref = re.search(r"/p/([0-9a-f]{8})/", self.headers.get("Referer", "")) or re.search(r"aqp=([0-9a-f]{8})", self.headers.get("Cookie", ""))
            rp = PROJECTS.get(ref.group(1)) if ref else None
            if rp and u.path != "/":
                return self._serve_file(rp, urllib.parse.unquote(u.path[1:]))
            return self.send_bytes(404, "Aqua Preview serves your site under /p/<id>/")
        p = PROJECTS.get(m.group(1))
        if not p:
            return self.send_bytes(404, "This preview is gone. Drop the site again.")
        if m.group(2) is None:
            self.send_response(302)
            self.send_header("Location", "/p/%s/" % p["id"])
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        rel = urllib.parse.unquote(m.group(2)[1:])
        self._serve_file(p, rel)

    do_HEAD = do_GET

    def do_POST(self):
        if urllib.parse.urlparse(self.path).path != "/__aqp/log":
            return self.send_bytes(404, "Not found")
        try:
            b = json.loads(self.read_body(1 << 20) or b"{}")
        except ValueError:
            return self.send_bytes(400, "bad")
        p = PROJECTS.get(str(b.get("id", "")))
        if p:
            for it in (b.get("items") or [])[:60]:
                if it.get("level") == "perf":
                    p["perf"] = {k: it.get(k) for k in ("dcl", "load", "res", "bytes", "title", "page")}
                    BUS.pub("perf", id=p["id"], perf=p["perf"])
                    continue
                with lock:
                    p["seq"] += 1
                    ent = {"seq": p["seq"], "level": str(it.get("level", "log"))[:8], "msg": str(it.get("msg", ""))[:4000], "t": it.get("t") or now_ms(), "page": str(it.get("page", ""))[:200],
                           "src": str(it.get("src", ""))[:300], "stack": str(it.get("stack") or "")[:3000], "kind": str(it.get("kind", ""))[:12]}
                    p["logs"].append(ent)
                BUS.pub("log", id=p["id"], entry=ent)
        self.send_bytes(204, "")


# ----------------------------------------------------------------------------- watching a real folder
def watcher():
    sigs = {}
    while True:
        time.sleep(0.8)
        with lock:
            watched = [p for p in PROJECTS.values() if p["source"] == "path"]
        for p in watched:
            try:
                h, n = 0, 0
                for dp, dns, fns in os.walk(root_of(p)):
                    dns[:] = [d for d in dns if d not in SKIP_DIRS]
                    for fn in fns:
                        try:
                            s = os.stat(os.path.join(dp, fn))
                        except OSError:
                            continue
                        h ^= hash((os.path.join(dp, fn), s.st_mtime_ns, s.st_size))
                        n += 1
                        if n > 4000:
                            break
                    if n > 4000:
                        break
                sig = (h, n)
                if p["id"] in sigs and sigs[p["id"]] != sig:
                    p["entry"] = guess_entry(list_tree(p), p.get("entry")) if not os.path.isfile(os.path.join(root_of(p), p.get("entry") or "?")) else p["entry"]
                    bump(p, "disk")
                sigs[p["id"]] = sig
            except Exception:
                pass


def idle_guard(grace=300, first=180):
    """Close the app when its window is gone. A window that is open keeps a live-events connection, so it is only
    treated as gone when that connection is closed AND there has been no ping for a while (a minimised window's
    timers are slowed by the browser, so pings alone are not a safe signal)."""
    start = time.time()
    while True:
        time.sleep(3)
        with lock:
            watching = len(BUS.subs)
        if watching:
            LAST_PING[0] = max(LAST_PING[0], time.time() - 1)
            continue
        if LAST_PING[1] and time.time() - LAST_PING[0] > grace:
            kill_all()
            os._exit(0)
        if not LAST_PING[1] and time.time() - start > first:
            kill_all()
            os._exit(0)


def already_running(port):
    try:
        import urllib.request
        with urllib.request.urlopen("http://127.0.0.1:%d/api/ping" % port, timeout=1.5) as r:
            return json.loads(r.read().decode()).get("app") == "aqua-preview"
    except Exception:
        return False


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("path", nargs="?", help="a folder or an HTML file to open")
    ap.add_argument("--port", type=int, default=8870)
    ap.add_argument("--no-window", action="store_true")
    ap.add_argument("--keep", action="store_true", help="do not close when the window closes")
    a = ap.parse_args(argv)
    os.makedirs(PROJ_DIR, exist_ok=True)
    if already_running(a.port) and not a.no_window:
        open_window("http://127.0.0.1:%d" % a.port)
        return 0
    PORTS["ui"] = free_port(a.port)
    PORTS["pv"] = free_port(PORTS["ui"] + 1)
    load_meta()
    ui = Server(("127.0.0.1", PORTS["ui"]), AppHandler)
    pv = Server(("127.0.0.1", PORTS["pv"]), PreviewHandler)
    for s in (ui, pv):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    threading.Thread(target=watcher, daemon=True).start()
    if not a.keep and not a.no_window:
        threading.Thread(target=idle_guard, daemon=True).start()
    url = "http://127.0.0.1:%d" % PORTS["ui"]
    if a.path:
        url += "/?open=" + urllib.parse.quote(os.path.abspath(a.path))
    print("Aqua Preview: %s   (previews on port %d)" % (url, PORTS["pv"]), flush=True)
    if not a.no_window:
        open_window(url)
    import atexit
    atexit.register(kill_all)
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
