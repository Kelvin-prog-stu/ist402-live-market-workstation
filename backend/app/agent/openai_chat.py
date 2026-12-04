"""OpenAI Responses API behind the tool-loop interface the agents already use (Part 4.3).

``run_turn`` (agent/babybot.py) and the watchlist agents call ``client.messages.create(model, max_tokens, system,
tools, messages, timeout)`` and read ``content`` blocks (text / tool_use) and ``stop_reason``. This adapter makes the
same call shape run on OpenAI ``POST /v1/responses`` so the chat agent and the watchlist agents use the same
OPENAI_API_KEY as the Decision API and voice. Conversation history stays in our own message list (store=False).

Mapping: system -> instructions; user text -> input message; assistant text -> assistant message; tool_use ->
function_call (call_id, name, JSON arguments); tool_result -> function_call_output; tools -> function tools.
"""

from __future__ import annotations

import json


def to_input(messages: list) -> list:
    items: list = []
    for m in messages:
        content = m["content"] if isinstance(m["content"], list) else [{"type": "text", "text": m["content"]}]
        for b in content:
            t = b.get("type")
            if t == "text":
                items.append({"role": m["role"], "content": b["text"]})
            elif t == "tool_use":
                items.append({"type": "function_call", "call_id": b["id"], "name": b["name"],
                              "arguments": json.dumps(b.get("input") or {})})
            elif t == "tool_result":
                out = b.get("content")
                items.append({"type": "function_call_output", "call_id": b["tool_use_id"],
                              "output": out if isinstance(out, str) else json.dumps(out)})
    return items


def to_tools(tools: list) -> list:
    return [{"type": "function", "name": t["name"], "description": t.get("description", ""),
             "parameters": t.get("input_schema") or {"type": "object", "properties": {}}} for t in tools]


def from_response(resp: dict) -> dict:
    content: list = []
    for item in resp.get("output") or []:
        if item.get("type") == "message":
            for part in item.get("content") or []:
                if part.get("type") == "output_text" and part.get("text"):
                    content.append({"type": "text", "text": part["text"]})
                elif part.get("type") == "refusal":
                    content.append({"type": "text", "text": "(refused) " + part.get("refusal", "")})
        elif item.get("type") == "function_call":
            try:
                args = json.loads(item.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {"_invalid_arguments": item.get("arguments")}
            content.append({"type": "tool_use", "id": item["call_id"], "name": item["name"], "input": args})
    usage = resp.get("usage") or {}
    return {"content": content, "model": resp.get("model"),
            "stop_reason": "tool_use" if any(b["type"] == "tool_use" for b in content) else "end_turn",
            "usage": {"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens")}}


class _Messages:
    def __init__(self, client):
        self._client = client

    def create(self, *, model: str, max_tokens: int, system: str, tools: list, messages: list, timeout: float):
        kwargs = {"model": model, "instructions": system, "input": to_input(messages), "max_output_tokens": max_tokens,
                  "store": False, "timeout": timeout}
        if tools:
            kwargs["tools"] = to_tools(tools)
        resp = self._client.responses.create(**kwargs)
        return from_response(resp.model_dump(mode="json"))


class OpenAIChatClient:
    """``client.messages.create(...)`` on top of OpenAI Responses."""

    def __init__(self, client=None):
        if client is None:
            import openai

            client = openai.OpenAI(max_retries=1)
        self.messages = _Messages(client)
