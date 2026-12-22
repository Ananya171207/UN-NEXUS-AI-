"""Server-side conversation memory (in-process, bounded, expiring).

Follow-up questions use the history stored here whenever the client presents a known
conversation_id, so a client cannot rewrite what the assistant "said" earlier."""
from __future__ import annotations

import time
import uuid
from collections import OrderedDict
from collections.abc import Callable


class ConversationStore:
    def __init__(self, ttl_seconds: float, max_conversations: int, max_turns: int, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl = ttl_seconds
        self._max = max_conversations
        self._max_items = max_turns * 2
        self._clock = clock
        self._data: OrderedDict[str, tuple[float, list[dict]]] = OrderedDict()

    def _expire(self) -> None:
        now = self._clock()
        for key in [k for k, (ts, _) in self._data.items() if now - ts > self._ttl]:
            del self._data[key]

    def get(self, conversation_id: str | None) -> list[dict] | None:
        if not conversation_id:
            return None
        self._expire()
        entry = self._data.get(conversation_id)
        if entry is None:
            return None
        return [dict(t) for t in entry[1]]

    def save(self, conversation_id: str | None, base_history: list[dict], question: str, answer_summary: str) -> str:
        """Append one exchange. Unknown or missing ids get a NEW server-generated id (ids are never client-chosen)."""
        self._expire()
        if conversation_id and conversation_id in self._data:
            history = self._data[conversation_id][1]
            key = conversation_id
        else:
            history = [dict(t) for t in base_history]
            key = uuid.uuid4().hex
        history = (history + [{"role": "user", "text": question}, {"role": "assistant", "text": answer_summary}])[-self._max_items:]
        self._data[key] = (self._clock(), history)
        self._data.move_to_end(key)
        while len(self._data) > self._max:
            self._data.popitem(last=False)
        return key

    def __len__(self) -> int:
        return len(self._data)
