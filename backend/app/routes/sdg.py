import logging

from fastapi import APIRouter, HTTPException, Query

from app.services import country_data, sdg_country

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get(
    "/countries/{country_code}/sdg",
    summary="SDG progress for one country",
    description=(
        "Every tracked SDG indicator for a country (ISO alpha-2 or alpha-3), grouped by goal. "
        "Each indicator has a status (available / no_data / error / pending), its latest value and year, "
        "the previous reported year, a direction-aware trend, the source, and the data layer's warnings "
        "(for example when a fallback source or an older saved copy was used, or when the newest values are "
        "only published as bounds). A missing value is never shown as zero. `goal` limits the result to one "
        "SDG (1-17); `history=true` adds every observation. HTTP 404 for an unknown country; HTTP 502 only "
        "when no indicator could be loaded."
    ),
)
def get_country_sdg(
    country_code: str,
    goal: int | None = Query(None, ge=1, le=17, description="Only indicators related to this SDG"),
    history: bool = Query(False, description="Include every observation, oldest first"),
):
    country = country_data.find_country(country_code)
    if country is None:
        raise HTTPException(status_code=404, detail="Invalid country code")
    try:
        return sdg_country.build_country_sdg(country, goal=goal, history=history)
    except sdg_country.NoSdgData as error:
        raise HTTPException(status_code=502, detail=str(error))


@router.get("/countries/{country_code}/sdg/detail/{goal}", summary="Goal observations with saved fallback")
def goal_detail(country_code: str, goal: int):
    from app.services import tracker
    if not 1 <= goal <= 17:
        raise HTTPException(422, "Choose a goal from 1 to 17.")
    country = country_data.find_country(country_code)
    if not country:
        raise HTTPException(404, "Unknown country")
    return tracker.detail(country, goal)


@router.post("/countries/{country_code}/sdg/detail/{goal}/analysis", summary="Explain the displayed observations")
def explain_goal(country_code: str, goal: int, version: str = Query(..., pattern="^[a-f0-9]{40}$")):
    from app.services import tracker
    if not 1 <= goal <= 17:
        raise HTTPException(422, "Choose a goal from 1 to 17.")
    country = country_data.find_country(country_code)
    if not country:
        raise HTTPException(404, "Unknown country")
    return tracker.explain(country["code"], goal, version)


@router.get("/sdg/catalogue", summary="Measures linked to each goal")
def catalogue():
    from app.sdg_data.indicator_map import INDICATORS
    return {goal: [d.name for d in INDICATORS if goal in d.goals] for goal in range(1,18)}
