"""Start/stop helpers shared by the smoke test and the evidence capture script.

Only processes started here are stopped here.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
PYTHON = sys.executable


def utf8_output() -> None:
    """Write stdout/stderr as UTF-8. Dashboard text contains characters such as "●" that the Windows code page
    (cp1252) cannot encode when output goes to a file or pipe; without this a capture stops midway."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get_json(url: str, timeout: float = 5.0):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return json.loads(r.read())


def post_json(url: str, body: dict, timeout: float = 10.0):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


def wait_http(url: str, timeout: float = 30.0) -> None:
    end = time.time() + timeout
    last = None
    while time.time() < end:
        try:
            get_json(url, timeout=2)
            return
        except Exception as exc:  # not up yet
            last = exc
            time.sleep(0.3)
    raise RuntimeError(f"{url} did not respond within {timeout} s ({last})")


def ensure_frontend_built() -> None:
    """Build the dashboard when the build is missing or older than any frontend source file."""
    built = FRONTEND / "dist" / "index.html"
    sources = [p for p in (FRONTEND / "src").rglob("*") if p.is_file()]
    sources += [FRONTEND / "index.html", FRONTEND / "vite.config.js", FRONTEND / "package-lock.json"]
    newest = max(p.stat().st_mtime for p in sources if p.exists())
    if built.exists() and built.stat().st_mtime >= newest:
        return
    npm = "npm.cmd" if os.name == "nt" else "npm"
    subprocess.run([npm, "run", "build"], cwd=FRONTEND, check=True)


class Backend:
    """uvicorn serving the API, the WebSocket and the built frontend on one port."""

    def __init__(self, db_path: Path, port: int, *, live: bool, symbols: str = "AAPL", log_path: Path | None = None,
                 extra_env: dict | None = None):
        self.db_path, self.port, self.live, self.symbols = db_path, port, live, symbols
        self.log_path = log_path
        self.extra_env = extra_env or {}
        self.proc: subprocess.Popen | None = None
        self.base = f"http://127.0.0.1:{port}"

    def start(self) -> "Backend":
        env = dict(os.environ)
        env.update({
            "LMW_DB_PATH": str(self.db_path),
            "LMW_LIVE": "1" if self.live else "0",
            "LMW_SYMBOLS": self.symbols,
            "LMW_ALLOWED_ORIGINS": f"http://127.0.0.1:{self.port},http://localhost:{self.port}",
            "LMW_LIVE_MEMORY_DAYS": "36500",
            "PYTHONUNBUFFERED": "1",
        })
        env.update(self.extra_env)
        out = open(self.log_path, "a", encoding="utf-8") if self.log_path else subprocess.DEVNULL
        # Own process group so it can be asked to shut down gracefully (CTRL+BREAK on Windows, SIGINT elsewhere).
        flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
        self.proc = subprocess.Popen(
            [PYTHON, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=BACKEND, env=env, stdout=out, stderr=subprocess.STDOUT, creationflags=flags)
        wait_http(self.base + "/api/health")
        return self

    def stop(self) -> None:
        """Graceful stop: uvicorn runs its shutdown, so the collector closes its connection and recording."""
        if self.proc and self.proc.poll() is None:
            import signal

            self.proc.send_signal(signal.CTRL_BREAK_EVENT if os.name == "nt" else signal.SIGINT)
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.proc.kill()  # last resort; the next start reconciles anything left open
        self.proc = None


def cli(*args: str, db_path: Path) -> str:
    """Run the backend CLI in a separate process (independent of the running server)."""
    res = subprocess.run([PYTHON, "-m", "app.cli", "--db", str(db_path), *args], cwd=BACKEND,
                         capture_output=True, text=True, check=True)
    return res.stdout
