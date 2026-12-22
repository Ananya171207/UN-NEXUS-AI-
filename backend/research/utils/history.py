"""Validation of conversation history. Client-supplied history is untrusted:
it is size-limited, cleaned, and any turn that looks like an injection attempt is dropped."""
from __future__ import annotations

from .text import clean_untrusted, looks_like_injection, truncate

MAX_TURN_CHARS = 1500


def sanitize_history(turns: list[dict], max_turns: int) -> list[dict]:
    """turns: [{"role": "user"|"assistant", "text": str}] -> cleaned list of at most max_turns*2 items."""
    cleaned: list[dict] = []
    for turn in turns:
        role = turn.get("role")
        text = turn.get("text")
        if role not in ("user", "assistant") or not isinstance(text, str):
            continue
        text = clean_untrusted(text)
        if not text or looks_like_injection(text):
            continue
        cleaned.append({"role": role, "text": truncate(text, MAX_TURN_CHARS)})
    return cleaned[-(max_turns * 2):]
