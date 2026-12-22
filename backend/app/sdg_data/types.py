"""Plain data types shared by the SDG metadata, source clients and data service.

Deliberately dependency-free (no FastAPI / pydantic), so they can be tested anywhere.
The API response models (pydantic) are added in a later stage and are built from these.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class GoalDef:
    number: int
    name: str  # the UN's short title, e.g. "Quality Education"
    statement: str  # the official goal statement
    colour: str  # official SDG colour, hex


@dataclass(frozen=True)
class IndicatorDef:
    """One indicator we track, and how it relates to the official SDG framework.

    * official_codes: official SDG indicator code(s), e.g. ("7.1.1",). More than one when the UN
      lists the same indicator under several targets, e.g. ("8.4.2", "12.2.2").
    * match: "exact" = the series measures the official indicator; "proxy" = it measures part of it
      or something very close (see wb_note); "context" = related to a goal but NOT an official indicator.
    * direction: whether an increase is generally an improvement. "context" = no judgement is made.
    * verified: set to True only after scripts/check_sdg_sources.py has confirmed the codes return data.
    """
    key: str
    name: str
    description: str
    unit: str
    direction: str  # higher_better | lower_better | context
    match: str  # exact | proxy | context
    official_codes: tuple[str, ...] = ()
    related_goals: tuple[int, ...] = ()  # only for indicators without an official code
    un_series: str | None = None  # UN SDG Global Database series code
    wb_code: str | None = None  # World Bank indicator code
    wb_note: str | None = None  # how the World Bank definition differs from the official one
    un_select: tuple[tuple[str, str], ...] = ()  # pin a UN dimension to one value when no total exists, e.g. (("Age", "15+"),)
    verified: bool = False

    @property
    def goals(self) -> tuple[int, ...]:
        from_codes = {int(code.split(".")[0]) for code in self.official_codes}
        return tuple(sorted(from_codes | set(self.related_goals)))

    @property
    def targets(self) -> tuple[str, ...]:
        return tuple(sorted({".".join(code.split(".")[:2]) for code in self.official_codes}))


@dataclass(frozen=True)
class Observation:
    year: int
    value: float  # never None: a missing value is simply not an Observation
    note: str | None = None  # e.g. "Reference period 2015/16"


@dataclass(frozen=True)
class ObservationSeries:
    country_iso3: str
    indicator_key: str
    source: str  # human-readable source name
    source_code: str  # the source's own indicator/series code
    indicator_name: str | None  # the source's own name for it
    unit: str  # our human-readable unit
    source_unit_code: str | None  # the unit code the source reported, if any
    observations: tuple[Observation, ...]  # oldest first; years may NOT be consecutive
    retrieved_at: str  # ISO timestamp (UTC)
    source_last_updated: str | None
    warnings: tuple[str, ...] = ()

    @property
    def latest(self) -> Observation | None:
        return self.observations[-1] if self.observations else None

    @property
    def previous(self) -> Observation | None:
        return self.observations[-2] if len(self.observations) >= 2 else None


@dataclass
class SeriesResult:
    """What the data service returns. `series` is None unless status is "available"."""
    status: str  # available | no_data | error | unsupported_country | unsupported_indicator
    country_iso3: str | None
    indicator_key: str | None
    series: ObservationSeries | None = None
    stale: bool = False  # True = an older saved copy, because refreshing failed
    warnings: list[str] = field(default_factory=list)
    attempts: list[dict] = field(default_factory=list)  # which sources were tried and what happened


@dataclass
class OfficialGoalResult:
    status: str  # available | unavailable | not_found
    goal: dict | None = None  # {"number", "title", "statement", "targets": [...]} straight from the UN
    stale: bool = False
    warnings: list[str] = field(default_factory=list)
