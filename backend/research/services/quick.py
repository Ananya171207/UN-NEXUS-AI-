"""Fast local replies and conservative routing for short, timeless questions."""
from __future__ import annotations

import json
import re
from functools import lru_cache

from ..config import BACKEND_DIR

_GREETING = re.compile(
    r"(?:hi+|hey+|hello+|yo+|hii+|sup|namaste|good (?:morning|afternoon|evening))"
    r"(?: (?:there|nexus|un nexus(?: ai)?|bro|bhai|everyone|ai))?"
)
_WEB = re.compile(
    r"\b(?:latest|recent|now|current\w*|today|yesterday|news|new|updates?|data|statistics?|report\w*|"
    r"research|citations?|sources?|evidence|progress|compare\w*|price\w*|rates?|trends?|rank\w*|"
    r"global|policy|initiatives?|president|minister|elections?|internet|search|online|"
    r"how many|how much|(?:19|20)\d\d|gdp|sdgs?|un|united nations|world bank|climate|development|"
    r"these|this|those|that|they|it|their|its)\b"
)

@lru_cache(maxsize=1)
def _capitals() -> dict[str, str]:
    try:
        rows = json.loads((BACKEND_DIR / "app/data/countries_snapshot.json").read_text(encoding="utf-8"))
        return {row["name"].casefold(): row["capital"] for row in rows if row.get("capital")}
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        return {}


def local_reply(question: str) -> str | None:
    q = re.sub(r"[^\w\s'-]+", " ", question.casefold())
    q = " ".join(q.split())
    if _GREETING.fullmatch(q) or question.strip() in {"👋", "👋🏻", "👋🏽"}:
        return "Hi! What would you like to explore today?"
    if q in {"thanks", "thank you", "thank you so much", "thanks bro", "thx"}:
        return "You're welcome!"
    if q in {"how are you", "how are you doing", "hello how are you", "hi how are you"}:
        return "I'm ready to help. What would you like to know?"
    if q in {"who are you", "what is un nexus", "what is un nexus ai", "what can you do", "help"}:
        return "I'm UN NEXUS AI. I can explain concepts, help you explore countries and SDGs, or research a question with sources when web research is configured."
    if q in {"what is ai", "what is artificial intelligence", "define ai", "explain ai"}:
        return "Artificial intelligence (AI) lets computers do tasks such as recognising speech, finding patterns and answering questions."
    if q in {"what is the un", "what is un", "what is the united nations", "what does un stand for"}:
        return "The United Nations (UN) is an international organisation where countries work together on peace, human rights and development."
    if q in {"what are the sdgs", "what are sdgs", "what is sdg", "what is an sdg", "what are the sustainable development goals", "what does sdg stand for", "how many sdgs are there"}:
        return "The 17 Sustainable Development Goals (SDGs) are shared goals for 2030, including ending poverty, improving health and protecting the planet."
    m = re.fullmatch(r"(?:(?:what is|what's|tell me) )?(?:the )?capital of (?:the )?([\w '\-]+)", q)
    if m:
        return _capitals().get(m.group(1))
    return None


def simple_question(question: str) -> bool:
    q = question.casefold().strip().rstrip(".!?")
    if len(q.split()) > 10 or _WEB.search(q) or re.search(r"[?;:]", q):
        return False
    return bool(re.fullmatch(r"(?:what (?:is|are)|what's|define|explain|how does|how do|who was|what does|give me a definition of) .+", q))
