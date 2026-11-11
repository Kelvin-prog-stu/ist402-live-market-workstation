"""Start the backend (FastAPI on 127.0.0.1:8000) and the Vite dev server (127.0.0.1:5173) together.

  <project venv python> scripts/dev.py [--live 0|1] [--db PATH]

Ctrl+C stops both. Only the two process trees started here are stopped.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def stop(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":  # npm.cmd starts node children; end the whole tree this script started
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--live", default=os.environ.get("LMW_LIVE", "1"))
    ap.add_argument("--db", default=os.environ.get("LMW_DB_PATH", ""))
    args = ap.parse_args()
    env = dict(os.environ, LMW_LIVE=args.live)
    if args.db:
        env["LMW_DB_PATH"] = args.db
    npm = "npm.cmd" if os.name == "nt" else "npm"
    if not (ROOT / "frontend" / "node_modules").exists():
        print("frontend/node_modules is missing: run `npm ci` in frontend/ first")
        return 1
    backend = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1",
                                "--port", "8000"], cwd=ROOT / "backend", env=env)
    frontend = subprocess.Popen([npm, "run", "dev"], cwd=ROOT / "frontend", env=env)
    print("\nBackend  http://127.0.0.1:8000/api/health\nDashboard http://127.0.0.1:5173  (Ctrl+C stops both)\n")
    try:
        while backend.poll() is None and frontend.poll() is None:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stop(frontend)
        stop(backend)
    return 0


if __name__ == "__main__":
    sys.exit(main())
