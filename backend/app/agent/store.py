"""BabyBot conversation history, kept in backend RAM and separated by conversation ID (In-class Activity 4).

The store is global to the running backend process; each conversation has its own history. A backend restart
clears it, and the dashboard's New chat (or a page reload) starts a new conversation ID. SQLite keeps the
market data and every decision row; it does not keep chat messages.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field

MAX_CONVERSATIONS = 100  # oldest conversations are dropped beyond this (RAM bound)


@dataclass
class Conversation:
    conversation_id: str
    messages: list = field(default_factory=list)      # Claude message list: user, assistant, tool results
    assessments: list = field(default_factory=list)   # summaries of assess_chart results, oldest first
    created_at: float = field(default_factory=time.time)
    busy: bool = False


class ConversationStore:
    def __init__(self, max_conversations: int = MAX_CONVERSATIONS):
        self._items: OrderedDict[str, Conversation] = OrderedDict()
        self._lock = threading.Lock()
        self._max = max_conversations

    def acquire(self, conversation_id: str) -> Conversation | None:
        """Get (or create) a conversation and mark it busy; None if a request for it is already running."""
        with self._lock:
            conv = self._items.get(conversation_id)
            if conv is None:
                conv = Conversation(conversation_id)
                self._items[conversation_id] = conv
                while len(self._items) > self._max:
                    self._items.popitem(last=False)
            if conv.busy:
                return None
            conv.busy = True
            self._items.move_to_end(conversation_id)
            return conv

    def release(self, conv: Conversation, *, messages: list | None = None, assessments: list | None = None) -> None:
        """Finish a request; the history is replaced only when the exchange completed."""
        with self._lock:
            if messages is not None:
                conv.messages = messages
            if assessments is not None:
                conv.assessments = assessments
            conv.busy = False

    def get(self, conversation_id: str) -> Conversation | None:
        with self._lock:
            return self._items.get(conversation_id)

    def __len__(self) -> int:
        with self._lock:
            return len(self._items)
