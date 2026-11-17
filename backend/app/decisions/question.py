"""The decision definition sent with every chart capture (In-class Activity 3).

This is the one place to edit what the model is asked. The labels match the activity's diagram:

  A  QUESTION["instructions"]       shared rules (which candles to inspect, when to choose wait)
  B  QUESTION["choices"]            each returned value and the condition for selecting it
  C  add an entry to CHOICES        e.g. hold / exit; also update the instructions, the position
                                    context sent in input_json, and the dashboard labels and markers

The model sees only the chart image plus the context and limitations below. No array of candle
prices or volumes is sent. The answer is a model interpretation of a picture; it places no trade.
"""

from __future__ import annotations

QUESTION_NAME = "chart_signal"

# A - shared decision rules
INSTRUCTIONS = (
    "For this hypothetical chart-reading exercise, inspect the last two completed visible candles "
    "in the chart image. Exclude a candle that is still forming: it is drawn with a translucent body "
    "and labelled 'forming'. Use the chart and the supplied context to identify completed intervals. "
    "Choose wait if two completed candles cannot be identified, the evidence is unclear or "
    "insufficient, or the supplied context marks the data as stale. Otherwise apply the choice "
    "descriptions. The chart is a limited snapshot."
)

# B - available choices (value = the label returned; description = when to select it)
CHOICES = (
    {"value": "long", "description": "Both completed candles close above their own open."},
    {"value": "short", "description": "Both completed candles close below their own open."},
    {"value": "wait", "description": "Neither directional condition holds, either close equals its open, "
                                     "or the evidence is insufficient, unclear, or stale."},
)
ALLOWED_VALUES = tuple(c["value"] for c in CHOICES)

QUESTION = {
    "type": "choice",
    "name": QUESTION_NAME,
    "instructions": INSTRUCTIONS,
    "choices": [dict(c) for c in CHOICES],
}

TASK_TEXT = (
    "This image is a candlestick chart captured from a local practice workstation. Green candles "
    "closed above their own open and red candles closed below it. The lower pane shows volume when "
    "it is known. Evaluate the question using only the image and the context that follows."
)


def limitations_text(volume_semantics: str | None, view_mode: str) -> str:
    """Chart limitations sent as input_text, built from what the backend knows about the data."""
    parts = ["Candles are aggregated locally from sampled Yahoo Finance price updates, not exchange tick data; "
             "quote coverage within an interval can be partial."]
    if view_mode == "sample":
        parts = ["This is a synthetic practice chart, not market data."]
    elif volume_semantics == "cumulative_session":
        parts.append("Volume is derived from a running daily total; it may be delayed, revised or unknown "
                     "(unknown volume is drawn as no bar, not a zero bar).")
    else:
        parts.append("Volume is unavailable for this instrument's chart (no verified per-interval volume).")
    if view_mode == "replay":
        parts.append("The chart shows a replay of recorded data, not the live market.")
    return " ".join(parts)
