"""Code revision fingerprint for evidence.

Until the student reviews and commits the work, evidence cannot cite a Git commit.
This script hashes every source file (backend app, tests, requirements, frontend
source and config, scripts) into one digest that evidence notes record as the
"code revision". After a commit, ``--check`` proves the committed files are the
ones that produced the evidence.

  python scripts/source_manifest.py                 print the digest
  python scripts/source_manifest.py --write FILE    save the per-file manifest
  python scripts/source_manifest.py --check FILE    verify the working tree still matches FILE
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INCLUDE = [
    "backend/app/**/*.py", "backend/app/**/*.sql", "backend/tests/**/*.py", "backend/tests/fixtures/*.json",
    "backend/data/*.csv", "backend/requirements*.txt", "backend/pytest.ini",
    "frontend/src/**/*.vue", "frontend/src/**/*.js", "frontend/src/**/*.css", "frontend/index.html",
    "frontend/package.json", "frontend/package-lock.json", "frontend/vite.config.js", "scripts/*.py",
]


def files() -> list[Path]:
    out = set()
    for pattern in INCLUDE:
        out.update(p for p in ROOT.glob(pattern) if p.is_file() and "__pycache__" not in p.parts)
    return sorted(out)


def digest_of(entries: dict[str, str]) -> str:
    text = "".join(f"{k}\t{v}\n" for k, v in sorted(entries.items()))
    return hashlib.sha256(text.encode()).hexdigest()


def manifest() -> dict:
    entries = {}
    for p in files():
        data = p.read_bytes().replace(b"\r\n", b"\n")  # line-ending neutral (Windows checkout vs. Git)
        entries[p.relative_to(ROOT).as_posix()] = hashlib.sha256(data).hexdigest()
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        head = None
    return {"created_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "git_head": head, "file_count": len(entries), "digest": digest_of(entries), "files": entries}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write")
    ap.add_argument("--check")
    args = ap.parse_args()
    m = manifest()
    if args.check:
        saved = json.loads(Path(args.check).read_text(encoding="utf-8"))
        changed = sorted(k for k in set(saved["files"]) | set(m["files"]) if saved["files"].get(k) != m["files"].get(k))
        print(json.dumps({"saved_digest": saved["digest"], "current_digest": m["digest"],
                          "match": not changed, "changed_files": changed}, indent=2))
        return 0 if not changed else 1
    if args.write:
        Path(args.write).write_text(json.dumps(m, indent=2), encoding="utf-8")
    print(f"{m['digest']}  ({m['file_count']} files, git HEAD: {m['git_head'] or 'no commit yet'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
