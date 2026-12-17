"""Local DCORE launcher. Use Ctrl+C in this console to stop all its services."""
import argparse
import ast
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager

ROOT = Path(__file__).resolve().parent
SCRIPTS = {"discord": "app.py", "dashboard": "dashboard/app.py", "telegram": "tg.py"}
QUIET_SECONDS = 2.0
GRACE_SECONDS = 40
CREATE_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)


def log(name, message):
    print(f"[live:{name}] {message}", flush=True)


def entry(name):
    """A direct invocation supervises only its own service."""
    if os.environ.pop("DCORE_LIVE_WORKER", None) != name:
        raise SystemExit(main([name]))


def on_stop(callback):
    """EOF also closes the worker if the launcher disappears unexpectedly."""
    def listen():
        try:
            if os.name == "nt":
                # A pending synchronous read on stdin can deadlock NumPy's
                # native module initialization on Windows. Only check for EOF.
                import _winapi
                import msvcrt
                pipe = msvcrt.get_osfhandle(sys.stdin.fileno())
                while True:
                    try:
                        _winapi.PeekNamedPipe(pipe, 0)
                    except BrokenPipeError:
                        break
                    time.sleep(0.25)
            else:
                os.read(sys.stdin.fileno(), 1)
        finally:
            callback()
    threading.Thread(target=listen, daemon=True, name="live-stop").start()


@contextmanager
def service_lock(name, root=ROOT):
    # An OS lock is released on process exit, even after a crash.
    folder = root / ".dcore-live"
    folder.mkdir(exist_ok=True)
    with (folder / (name + ".lock")).open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True


def running_scripts():
    """Respect instances started before this launcher was installed."""
    import psutil
    running = {}
    paths = {ROOT / script: name for name, script in SCRIPTS.items()}
    for proc in psutil.process_iter(["name"]):
        if proc.pid == os.getpid() or not (proc.info["name"] or "").lower().startswith("python"):
            continue
        try:
            script = next((arg for arg in proc.cmdline()[1:] if arg.endswith(".py")), None)
            if script and Path(script).name in {"app.py", "tg.py"}:
                path = (Path(proc.cwd()) / script).resolve()
                if path in paths:
                    running[paths[path]] = proc.pid
        except (psutil.Error, OSError):
            continue
    return running


def snapshot(root=ROOT):
    """Watch sources, never generated files, local data, caches or test output."""
    files = {}
    def add(path, stat):
        files[path.relative_to(root).as_posix()] = (stat.st_mtime_ns, stat.st_size)

    def walk(folder, python_only):
        if not folder.is_dir():
            return
        with os.scandir(folder) as entries:
            for item in entries:
                if item.name.startswith((".", "~")) or item.name in {"__pycache__", "node_modules", "dist"}:
                    continue
                if item.is_dir(follow_symlinks=False):
                    walk(Path(item.path), python_only)
                elif item.is_file(follow_symlinks=False) and not item.name.endswith(("~", ".tmp", ".swp")):
                    if not python_only or item.name.endswith(".py"):
                        add(Path(item.path), item.stat())

    for name in (".env", "config/config.json",
                 "dashboard/.env", "dashboard/.env.local", "dashboard/.env.production",
                 "dashboard/.env.production.local", "dashboard/index.html", "dashboard/vite.config.js",
                 "dashboard/package.json", "dashboard/package-lock.json"):
        path = root / name
        if path.is_file():
            add(path, path.stat())
    for name in ("cogs", "tools"):
        walk(root / name, True)
    for name in ("assets", "fonts", "dashboard/src", "dashboard/public"):
        walk(root / name, False)
    for path in root.glob("*.py"):
        if path.name not in {"start_all.py", "reddit_bot.py", "twitch_bot.py", "social_worker.py"}:
            add(path, path.stat())
    walk(root / "dashboard", True)
    return files


