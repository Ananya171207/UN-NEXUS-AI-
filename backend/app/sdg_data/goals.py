"""The 17 Sustainable Development Goals.

Names are the UN's short titles. Statements are the official goal statements from the 2030 Agenda.
Colours are the official SDG colours. Targets are NOT typed in here: official target text is read
from the UN SDG API at runtime (see services/sdg_data_service.get_official_goal), so we never
paraphrase or invent a target.
"""
from __future__ import annotations

from app.sdg_data.types import GoalDef

GOALS: tuple[GoalDef, ...] = (
    GoalDef(1, "No Poverty", "End poverty in all its forms everywhere", "#E5243B"),
    GoalDef(2, "Zero Hunger", "End hunger, achieve food security and improved nutrition and promote sustainable agriculture", "#DDA63A"),
    GoalDef(3, "Good Health and Well-being", "Ensure healthy lives and promote well-being for all at all ages", "#4C9F38"),
    GoalDef(4, "Quality Education", "Ensure inclusive and equitable quality education and promote lifelong learning opportunities for all", "#C5192D"),
    GoalDef(5, "Gender Equality", "Achieve gender equality and empower all women and girls", "#FF3A21"),
    GoalDef(6, "Clean Water and Sanitation", "Ensure availability and sustainable management of water and sanitation for all", "#26BDE2"),
    GoalDef(7, "Affordable and Clean Energy", "Ensure access to affordable, reliable, sustainable and modern energy for all", "#FCC30B"),
    GoalDef(8, "Decent Work and Economic Growth", "Promote sustained, inclusive and sustainable economic growth, full and productive employment and decent work for all", "#A21942"),
    GoalDef(9, "Industry, Innovation and Infrastructure", "Build resilient infrastructure, promote inclusive and sustainable industrialization and foster innovation", "#FD6925"),
    GoalDef(10, "Reduced Inequalities", "Reduce inequality within and among countries", "#DD1367"),
    GoalDef(11, "Sustainable Cities and Communities", "Make cities and human settlements inclusive, safe, resilient and sustainable", "#FD9D24"),
    GoalDef(12, "Responsible Consumption and Production", "Ensure sustainable consumption and production patterns", "#BF8B2E"),
    GoalDef(13, "Climate Action", "Take urgent action to combat climate change and its impacts", "#3F7E44"),
    GoalDef(14, "Life Below Water", "Conserve and sustainably use the oceans, seas and marine resources for sustainable development", "#0A97D9"),
    GoalDef(15, "Life on Land", "Protect, restore and promote sustainable use of terrestrial ecosystems, sustainably manage forests, combat desertification, and halt and reverse land degradation and halt biodiversity loss", "#56C02B"),
    GoalDef(16, "Peace, Justice and Strong Institutions", "Promote peaceful and inclusive societies for sustainable development, provide access to justice for all and build effective, accountable and inclusive institutions at all levels", "#00689D"),
    GoalDef(17, "Partnerships for the Goals", "Strengthen the means of implementation and revitalize the Global Partnership for Sustainable Development", "#19486A"),
)

_BY_NUMBER = {g.number: g for g in GOALS}


def get_goal(number) -> GoalDef | None:
    """The goal for 1-17, or None. Only real ints count ("4", 4.0 and True are rejected)."""
    if type(number) is not int:
        return None
    return _BY_NUMBER.get(number)
