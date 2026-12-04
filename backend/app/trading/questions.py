"""What the two model roles are asked (course prompts 10, 10A and 11). Edit the questions here only.

Analyst  (one POST /v1/decisions call): ``action``; with a chart image also ``crossover`` and ``evidence``.
Reviewer (a second, separate call):     ``verdict`` about the analyst's actual answer.

Both roles receive the same frozen snapshot (and the same image when there is one). Neither can place an order:
the application checks every answer in Python (app/trading/checks.py) before the bot may act.
"""

from __future__ import annotations

ACTIONS = ("buy", "sell", "hold", "wait", "close")
CROSSOVER_ANSWERS = ("up", "down", "none", "unreadable")
EVIDENCE_ANSWERS = ("sufficient", "insufficient")
VERDICTS = ("accept", "reject_insufficient_cash", "reject_no_position", "reject_unsupported_signal",
            "reject_unclear_evidence")

ANALYST_TASK = (
    "You are the ANALYST for a long-only practice paper-trading simulation in a class project. No real money is "
    "involved and nothing you answer is executed directly: the application checks it first. The strategy is a "
    "simple-moving-average (SMA) crossover on completed candles. The JSON part is a frozen snapshot taken when the "
    "selected candle closed: symbol, interval, the candle, the two SMA values, whether the short SMA is above or "
    "below the long SMA, the crossover at that candle, recent completed candles, simulated cash, the open position "
    "and the configured order sizes. Use only this snapshot and, if attached, the chart image of the same candles."
)

ACTION_QUESTION = {
    "type": "choice",
    "name": "action",
    "instructions": (
        "Which action fits this paper position and the strategy rules at the selected candle? New buys need the short "
        "SMA above the long SMA (an upward crossover at this candle is the clearest case) and enough cash for the "
        "configured buy size at the candle's close. Sell and close need an open position. Choose wait when flat "
        "without a supported buy, and hold when a position is open and nothing supports reducing it."
    ),
    "choices": [
        {"value": "buy", "description": "Add the configured number of shares: the short SMA is above the long SMA and "
                                        "cash covers the buy at the close."},
        {"value": "sell", "description": "Reduce an open position by the configured sell size without exiting it."},
        {"value": "hold", "description": "Keep an open position unchanged."},
        {"value": "wait", "description": "Stay flat (no position): no supported buy signal, or the evidence is "
                                         "unclear or insufficient."},
        {"value": "close", "description": "Exit the entire open position, e.g. after the short SMA crossed below the "
                                          "long SMA."},
    ],
}

CROSSOVER_QUESTION = {
    "type": "choice",
    "name": "crossover",
    "instructions": (
        "Look at the chart image. The selected candle is the last candle on the right, marked with a white arrow "
        "labelled 'cutoff'; nothing after it is shown. The ORANGE line is the short SMA and the BLUE line is the long "
        "SMA (the snapshot gives their windows). At the cutoff candle, is a crossover visible?"
    ),
    "choices": [
        {"value": "up", "description": "The short SMA crosses from below to above the long SMA at the selected candle."},
        {"value": "down", "description": "The short SMA crosses from above to below the long SMA at the selected candle."},
        {"value": "none", "description": "The lines do not cross at the selected candle."},
        {"value": "unreadable", "description": "The lines, the cutoff or the candle cannot be identified in the image."},
    ],
}

EVIDENCE_QUESTION = {
    "type": "choice",
    "name": "evidence",
    "instructions": "Is the visible chart sufficient to assess the SMA signal at the cutoff candle?",
    "choices": [
        {"value": "sufficient", "description": "Candles, both SMA lines and the cutoff candle are clearly visible."},
        {"value": "insufficient", "description": "Something needed is missing, cut off, too small or unclear."},
    ],
}

REVIEWER_TASK = (
    "You are the REVIEWER for a long-only practice paper-trading simulation (class project, no real money). A "
    "separate analyst has proposed an action for the frozen snapshot in the JSON part. The JSON also contains the "
    "analyst's actual answers and facts the backend computed from the same snapshot (cost of the configured buy at "
    "the close, cash, shares held, SMA side and crossover). Review the analyst's proposal against the snapshot only."
)

VERDICT_QUESTION = {
    "type": "choice",
    "name": "verdict",
    "instructions": (
        "Should the analyst's proposed action be accepted for the simulation? Accept only when it is consistent with "
        "the snapshot and the strategy rules; otherwise choose the main reason to reject it."
    ),
    "choices": [
        {"value": "accept", "description": "The proposal is consistent with the snapshot, the account and the rules."},
        {"value": "reject_insufficient_cash", "description": "A buy whose cost at the close exceeds the simulated cash."},
        {"value": "reject_no_position", "description": "A sell, close or hold without enough shares in the position."},
        {"value": "reject_unsupported_signal", "description": "The SMA data does not support the action (e.g. a buy "
                                                              "while the short SMA is below the long SMA)."},
        {"value": "reject_unclear_evidence", "description": "The snapshot or chart is too incomplete or unclear to judge."},
    ],
}


def analyst_questions(with_image: bool) -> list[dict]:
    return [ACTION_QUESTION, CROSSOVER_QUESTION, EVIDENCE_QUESTION] if with_image else [ACTION_QUESTION]
