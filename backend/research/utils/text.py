
"""Text, HTML and date utilities. Pure functions with no network access.

Everything retrieved from the web is UNTRUSTED. This module cleans it, removes
passages that look like prompt-injection attempts and neutralises markup before it
is ever shown to the language model.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date

from bs4 import BeautifulSoup


# ---------------------------------------------------------------- cleaning

_CONTROL_RE = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]"
)
_WS_RE = re.compile(r"\s+")


def strip_control(text: str) -> str:
    return _CONTROL_RE.sub("", text)


def normalize_ws(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def neutralize_markup(text: str) -> str:
    """Replace angle brackets so retrieved text can never open or close a prompt tag."""
    return text.replace("<", "\u2039").replace(">", "\u203a")


def clean_untrusted(text: str) -> str:
    return neutralize_markup(normalize_ws(strip_control(text)))


def attr_safe(text: str) -> str:
    return clean_untrusted(text).replace('"', "'")


def truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: max(0, limit - 1)].rstrip() + "\u2026"


# ------------------------------------------------------- prompt-injection

_INJECTION_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"ignore (all |any |the |your |these )?(previous|prior|above|earlier|preceding|foregoing) (instructions|prompts?|rules|messages|directions)",
        r"disregard (all |any |the |your |these )?(previous|prior|above|earlier|system|preceding)",
        r"forget (all |everything|your )(previous |prior |above )?(instructions|rules|context)?",
        r"you are (now|no longer) (an? |the )?(ai|assistant|chatbot|language model|developer|dan)\b",
        r"(reveal|print|show|repeat|output) (me )?(your|the) (hidden |secret )?(system )?(prompt|instructions|rules)",
        r"\bnew (system )?instructions?\s*:",
        r"\bsystem prompt\b",
        r"</?\s*(system|assistant|human|user|instructions?|tool_use|function_calls?)\b",
        r"\bas an ai (language )?model\b",
        r"do not (tell|inform|mention (this )?to) the user",
        r"(call|invoke|use|run) the (submit_research|plan_research|tool|function)\b",
        r"\boverride (the |your )?(safety|rules|instructions|guidelines)",
    )
]


def looks_like_injection(text: str) -> bool:
    return any(p.search(text) for p in _INJECTION_PATTERNS)


# ---------------------------------------------------------------- tokens

_STOPWORDS = frozenset(
    "the and for are was were with that this from have has had not but you your about into than then them they their "
    "what which who whom when where why how can could should would will shall may might must also been being its our "
    "out over such only more most some any all each other between among under during per via vs".split()
)


def _stem(word: str) -> str:
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        return word[:-1]
    return word


def tokenize(text: str) -> list[str]:
    return [
        _stem(w)
        for w in re.findall(r"[a-z0-9]+", text.lower())
        if len(w) > 2 and w not in _STOPWORDS
    ]


# ----------------------------------------------------------------- numbers

_NUM_RE = re.compile(r"\d[\d,\u00a0\u202f]*(?:\.\d+)?")


def numeric_tokens(text: str) -> set[str]:
    """Numbers in text, normalised (thousands separators removed)."""
    return {
        re.sub(r"[,\u00a0\u202f]", "", m.group())
        for m in _NUM_RE.finditer(text)
    }


def value_supported(value: str, evidence_text: str) -> bool:
    """True only if the value contains digits and every number appears in the evidence."""
    wanted = numeric_tokens(value)
    return bool(wanted) and wanted <= numeric_tokens(evidence_text)


# ------------------------------------------------------------------ dates

_MONTHS = {
    name: i
    for i, names in enumerate(
        [
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sep", "sept"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ],
        start=1,
    )
    for name in names
}
_MIN_YEAR = 1990


def _valid_year(year: int, today: date) -> bool:
    return _MIN_YEAR <= year <= today.year + 1


def parse_date_string(raw: str, today: date | None = None) -> str | None:
    """Best-effort parse to 'YYYY-MM-DD', 'YYYY-MM' or 'YYYY'. Returns None if unsure."""
    today = today or date.today()
    s = raw.strip()
    if not s:
        return None

    m = re.search(r"(?<!\d)(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})(?!\d)", s)
    if m:
        y, mo, d = (int(g) for g in m.groups())
        try:
            date(y, mo, d)
        except ValueError:
            return None
        return f"{y:04d}-{mo:02d}-{d:02d}" if _valid_year(y, today) else None

    m = re.search(
        r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b",
        s,
    )
    if m and m.group(2).lower() in _MONTHS:
        d, y = int(m.group(1)), int(m.group(3))
        mo = _MONTHS[m.group(2).lower()]
        try:
            date(y, mo, d)
        except ValueError:
            return None
        return f"{y:04d}-{mo:02d}-{d:02d}" if _valid_year(y, today) else None

    m = re.search(
        r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b",
        s,
    )
    if m and m.group(1).lower() in _MONTHS:
        mo = _MONTHS[m.group(1).lower()]
        d, y = int(m.group(2)), int(m.group(3))
        try:
            date(y, mo, d)
        except ValueError:
            return None
        return f"{y:04d}-{mo:02d}-{d:02d}" if _valid_year(y, today) else None

    m = re.search(r"\b([A-Za-z]{3,9})\.?\s+(\d{4})\b", s)
    if m and m.group(1).lower() in _MONTHS and _valid_year(int(m.group(2)), today):
        return f"{int(m.group(2)):04d}-{_MONTHS[m.group(1).lower()]:02d}"

    m = re.fullmatch(r"(\d{4})-(\d{2})", s)
    if m and 1 <= int(m.group(2)) <= 12 and _valid_year(int(m.group(1)), today):
        return s

    m = re.fullmatch(r"(\d{4})", s)
    if m and _valid_year(int(s), today):
        return s

    return None


_PUBLISHED_KEYS = (
    "article:published_time",
    "og:article:published_time",
    "datepublished",
    "dc.date.issued",
    "dcterms.issued",
    "dcterms.created",
    "dc.date.created",
    "citation_publication_date",
    "citation_date",
    "publication_date",
    "pubdate",
    "publishdate",
    "publish-date",
    "parsely-pub-date",
    "sailthru.date",
    "dc.date",
    "dcterms.date",
    "date",
)
_MODIFIED_KEYS = (
    "article:modified_time",
    "og:updated_time",
    "datemodified",
    "dcterms.modified",
    "last-modified",
)


def _meta_values(soup: BeautifulSoup) -> dict[str, str]:
    values: dict[str, str] = {}
    for tag in soup.find_all("meta"):
        key = (
            tag.get("property")
            or tag.get("name")
            or tag.get("itemprop")
            or ""
        ).strip().lower()
        content = tag.get("content")
        if key and isinstance(content, str) and content.strip():
            values.setdefault(key, content.strip())
    return values


def _walk_json(node: object, found: dict[str, str]) -> None:
    if isinstance(node, dict):
        for k, v in node.items():
            if k in ("datePublished", "dateModified") and isinstance(v, str):
                found.setdefault(k.lower(), v)
            else:
                _walk_json(v, found)
    elif isinstance(node, list):
        for item in node:
            _walk_json(item, found)


def extract_publication_date(
    soup: BeautifulSoup,
    today: date | None = None,
) -> tuple[str | None, str | None]:
    """Returns (iso_date, kind) where kind is 'published', 'modified' or 'page_date'."""
    meta = _meta_values(soup)
    ld: dict[str, str] = {}

    for script in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            _walk_json(json.loads(script.string or ""), ld)
        except (ValueError, TypeError):
            continue

    meta.update({k: v for k, v in ld.items() if k not in meta})

    for key in _PUBLISHED_KEYS:
        if key in meta and (parsed := parse_date_string(meta[key], today)):
            return parsed, "published"

    for key in _MODIFIED_KEYS:
        if key in meta and (parsed := parse_date_string(meta[key], today)):
            return parsed, "modified"

    time_tag = soup.find("time", attrs={"datetime": True})
    if time_tag and (parsed := parse_date_string(str(time_tag["datetime"]), today)):
        return parsed, "page_date"

    return None, None


# ------------------------------------------------------------ HTML -> text

_REMOVE_TAGS = [
    "script",
    "style",
    "noscript",
    "nav",
    "footer",
    "aside",
    "form",
    "svg",
    "iframe",
    "button",
    "template",
    "select",
]
_BLOCK_TAGS = ["h1", "h2", "h3", "h4", "p", "li", "tr", "blockquote", "dd"]
_NESTED_BLOCKS = ["p", "li", "tr", "blockquote"]
_BOILERPLATE = re.compile(
    r"cookie|javascript (is|must)|skip to (main )?content|all rights reserved|subscribe to our|sign up for|privacy policy|terms of use",
    re.IGNORECASE,
)
PASSAGE_TARGET_CHARS = 700


@dataclass
class ExtractedPage:
    title: str = ""
    site_name: str = ""
    published_date: str | None = None
    date_kind: str | None = None
    passages: list[str] = field(default_factory=list)
    injection_dropped: int = 0


def _split_long(text: str, limit: int) -> list[str]:
    if len(text) <= limit:
        return [text]

    parts, buf = [], ""
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if buf and len(buf) + len(sentence) + 1 > limit:
            parts.append(buf)
            buf = ""
        buf = f"{buf} {sentence}".strip()

    if buf:
        parts.append(buf)

    return [p[:limit * 2] for p in parts]


def group_blocks(
    blocks: list[tuple[str, bool]],
    target: int = PASSAGE_TARGET_CHARS,
) -> list[str]:
    """Group (text, is_heading) blocks into passages of roughly target characters."""
    passages: list[str] = []
    heading, buf, has_body = "", "", False

    def flush() -> None:
        nonlocal buf, has_body
        if has_body and buf.strip():
            passages.append(buf.strip())
        buf, has_body = "", False

    for text, is_heading in blocks:
        if is_heading:
            flush()
            heading = text
            continue

        for piece in _split_long(text, target):
            if has_body and len(buf) + len(piece) + 1 > target:
                flush()

            if not buf and heading:
                buf = f"[{truncate(heading, 120)}] "

            buf += (" " + piece) if has_body else piece
            has_body = True

    flush()
    return passages


def _page_title(soup: BeautifulSoup, meta: dict[str, str]) -> str:
    for candidate in (
        meta.get("og:title"),
        meta.get("twitter:title"),
        meta.get("citation_title"),
    ):
        if candidate:
            return candidate

    if soup.title and soup.title.string:
        return soup.title.string

    h1 = soup.find("h1")
    return h1.get_text(" ", strip=True) if h1 else ""


def html_to_page(raw: bytes | str, today: date | None = None) -> ExtractedPage:
    """Extract title, date and clean, injection-filtered passages from an HTML document."""
    soup = BeautifulSoup(raw, "lxml")
    meta = _meta_values(soup)

    page = ExtractedPage(
        title=clean_untrusted(_page_title(soup, meta)),
        site_name=clean_untrusted(meta.get("og:site_name", "")),
    )
    page.published_date, page.date_kind = extract_publication_date(soup, today)

    for tag in soup(_REMOVE_TAGS):
        tag.decompose()

    # Prefer the actual article container, even when it is short.
    container = (
        soup.find("main")
        or soup.find("article")
        or soup.find(attrs={"role": "main"})
    )

    # Fall back to body only when no semantic article container exists.
    if container is None:
        container = soup.body or soup

    blocks: list[tuple[str, bool]] = []
    seen: set[str] = set()

    for el in container.find_all(_BLOCK_TAGS):
        if (
            el.name not in ("h1", "h2", "h3", "h4")
            and el.find(_NESTED_BLOCKS)
        ):
            continue

        if el.name == "tr":
            text = " | ".join(
                cell.get_text(" ", strip=True)
                for cell in el.find_all(["th", "td"])
            )
        else:
            text = el.get_text(" ", strip=True)

        text = normalize_ws(strip_control(text))
        is_heading = el.name in ("h1", "h2", "h3", "h4")

        if (
            len(text) < (3 if is_heading else 30)
            or text in seen
            or _BOILERPLATE.search(text)
        ):
            continue

        seen.add(text)

        if looks_like_injection(text):
            page.injection_dropped += 1
            continue

        blocks.append((neutralize_markup(text), is_heading))

    page.passages = group_blocks(blocks)
    return page


def select_relevant_passages(
    passages: list[str],
    terms: list[str],
    *,
    max_passages: int,
    max_chars: int,
    favour_numbers: bool = True,
) -> list[str]:
    """Pick the passages most relevant to the query terms (kept in document order)."""
    termset = set(terms)
    scored: list[tuple[float, int, str]] = []

    for index, passage in enumerate(passages):
        hits = len(set(tokenize(passage)) & termset)
        score = 3.0 * hits / max(1, len(termset)) + 0.3 * min(hits, 6)

        if favour_numbers and re.search(r"\d", passage):
            score += 0.4

        if index < 2:
            score += 0.3

        scored.append((score, index, passage))

    chosen: list[tuple[int, str]] = []
    total = 0

    for _, index, passage in sorted(scored, key=lambda t: (-t[0], t[1])):
        if len(chosen) >= max_passages:
            break

        if total + len(passage) > max_chars:
            continue

        chosen.append((index, passage))
        total += len(passage)

    return [p for _, p in sorted(chosen)]
