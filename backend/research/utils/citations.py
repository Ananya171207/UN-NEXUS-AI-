"""Citation handling and validation of the model's structured output.

This module is what makes fabricated citations structurally impossible:

* The model may only cite ids ("S1", "S2"...) that the backend assigned to sources it
  actually retrieved. Unknown ids are removed.
* URLs, titles, organisations and dates always come from retrieval metadata, never from the model.
* Claims classed as fact/estimate without a valid citation are dropped.
* A statistic is kept only if every number in its value appears in the passages of the cited sources.
* A quote is marked verified only if it appears verbatim (after normalisation) in a cited passage.
* A recommendation is flagged as an official UN position only if the model says a cited passage states it,
  a verbatim quote proves it, and the cited source is a UN-system domain.

Pure Python: no network, no third-party imports."""
from __future__ import annotations

import re
from collections import Counter
from datetime import date

from .evidence import RetrievedSource
from .domains import CATEGORY_UN
from .text import normalize_ws, strip_control, value_supported

CITE_GROUP_RE = re.compile(r"\[\s*(S\d+(?:\s*,\s*S\d+)*)\s*\]")
_ID_RE = re.compile(r"S\d+")

CLAIM_TYPES = ("fact", "estimate", "interpretation")
SECTION_KINDS = (
    "background", "regional_breakdown", "causes", "impacts", "policies", "un_initiatives",
    "sdg_links", "challenges", "research_gaps", "other",
)
EVIDENCE_STATUSES = ("sufficient", "limited", "insufficient")
_STATUS_RANK = {"sufficient": 0, "limited": 1, "insufficient": 2}
MIN_QUOTE_CHARS = 15


def worse_status(a: str, b: str) -> str:
    return a if _STATUS_RANK.get(a, 1) >= _STATUS_RANK.get(b, 1) else b


# ----------------------------------------------------------------- markers

def marker_ids(text: str) -> list[str]:
    ids: list[str] = []
    for match in CITE_GROUP_RE.finditer(text or ""):
        ids.extend(_ID_RE.findall(match.group(1)))
    return ids


def scrub_markers(text: str, valid: set[str]) -> tuple[str, int]:
    """Remove citation markers that point at unknown sources. Returns (clean_text, removed_count)."""
    removed = 0

    def repl(match: re.Match[str]) -> str:
        nonlocal removed
        ids = _ID_RE.findall(match.group(1))
        good = [i for i in ids if i in valid]
        removed += len(ids) - len(good)
        return f"[{', '.join(good)}]" if good else ""

    cleaned = CITE_GROUP_RE.sub(repl, text)
    cleaned = re.sub(r"\s+([.,;:!?])", r"\1", cleaned)
    return normalize_ws(cleaned), removed


# ------------------------------------------------------------ quote checks

_QUOTE_TRANSLATION = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u2013": "-", "\u2014": "-", "\u00a0": " "})


def normalize_for_match(text: str) -> str:
    text = text.translate(_QUOTE_TRANSLATION).lower()
    return normalize_ws(re.sub(r"[^a-z0-9%.]+", " ", text))


def quote_in_text(quote: str, normalized_text: str) -> bool:
    nq = normalize_for_match(quote)
    return len(nq) >= MIN_QUOTE_CHARS and nq in normalized_text


# ------------------------------------------------------------- dates / age

def source_year(source: RetrievedSource) -> int | None:
    if source.published_date and source.published_date[:4].isdigit():
        return int(source.published_date[:4])
    return None


def is_source_outdated(source: RetrievedSource, today: date, max_age: int) -> bool | None:
    """True/False when the source states a date; None when the publication date is unknown."""
    year = source_year(source)
    return None if year is None else (today.year - year) > max_age


# --------------------------------------------------------------- coercion

