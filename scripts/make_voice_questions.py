"""Synthesize the two course voice questions (prompt 13) into one WAV for the demo's fake microphone.

  <project venv python> scripts/make_voice_questions.py

Chromium/Edge can use a WAV file as the microphone (--use-file-for-fake-audio-capture), so the recorded demo can show a
real GPT-Live session without a person speaking. The questions are SYNTHESIZED speech (OpenAI TTS); this is labelled in
the video and in docs/verification.md. The student's own live-microphone check is recorded separately.
Writes docs/evidence/voice/questions.wav: 5 s of silence, question 1, a pause for the answer, question 2, a long pause.
"""

from __future__ import annotations

import io
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUESTIONS = ("What did the agents decide for this symbol?", "What happened to the paper account?")
LEAD_S = 5.0  # silence first, so the question starts after the session has started
PAUSES_S = (14.0, 40.0)


def main() -> int:
    from dotenv import load_dotenv
    import openai

    load_dotenv(ROOT / ".env")
    client = openai.OpenAI(max_retries=0)
    frames, params = [], None
    lead = None
    for text, pause in zip(QUESTIONS, PAUSES_S):
        audio = client.audio.speech.create(model="gpt-4o-mini-tts", voice="alloy", input=text, response_format="wav")
        with wave.open(io.BytesIO(audio.read()), "rb") as w:
            p = w.getparams()
            data = w.readframes(w.getnframes())
        if p.nframes == 0 or not data:  # streamed WAV headers may report 0 frames; fall back to the byte count
            data = data or b""
        params = params or p
        if lead is None:
            lead = bytes(int(LEAD_S * p.framerate) * p.sampwidth * p.nchannels)
            frames.append(lead)
        frames.append(data)
        frames.append(b"\x00" * int(pause * p.framerate) * p.sampwidth * p.nchannels)
    out = ROOT / "docs" / "evidence" / "voice" / "questions.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(params.nchannels)
        w.setsampwidth(params.sampwidth)
        w.setframerate(params.framerate)
        w.writeframes(b"".join(frames))
    print(f"wrote {out} ({sum(len(f) for f in frames) / (params.framerate * params.sampwidth):.1f} s, "
          f"{params.framerate} Hz) - SYNTHESIZED questions: {QUESTIONS}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
