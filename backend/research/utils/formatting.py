"""Builds the plain-text `answer` field from already-validated structured output."""
from __future__ import annotations

_CLAIM_LABEL = {"fact": "Reported", "estimate": "Estimate", "interpretation": "Analysis"}


def compose_answer(result: dict, citations: list[dict]) -> str:
    lines: list[str] = [result["title"], "", "Summary", result["summary"], ""]
    if result["findings"]:
        lines.append("Findings")
        for i, f in enumerate(result["findings"], 1):
            lines.append(f"{i}. [{_CLAIM_LABEL[f['claim_type']]}] {f['text']}")
        lines.append("")
    if result["statistics"]:
        lines.append("Key statistics")
        for s in result["statistics"]:
            bits = [str(s["value"])]
            if s.get("unit"):
                bits.append(s["unit"])
            meta = ", ".join(x for x in (s.get("geography"), str(s["year"]) if s.get("year") else None) if x)
            cites = ", ".join(s["citations"])
            lines.append(f"- {s['label']}: {' '.join(bits)}" + (f" ({meta})" if meta else "") + f" [{cites}]" + (" - data may be outdated" if s.get("is_outdated") else ""))
        lines.append("")
    for sec in result["sections"]:
        lines += [sec["heading"], *sec["paragraphs"], ""]
    if result["recommendations"]:
        lines.append("Recommendations")
        for r in result["recommendations"]:
            tag = "stated in source" if r["origin"] == "source_stated" else "analyst inference, not an official UN position"
            lines.append(f"- {r['text']} ({tag})")
        lines.append("")
    if result["limitations"]:
        lines.append("Limitations")
        lines += [f"- {x}" for x in result["limitations"]]
        lines.append("")
    if citations:
        lines.append("References")
        for c in citations:
            date = f" ({c['published_date']})" if c.get("published_date") else " (date not stated)"
            lines.append(f"[{c['id']}] {c['organisation']}{date}. {c['title']}. {c['url']}")
    return "\n".join(lines).strip()