def _s(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    text = normalize_ws(strip_control(value))
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "\u2026"


def _items(raw: dict, key: str, cap: int) -> list[dict]:
    value = raw.get(key)
    return [x for x in value if isinstance(x, dict)][:cap] if isinstance(value, list) else []


def _strings(raw: dict, key: str, cap: int, limit: int) -> list[str]:
    value = raw.get(key)
    out = [_s(x, limit) for x in value] if isinstance(value, list) else []
    return [x for x in out if x][:cap]


def _choice(value: object, allowed: tuple[str, ...], default: str) -> str:
    return value if isinstance(value, str) and value in allowed else default


def _year(value: object, today: date) -> int | None:
    try:
        year = int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return year if 1900 <= year <= today.year + 1 else None


def _dedupe(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


# --------------------------------------------------------------- main API

def process_synthesis(
    raw: dict, sources: dict[str, RetrievedSource], *, today: date, max_age_years: int
) -> tuple[dict, dict]:
    """Validate and clean the model's structured research output.

    Returns (result, dropped) where `dropped` counts everything that was removed or downgraded.
    Raises ValueError if the output is unusable (e.g. no summary)."""
    if not isinstance(raw, dict):
        raise ValueError("model output is not an object")

    valid = set(sources)
    dropped: Counter[str] = Counter()
    norm_cache = {sid: normalize_for_match(src.evidence_text) for sid, src in sources.items()}
    supporting: dict[str, list[str]] = {}

    def clean_ids(value: object, text: str = "") -> list[str]:
        ids = [i for i in value if isinstance(i, str)] if isinstance(value, list) else []
        ids = [i.strip() for i in ids]
        good = [i for i in ids if i in valid]
        dropped["invalid_citation_ids"] += len(ids) - len(good)
        return _dedupe(good + [i for i in marker_ids(text) if i in valid])

    def clean_text(value: object, limit: int) -> str:
        text, removed = scrub_markers(_s(value, limit), valid)
        dropped["invalid_citation_ids"] += removed
        return text

    def verify_quote(value: object, cites: list[str]) -> tuple[str | None, bool]:
        quote = _s(value, 400)
        if not quote:
            return None, False
        for sid in cites:
            if quote_in_text(quote, norm_cache[sid]):
                supporting.setdefault(sid, [])
                if quote not in supporting[sid]:
                    supporting[sid].append(quote)
                return quote, True
        dropped["unverified_quotes"] += 1
        return None, False

    summary = clean_text(raw.get("summary"), 2000)
    if not summary:
        raise ValueError("the model returned no summary")

    used: list[str] = marker_ids(summary)

    findings = []
    for item in _items(raw, "findings", 30):
        text = clean_text(item.get("text"), 1200)
        claim = _choice(item.get("claim_type"), CLAIM_TYPES, "interpretation")
        cites = clean_ids(item.get("citations"), text)
        if not text:
            continue
        if claim != "interpretation" and not cites:
            dropped["unsupported_findings"] += 1
            continue
        quote, verified = verify_quote(item.get("evidence_quote"), cites)
        findings.append({"text": text, "claim_type": claim, "citations": cites, "evidence_quote": quote, "quote_verified": verified})
        used += cites

    statistics = []
    for item in _items(raw, "statistics", 30):
        label, value = clean_text(item.get("label"), 200), _s(item.get("value"), 80)
        cites = clean_ids(item.get("citations"))
        if not (label and value and cites):
            dropped["unsupported_statistics"] += 1
            continue
        evidence = "\n".join(sources[c].evidence_text for c in cites)
        if not value_supported(value, evidence):
            dropped["unsupported_statistics"] += 1
            continue
        year = _year(item.get("year"), today)
        if year is not None:
            outdated: bool | None = (today.year - year) > max_age_years
        else:
            years = [y for c in cites if (y := source_year(sources[c])) is not None]
            outdated = (today.year - max(years)) > max_age_years if years else None
        quote, verified = verify_quote(item.get("evidence_quote"), cites)
        statistics.append({
            "label": label, "value": value, "unit": _s(item.get("unit"), 40) or None, "year": year,
            "geography": _s(item.get("geography"), 120) or None,
            "claim_type": _choice(item.get("claim_type"), ("fact", "estimate"), "fact"),
            "citations": cites, "verified_in_source": True, "is_outdated": outdated,
            "evidence_quote": quote, "quote_verified": verified,
        })
        used += cites

    sections = []
    for item in _items(raw, "sections", 12):
        kind = _choice(item.get("kind"), SECTION_KINDS, "other")
        paragraphs_raw = item.get("paragraphs")
        paragraphs = [p for p in (clean_text(x, 2500) for x in (paragraphs_raw if isinstance(paragraphs_raw, list) else [])) if p][:10]
        text_for_markers = " ".join(paragraphs)
        cites = clean_ids(item.get("citations"), text_for_markers)
        claim = _choice(item.get("claim_type"), CLAIM_TYPES, "interpretation")
        if not paragraphs:
            continue
        if claim != "interpretation" and not cites:
            dropped["unsupported_sections"] += 1
            continue
        sections.append({
            "kind": kind, "heading": clean_text(item.get("heading"), 120) or kind.replace("_", " ").title(),
            "paragraphs": paragraphs, "citations": cites, "claim_type": claim,
        })
        used += cites

    recommendations = []
    for item in _items(raw, "recommendations", 15):
        text = clean_text(item.get("text"), 800)
        cites = clean_ids(item.get("citations"), text)
        if not text:
            continue
        origin = _choice(item.get("origin"), ("source_stated", "analyst_inference"), "analyst_inference")
        if origin == "source_stated" and not cites:
            origin = "analyst_inference"
            dropped["recommendations_downgraded"] += 1
        quote, verified = verify_quote(item.get("evidence_quote"), cites)
        official = bool(
            origin == "source_stated" and item.get("stated_as_un_position") is True and verified
            and any(sources[c].category == CATEGORY_UN and quote_in_text(quote or "", norm_cache[c]) for c in cites)
        )
        recommendations.append({
            "text": text, "origin": origin, "attributed_to": _s(item.get("attributed_to"), 120) or None,
            "official_un_position": official, "citations": cites,
            "evidence_quote": quote, "quote_verified": verified,
        })
        used += cites

    sdgs: list[int] = []
    raw_sdgs = raw.get("sdgs")
    for value in raw_sdgs if isinstance(raw_sdgs, list) else []:
        try:
            number = int(value)
        except (TypeError, ValueError):
            continue
        if 1 <= number <= 17 and number not in sdgs:
            sdgs.append(number)

    ordered_used = sorted(set(used), key=lambda sid: int(sid[1:]))
    result = {
        "title": _s(raw.get("title"), 200) or "Research results",
        "summary": summary,
        "evidence_status": _choice(raw.get("evidence_status"), EVIDENCE_STATUSES, "limited"),
        "findings": findings,
        "statistics": statistics,
        "sections": sections,
        "recommendations": recommendations,
        "countries_and_regions": _strings(raw, "countries_and_regions", 30, 80),
        "sdgs": sdgs,
        "limitations": [clean_text(x, 500) for x in _strings(raw, "limitations", 10, 600)],
        "related_questions": [q for q in _strings(raw, "related_questions", 4, 200) if not marker_ids(q)],
        "used_source_ids": ordered_used,
        "supporting_excerpts": {sid: quotes[:3] for sid, quotes in supporting.items()},
    }
    return result, dict(dropped)


def build_citations(
    used_ids: list[str], sources: dict[str, RetrievedSource], supporting: dict[str, list[str]], *, today: date, max_age: int
) -> list[dict]:
    citations = []
    for sid in used_ids:
        src = sources[sid]
        citations.append({
            "id": sid, "title": src.title, "organisation": src.organisation, "published_date": src.published_date,
            "date_kind": src.date_kind, "url": src.url, "category": src.category,
            "supporting_excerpts": supporting.get(sid, []), "is_outdated": is_source_outdated(src, today, max_age),
        })
    return citations
