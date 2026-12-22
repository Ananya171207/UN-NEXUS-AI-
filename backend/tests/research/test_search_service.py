
from research.services.search_service import SearchHit, select_hits


def make_hit(url: str, score: float) -> SearchHit:
    return SearchHit(
        url=url,
        title="Test source",
        snippet="Test content",
        score=score,
    )


def test_select_hits_limits_sources_per_domain():
    hits = [
        make_hit("https://alpha.com/first", 0.99),
        make_hit("https://alpha.com/second", 0.95),
        make_hit("https://beta.org/report", 0.80),
    ]

    selected = select_hits(hits, limit=5, per_domain=1)

    domains = [hit.url.split("/")[2] for hit in selected]

    assert len(selected) == 2
    assert len(set(domains)) == 2


def test_select_hits_respects_source_limit():
    hits = [
        make_hit("https://alpha.com/report", 0.90),
        make_hit("https://beta.org/report", 0.85),
        make_hit("https://gamma.net/report", 0.80),
    ]

    selected = select_hits(hits, limit=2, per_domain=2)

    assert len(selected) == 2


def test_select_hits_returns_empty_for_no_sources():
    selected = select_hits([], limit=5, per_domain=2)

    assert selected == []


def test_select_hits_prefers_new_domains_before_second_source():
    hits = [
        make_hit("https://alpha.com/first", 0.99),
        make_hit("https://alpha.com/second", 0.95),
        make_hit("https://beta.org/report", 0.70),
    ]

    selected = select_hits(hits, limit=3, per_domain=2)

    domains = [hit.url.split("/")[2] for hit in selected]

    assert domains[:2] == ["alpha.com", "beta.org"]
