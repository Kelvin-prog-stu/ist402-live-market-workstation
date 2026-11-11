"""Fill report.md's {REPO}, {COMMIT} and {VIDEO} placeholders so every link points at the submitted commit.

  python scripts/finalize_report.py --repo https://github.com/<owner>/<repo> --commit <sha> --video <url>

Run it after the submitted commit is pushed; upload the resulting report.md to Canvas (it is not re-committed
automatically). Refuses to run if a value is missing or looks wrong.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REPORT = Path(__file__).resolve().parents[1] / "report.md"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--commit", required=True)
    ap.add_argument("--video", required=True)
    ap.add_argument("--out", default=str(REPORT))
    a = ap.parse_args()
    if not re.fullmatch(r"https://github\.com/[\w.-]+/[\w.-]+", a.repo.rstrip("/")):
        print("--repo must look like https://github.com/<owner>/<repo>")
        return 2
    if not re.fullmatch(r"[0-9a-f]{7,40}", a.commit):
        print("--commit must be a commit hash")
        return 2
    if not a.video.startswith("https://"):
        print("--video must be an https link the instructor can open")
        return 2
    text = REPORT.read_text(encoding="utf-8")
    missing = [t for t in ("{REPO}", "{COMMIT}", "{VIDEO}") if t not in text]
    if missing:
        print(f"report.md no longer contains {missing}; it was probably finalized already")
        return 1
    text = text.replace("{REPO}", a.repo.rstrip("/")).replace("{COMMIT}", a.commit).replace("{VIDEO}", a.video)
    Path(a.out).write_text(text, encoding="utf-8")
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
