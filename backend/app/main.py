"""UN NEXUS AI. One origin for the dashboard, research and the built UI."""
import os
from pathlib import Path
from app.services import indicator_cache, country_data

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings as dashboard
from app.routes import ai, comparison, countries, country_events, country_sdg, events, situation, sdg
from research.main import create_app as create_research_api

WEB = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def create_app(settings=None, research_service=None) -> FastAPI:
    server = create_research_api(
        settings, research_service, extra_secrets=(
            dashboard.llm_api_key, dashboard.groq_api_key, dashboard.admin_token,
            dashboard.rest_countries_api_key,
        ),
    )
    series = indicator_cache.prepare(
        research_service is None and os.getenv("USE_INDICATOR_SNAPSHOT", "1").lower() not in {"0", "false", "no"}
    )

    server.state.indicators_by_code = {batch["code"]: batch for batch in series.values()}
    if research_service is None:
        country_data.prime_directory()

    @server.get("/api/indicators/coverage", tags=["SDG indicators"])
    def indicator_info():
        return {"series": [
            {"key": k, "code": b["code"], "title": b["name"], "updated": b.get("updated"),
             "fetched": b["fetched"], "url": b["url"], "world": b["world"]}
            for k, b in series.items()
        ]}

    server.title = "UN NEXUS AI"
    server.description = "Situation Room, country development indicators, comparisons and cited research"
    for module, tag in (
        (countries, "Countries"), (country_events, "Countries"), (country_sdg, "SDG indicators"), (sdg, "SDG tracker"),
        (comparison, "India vs World"), (situation, "Situation Room"),
        (ai, "AI insights"), (events, "Situation Room"),
    ):
        server.include_router(module.router, prefix="/api", tags=[tag])

    @server.get("/", include_in_schema=False)
    def home(request: Request):
        # Preserve the existing JSON probe while serving the website to browsers.
        if "text/html" in request.headers.get("accept", "") and (WEB / "index.html").is_file():
            return FileResponse(WEB / "index.html", headers={"Cache-Control": "no-cache", "Vary": "Accept"})
        return {"message": "Welcome to UN NEXUS AI!", "status": "Backend is running"}

    @server.get("/favicon.svg", include_in_schema=False)
    def icon():
        return FileResponse(WEB.parent / "public" / "favicon.svg")

    @server.get("/health", tags=["health"])
    def health_check():
        return {"status": "healthy"}

    if (WEB / "assets").is_dir():
        server.mount("/assets", StaticFiles(directory=WEB / "assets"), name="assets")

    return server


app = create_app()
