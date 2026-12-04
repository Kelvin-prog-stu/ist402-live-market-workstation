"""Scripted model provider for tests, the SmokeTest and offline demos (MOCKED, never a live observation).

Enabled only with LMW_FAKE_MODEL=1 together with the synthetic test feed (LMW_TEST_FEED=1, live feed off). Each call
pops the next scripted reply; a reply is a dict of answers by question name, e.g. {"action": "buy",
"verdict": "accept", "crossover": "up", "evidence": "sufficient"}, or {"fail": "timeout" | "provider_error"}, or
{"raw": <response dict>} for a malformed answer. Questions without a scripted answer are omitted from the response
(a missing answer). With no script left the default answers below are used. Every request is recorded with a
decoded check of its image so a test can verify, at the model boundary, which pixels and snapshot were sent.
"""

from __future__ import annotations

import base64
import hashlib
import struct
import threading

from ..decisions.provider import ProviderFailure

DEFAULT = {"action": "wait", "verdict": "accept", "crossover": "none", "evidence": "sufficient", "chart_signal": "wait"}
MAX_LOG = 200


def _image_info(url: str) -> dict:
    head = "data:image/png;base64,"
    if not url.startswith(head):
        return {"decodable": False, "reason": "not a PNG data URL"}
    try:
        png = base64.b64decode(url[len(head):], validate=True)
    except Exception:
        return {"decodable": False, "reason": "bad base64"}
    if not png.startswith(b"\x89PNG\r\n\x1a\n") or png[12:16] != b"IHDR":
        return {"decodable": False, "reason": "not a PNG"}
    w, h = struct.unpack(">II", png[16:24])
    return {"decodable": True, "sha256": hashlib.sha256(png).hexdigest(), "width": w, "height": h, "bytes": len(png)}


def summarize_request(body: dict) -> dict:
    """What reached the model boundary: question names, image facts, the JSON data (images replaced)."""
    images, data = [], []
    for msg in body.get("input", []):
        for part in msg.get("content", []) if isinstance(msg.get("content"), list) else []:
            if part.get("type") == "input_image":
                images.append(_image_info(part.get("image_url", "")))
            elif part.get("type") == "input_json":
                data.append(part.get("data"))
    return {"model": body.get("model"), "questions": [q.get("name") for q in body.get("questions", [])],
            "images": images, "json": data}


class ScriptedDecisions:
    name = "scripted-test-double"

    def __init__(self):
        self._lock = threading.Lock()
        self.script: list[dict] = []
        self.requests: list[dict] = []

    def configured(self) -> bool:
        return True

    def push(self, replies: list[dict]) -> None:
        with self._lock:
            self.script.extend(replies)

    def reset(self) -> None:
        with self._lock:
            self.script.clear()
            self.requests.clear()

    def create(self, body: dict, timeout_s: float) -> dict:
        with self._lock:
            reply = self.script.pop(0) if self.script else dict(DEFAULT)
            self.requests.append(summarize_request(body))
            del self.requests[:-MAX_LOG]
        if "fail" in reply:
            status = reply["fail"]
            raise ProviderFailure(status, {"timeout": f"no response within {timeout_s:g} s (scripted)"}
                                  .get(status, "scripted provider failure (HTTP 503)"))
        if "raw" in reply:
            return reply["raw"]
        answers = []
        for q in body.get("questions", []):
            name = q.get("name")
            if name not in reply:
                continue
            choice = reply[name]
            values = [c["value"] for c in q.get("choices", [])]
            others = [v for v in values if v != choice]
            probs = [{"value": choice, "probability": 0.8}] + [
                {"value": v, "probability": round(0.2 / max(len(others), 1), 4)} for v in others]
            answers.append({"type": "choice", "name": name, "choice": choice, "probabilities": probs, "confidence": 0.8})
        return {"model": "scripted-test-double", "answers": answers, "usage": None}
