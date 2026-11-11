"""Cut a 30-60 second captioned highlight from a capture_evidence.py recording.

  <project venv python> scripts/make_video.py docs/evidence/live-<stamp>

Reads <dir>/evidence.json (video_marks) and <dir>/video/*.webm, writes <dir>/highlight.mp4, highlight.srt and
highlight-transcript.txt. Segments are real recorded footage; waits (the 30 s unavailable threshold, replays) are
sped up and the caption says so. Requires ffmpeg on PATH.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

# (start mark, offset s, end mark, offset s, target seconds or None for real time, caption)
SEGMENTS = [
    ("live_start", 0.0, "live_start", 9.0, None,
     "LIVE: {symbol} from the Yahoo Finance stream → FastAPI WebSocket → chart. The header shows the source, "
     "source age, time since receipt, and upstream / browser-link / recording status."),
    ("select_start", -0.5, "inspector_open", 4.5, None,
     "Select a candle (arrow keys here; a click works too): the inspector lists the observations behind it, "
     "with source and receipt times."),
    ("dialog_open", -0.3, "dialog_closed", 0.3, 5.0,
     "One of those observations as stored in SQLite (the same row is read again by a separate command)."),
    ("outage_click", -0.5, "unavailable", 2.5, 9.0,
     "INDUCED FAILURE TEST (sped up): the Yahoo connection is cut. Reconnecting → Unavailable, while the browser "
     "link stays connected and the last chart stays visible."),
    ("replay_start", -0.3, "replay_end", 1.0, 8.0,
     "Replay of the captured interval while the feed is down: stored arrivals, original order, same candle code "
     "(sped up)."),
    ("recovered", -1.5, "recovered", 2.5, None,
     "Feed restored. The outage is recorded as a gap in the feed events."),
    ("backend_stopping", -0.3, "backend_restarted", 1.5, 4.0,
     "Backend restarted with the live feed off: the recording is still in SQLite (sped up)."),
    ("replay2_start", -0.3, "replay2_end", 1.0, 6.0,
     "Replayed again after the restart: the same candle values, matching SQLite (sped up)."),
]
END_CARD = ("Design decision: Yahoo sends a running daily volume total, so minute volume = total at the minute's last "
            "update minus the total before it. When that cannot be determined, volume is shown as unknown - never "
            "as zero.")
END_SECONDS = 5.0
FONT = "C\\:/Windows/Fonts/segoeui.ttf"
W, H = 1280, 800


def wrap(text: str, width: int = 78) -> str:
    return "\n".join(textwrap.wrap(text, width))


def srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3_600_000:02}:{ms // 60_000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def main(folder: str) -> int:
    out = Path(folder).resolve()
    ev = json.loads((out / "evidence.json").read_text(encoding="utf-8"))
    marks = ev.get("video_marks") or {}
    videos = sorted((out / "video").glob("*.webm"))
    if not videos or not marks:
        print("need video/*.webm and video_marks in evidence.json")
        return 1
    if not shutil.which("ffmpeg"):
        print("ffmpeg not found on PATH")
        return 1
    symbol = ev.get("symbol", "")
    parts, cues, t_out = [], [], 0.0
    for i, (m0, o0, m1, o1, target, caption) in enumerate(SEGMENTS):
        if m0 not in marks or m1 not in marks:
            print(f"skipping segment {i}: missing mark {m0 if m0 not in marks else m1}")
            continue
        s0, s1 = max(0.0, marks[m0] + o0), marks[m1] + o1
        dur = max(0.5, s1 - s0)
        speed = max(1.0, dur / target) if target else 1.0
        out_len = dur / speed
        # LF only: drawtext renders a CR (Windows text mode) as an extra blank line
        (out / f"cap{i}.txt").write_bytes(wrap(caption.format(symbol=symbol)).encode("utf-8"))
        parts.append((f"[0:v]trim=start={s0:.2f}:end={s1:.2f},setpts=(PTS-STARTPTS)/{speed:.3f},fps=30,"
                      f"scale={W}:{H},drawtext=fontfile='{FONT}':textfile=cap{i}.txt:fontsize=24:fontcolor=white:"
                      f"line_spacing=4:box=1:boxcolor=black@0.72:boxborderw=14:x=(w-text_w)/2:y=h-text_h-30"
                      f"[v{i}]", f"[v{i}]"))
        cues.append((t_out, t_out + out_len, caption.format(symbol=symbol)))
        t_out += out_len
    (out / "capend.txt").write_bytes(wrap(END_CARD, 64).encode("utf-8"))
    parts.append((f"color=c=0x15181d:s={W}x{H}:d={END_SECONDS}:r=30,drawtext=fontfile='{FONT}':textfile=capend.txt:"
                  f"fontsize=30:fontcolor=white:line_spacing=8:x=(w-text_w)/2:y=(h-text_h)/2[vend]", "[vend]"))
    cues.append((t_out, t_out + END_SECONDS, END_CARD))
    graph = ";".join(p[0] for p in parts) + ";" + "".join(p[1] for p in parts) + \
        f"concat=n={len(parts)}:v=1:a=0[outv]"
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(videos[0]), "-filter_complex", graph, "-map", "[outv]",
           "-c:v", "libx264", "-preset", "medium", "-crf", "23", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
           "highlight.mp4"]
    subprocess.run(cmd, cwd=out, check=True)
    total = t_out + END_SECONDS
    with open(out / "highlight.srt", "w", encoding="utf-8") as f:
        for n, (a, b, text) in enumerate(cues, start=1):
            f.write(f"{n}\n{srt_time(a)} --> {srt_time(b)}\n{text}\n\n")
    (out / "highlight-transcript.txt").write_text(
        "\n".join(f"[{a:5.1f}-{b:5.1f} s] {text}" for a, b, text in cues), encoding="utf-8")
    for p in out.glob("cap*.txt"):
        p.unlink()
    print(f"highlight.mp4: {total:.1f} s, {len(cues)} captioned parts")
    return 0 if 30 <= total <= 60 else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "."))
