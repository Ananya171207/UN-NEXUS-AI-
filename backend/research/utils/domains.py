"""Registry of authoritative sources and domain helpers (pure functions)."""
from __future__ import annotations

from urllib.parse import urlparse

# domain -> display name. Subdomains (e.g. data.unicef.org) match automatically.
UN_SYSTEM_DOMAINS: dict[str, str] = {
    "un.org": "United Nations",
    "data.un.org": "UN Data",
    "undp.org": "UNDP",
    "unicef.org": "UNICEF",
    "unesco.org": "UNESCO",
    "who.int": "World Health Organization",
    "fao.org": "FAO",
    "unhcr.org": "UNHCR",
    "unep.org": "UN Environment Programme",
    "ilo.org": "International Labour Organization",
    "wfp.org": "World Food Programme",
    "unfpa.org": "UNFPA",
    "unwomen.org": "UN Women",
    "ohchr.org": "OHCHR",
    "unocha.org": "UN OCHA",
    "iom.int": "IOM",
}
INTERNATIONAL_ORG_DOMAINS: dict[str, str] = {
    "worldbank.org": "World Bank",
    "imf.org": "International Monetary Fund",
    "oecd.org": "OECD",
}

# Domains used for the first, priority search pass (the 11 required sources + close UN relatives).
PRIORITY_DOMAINS: list[str] = list(UN_SYSTEM_DOMAINS) + ["worldbank.org"]

CATEGORY_UN = "un_system"
CATEGORY_INTL = "international_org"
CATEGORY_OTHER = "other"

_TRACKING_PREFIXES = ("utm_", "fbclid", "gclid", "mc_")


def host_of(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def _matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def _lookup(host: str, table: dict[str, str]) -> str | None:
    for domain in sorted(table, key=len, reverse=True):
        if _matches(host, domain):
            return table[domain]
    return None


def classify_host(host: str) -> str:
    if _lookup(host, UN_SYSTEM_DOMAINS):
        return CATEGORY_UN
    if _lookup(host, INTERNATIONAL_ORG_DOMAINS):
        return CATEGORY_INTL
    return CATEGORY_OTHER


def organisation_for_host(host: str) -> str | None:
    return _lookup(host, UN_SYSTEM_DOMAINS) or _lookup(host, INTERNATIONAL_ORG_DOMAINS)


def authority_score(host: str) -> float:
    category = classify_host(host)
    if category == CATEGORY_UN:
        return 1.0
    if category == CATEGORY_INTL:
        return 0.85
    if host.endswith((".int", ".gov", ".edu")) or ".gov." in host or ".ac." in host:
        return 0.6
    return 0.4


def registered_domain(host: str) -> str:
    """Rough registered domain (last two labels). Good enough for diversity limits."""
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def canonical_url(url: str) -> str:
    """Normalise a URL for de-duplication: lowercase host, no fragment, no tracking params."""
    try:
        p = urlparse(url.strip())
        port = p.port
    except ValueError:
        return url
    query = "&".join(
        part for part in p.query.split("&") if part and not part.lower().startswith(_TRACKING_PREFIXES)
    )
    path = p.path.rstrip("/") or "/"
    netloc = (p.hostname or "").lower() + (f":{port}" if port and port not in (80, 443) else "")
    return f"{p.scheme.lower()}://{netloc}{path}" + (f"?{query}" if query else "")
