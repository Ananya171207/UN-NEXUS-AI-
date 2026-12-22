"""Plain data structures for retrieved evidence (no third-party dependencies)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass
class RetrievedSource:
    id: str                      # "S1", "S2", ... the ONLY identifiers the model may cite
    url: str
    title: str
    organisation: str
    category: str                # un_system | international_org | other
    published_date: str | None   # ISO date, month or year; None when the page does not state one
    date_kind: str | None        # published | modified | page_date
    retrieval: str               # full_text | snippet_only
    passages: list[str]
    retrieved_at: str

    @property
    def evidence_text(self) -> str:
        return "\n".join(self.passages)


@dataclass
class FailedSource:
    url: str
    title: str
    reason: str