def dependencies(root, script):
    """Track transitive local imports, including lazy imports in handlers."""
    seen, pending = set(), [script]
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        try:
            tree = ast.parse((root / name).read_bytes())
        except (OSError, SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    prefix = Path(name).parts[:-node.level]
                    base = ".".join((*prefix, base)).strip(".")
                modules = [base, *(base + "." + alias.name for alias in node.names)]
            else:
                continue
            for module in modules:
                if module.startswith("tools.") or (module.isidentifier() and (root / (module + ".py")).is_file()):
                    path = module.replace(".", "/")
                    for candidate in (path + ".py", path + "/__init__.py"):
                        if (root / candidate).is_file():
                            pending.append(candidate)
    return seen


def affected(paths, imports):
    result = set()
    for path in paths:
        if path == ".env":
            result.update(SCRIPTS)
        elif path.startswith("dashboard/"):
            if path.endswith(".py") or path == "dashboard/.env":
                result.add("dashboard")
            if not path.endswith(".py"):
                result.add("web")
        elif path == "tg.py":
            result.add("telegram")
        else:
            # Discord dynamically discovers all cogs and their support modules.
            result.add("discord")
            result.update(name for name, files in imports.items() if path in files)
    return result


def validate(root, name, changes):
    """Never import the live bot or touch its database for validation."""
    required = {SCRIPTS[name]}
    if name == "discord":
        required.add("config/config.json")
    for path in required | set(changes):
        file = root / path
        if path == ".env" and (not file.is_file() or not file.read_bytes().strip()):
            raise ValueError("Missing or empty .env")
        if path not in required and not file.exists():
            continue
        if path.endswith(".py"):
            source = file.read_bytes()
            if not source.strip() and (path in required or path.startswith("cogs/") and not file.name.startswith("_")):
                raise ValueError(f"Empty script: {path}")
            compile(source, path, "exec")
        elif path == "config/config.json":
            config = json.loads(file.read_bytes())
            if not isinstance(config, dict) or "Shards" not in config:
                raise ValueError("Missing Shards in config/config.json")


class Service:
    def __init__(self, name, root=ROOT):
        self.name, self.root = name, root
        self.process = None
        self.deadline = None
        self.retry_at = self.failures = 0
        self.pending = set()
        self.blocked = False

    def update(self, changes):
        self.pending.update(changes)
        try:
            validate(self.root, self.name, self.pending)
        except (OSError, SyntaxError, ValueError) as exc:
            self.blocked = True
            log(self.name, f"Update paused until corrected: {exc}")
            return
        self.pending.clear()
        self.blocked = False
        self.retry_at = self.failures = 0
        self.stop()

    def stop(self):
        if self.process is not None and self.deadline is None:
            self.deadline = time.monotonic() + GRACE_SECONDS
            self.process.stdin.close()

    def failed(self, now, reason):
        delay = min(60, 3 * 2 ** min(self.failures, 5))
        self.failures += 1
        self.retry_at = now + delay
        log(self.name, f"{reason}. Retrying in {delay}s.")

    def tick(self, now, shutdown=False):
        if self.process is not None:
            code = self.process.poll()
            if code is None:
                if self.deadline is not None and now >= self.deadline:
                    log(self.name, "Grace period expired, stopping worker.")
                    self.process.kill()
                    self.deadline = now + 5
                return
            self.process.stdin.close()
            self.process = None
            if self.deadline is None and not shutdown:
                if now - self.started >= 120:
                    self.failures = 0
                self.failed(now, f"Process exited ({code})")
            self.deadline = None
        if shutdown or self.blocked or now < self.retry_at:
            return
        try:
            # Ignore stale bytecode even for two same-size edits in one second.
            self.process = subprocess.Popen(
                [sys.executable, "-u", "-B", "-X", "pycache_prefix=.dcore-live/cache", SCRIPTS[self.name]],
                stdin=subprocess.PIPE, cwd=self.root, creationflags=CREATE_GROUP,
                env={**os.environ, "DCORE_LIVE_WORKER": self.name, "PYTHONUTF8": "1"})
            self.started = now
            log(self.name, f"Started PID {self.process.pid}")
        except OSError as exc:
            self.failed(now, exc)


def publish(stage, dist):
    """Install assets first. The HTML entry point changes in one rename."""
    index = stage / "index.html"
    html = index.read_text(encoding="utf-8")
    if "</head>" not in html or not (stage / "assets").is_dir():
        raise ValueError("Incomplete dashboard build")
    marker = f'<meta name="dcore-build" content="{uuid.uuid4().hex}">'
    index.write_text(html.replace("</head>", marker + "</head>", 1), encoding="utf-8")
    dist.mkdir(parents=True, exist_ok=True)
    for file in stage.rglob("*"):
        if file.is_file() and file != index:
            target = dist / file.relative_to(stage)
            target.parent.mkdir(parents=True, exist_ok=True)
            file.replace(target)
    index.replace(dist / "index.html")


class WebBuild:
    def __init__(self, root=ROOT):
        self.folder = root / "dashboard"
        self.process = self.stage = None
        self.requested = True

    def tick(self):
        if self.process is not None:
            code = self.process.poll()
            if code is None:
                return
            self.process = None
            try:
                if code:
                    log("web", "Build failed. Previous site retained. Waiting for changes.")
                elif not self.requested:
                    publish(Path(self.stage.name), self.folder / "dist")
                    log("web", "Dashboard updated.")
                    return True
            except (OSError, ValueError) as exc:
                log("web", f"Could not publish: {exc}")
            finally:
                self.clean()
        if self.requested:
            self.requested = False
            vite = self.folder / "node_modules/vite/bin/vite.js"
            if not vite.is_file() or not shutil.which("node"):
                log("web", "Install Node.js and dashboard dependencies before building.")
                return
            try:
                self.stage = tempfile.TemporaryDirectory(dir=self.folder, prefix=".live-build-",
                                                         ignore_cleanup_errors=True)
                self.process = subprocess.Popen(
                    ["node", str(vite), "build", "--outDir", self.stage.name],
                    cwd=self.folder, creationflags=CREATE_GROUP, stdin=subprocess.DEVNULL)
            except OSError as exc:
                self.clean()
                log("web", f"Build unavailable: {exc}")

    def clean(self):
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        if self.stage is not None:
            self.stage.cleanup()
            self.stage = None


def supervise(names, stop, root=ROOT):
    services = {name: Service(name, root) for name in names}
    build = WebBuild(root) if "dashboard" in services else None
    imports = {name: dependencies(root, SCRIPTS[name]) for name in names if name != "discord"}
    previous = snapshot(root)
    changed = set()
    scan_at = apply_at = 0
    log("DCORE", "Watching local files. Ctrl+C stops all services in this window.")
    try:
        while not stop.is_set():
            now = time.monotonic()
            if now >= scan_at:
                scan_at = now + 1
                try:
                    current = snapshot(root)
                except OSError as exc:
                    log("watch", f"Will retry scan: {exc}")
                else:
                    delta = {p for p in previous.keys() | current.keys() if previous.get(p) != current.get(p)}
                    if delta:
                        changed.update(delta)
                        apply_at = now + QUIET_SECONDS
                    previous = current
            if changed and now >= apply_at:
                targets = affected(changed, imports)
                log("watch", f"{len(changed)} changes: {', '.join(sorted(targets))}")
                if build and "web" in targets:
                    build.requested = True
                for name, service in services.items():
                    if name in targets:
                        service.update({path for path in changed if name in affected([path], imports)})
                        if name in imports and not service.blocked:
                            imports[name] = dependencies(root, SCRIPTS[name])
                changed.clear()
            if stop.is_set():
                break
            for service in services.values():
                service.tick(now)
            if build:
                build.tick()
            stop.wait(0.25)
    finally:
        log("DCORE", "Stopping services...")
        for service in services.values():
            service.stop()
        if build:
            build.clean()
        while any(s.process is not None for s in services.values()):
            for service in services.values():
                service.tick(time.monotonic(), shutdown=True)
            time.sleep(0.1)


def main(args=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("services", nargs="*", help="discord dashboard telegram (default: all configured)")
    parser.add_argument("--build", action="store_true", help="Build the local site once without starting services")
    options = parser.parse_args(args)
    stop = threading.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, lambda *_: stop.set())
    with ExitStack() as stack:
        if options.build:
            if not stack.enter_context(service_lock("dashboard")):
                log("web", "Dashboard already supervised.")
                return 1
            build = WebBuild()
            try:
                while not stop.is_set() and (build.requested or build.process is not None):
                    if build.tick():
                        return 0
                    stop.wait(0.2)
                return 1
            finally:
                build.clean()
        names = set(options.services or SCRIPTS)
        if names - SCRIPTS.keys():
            parser.error("Select discord, dashboard or telegram")
        if not options.services:
            from dotenv import dotenv_values
            if not (os.getenv("TELEGRAM_BOT_TOKEN") or dotenv_values(ROOT / ".env").get("TELEGRAM_BOT_TOKEN")):
                names.discard("telegram")
        running = running_scripts()
        for name in list(names):
            if name in running or not stack.enter_context(service_lock(name)):
                log(name, "Already running. Stop the previous console before switching launchers.")
                names.remove(name)
        if not names:
            return 1
        supervise(sorted(names), stop)
    return 0


if __name__ == "__main__":
    sys.exit(main())
