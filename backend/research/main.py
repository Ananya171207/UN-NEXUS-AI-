"""FastAPI application factory."""
from __future__ import annotations

import logging
import re
import uuid
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import http_exception_handler, request_validation_exception_handler
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from .api import health, research
from .config import Settings, get_settings
from .errors import AppError
from .services.ai_service import AIService
from .services.conversation_store import ConversationStore
from .services.research_service import ResearchService
from .services.search_service import SearchService
from .services.source_service import SourceService
from .utils.rate_limit import SlidingWindowLimiter

log = logging.getLogger("un_nexus")
_KEY_PATTERNS = re.compile(r"(gsk_[A-Za-z0-9_\-]{12,}|sk-ant-[A-Za-z0-9_\-]{8,}|AIza[A-Za-z0-9_\-]{20,}|tvly-[A-Za-z0-9_\-]{8,}|Bearer\s+[A-Za-z0-9_\-\.]{12,})")


class RedactingFormatter(logging.Formatter):
    """Masks API keys in every log line, including tracebacks."""

    def __init__(self, secrets: list[str]) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self._secrets = [s for s in secrets if s]

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        for secret in self._secrets:
            text = text.replace(secret, "[redacted]")
        return _KEY_PATTERNS.sub("[redacted]", text)


def configure_logging(settings: Settings, extra_secrets=()) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(RedactingFormatter([*settings.secret_values(), *extra_secrets]))
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(settings.log_level.upper())
    for noisy in ("httpx", "httpcore", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class _TooLarge(Exception):
    pass


class BodySizeLimitMiddleware:
    """Rejects request bodies above `max_bytes` (by Content-Length and while streaming)."""

    def __init__(self, app, max_bytes: int) -> None:
        self.app, self.max_bytes = app, max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        length = dict(scope["headers"]).get(b"content-length")
        started = False
        received = 0

        async def respond_413():
            response = JSONResponse(status_code=413, content={"error": {"code": "request_too_large", "message": f"The request body must be under {self.max_bytes} bytes."}})
            await response(scope, receive, send)

        if length and length.isdigit() and int(length) > self.max_bytes:
            return await respond_413()

        async def limited_receive():
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_bytes:
                    raise _TooLarge
            return message

        async def tracking_send(message):
            nonlocal started
            started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracking_send)
        except _TooLarge:
            if not started:
                await respond_413()


def _error_body(request: Request, code: str, message: str, details: object | None = None) -> dict:
    return {"error": {"code": code, "message": message, "details": details, "request_id": getattr(request.state, "request_id", None)}}


def create_app(settings: Settings | None = None, research_service: ResearchService | None = None, *, extra_secrets=()) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings, extra_secrets)
    http = None

    if research_service is None:
        http = httpx.AsyncClient(limits=httpx.Limits(max_connections=30, max_keepalive_connections=10))
        research_service = ResearchService(
            settings, AIService(settings, http=http), SearchService(settings, http), SourceService(settings, http),
            ConversationStore(settings.conversation_ttl_seconds, settings.max_stored_conversations, settings.max_history_turns),
        )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        problems = app.state.research.missing_configuration()
        if problems:
            log.info("Local answers available. Web research setup: %s.", "; ".join(problems))
        else:
            log.info("Research service configured (ai=%s, model=%s, search=%s).", app.state.research.ai.provider, app.state.research.ai.model, settings.search_provider)
        try:
            yield
        finally:
            if http is not None:
                await http.aclose()
            await app.state.research.ai.aclose()

    app = FastAPI(title="UN Nexus Research API", version=health.VERSION, lifespan=lifespan)
    app.state.settings = settings
    app.state.research = research_service
    app.state.limiter = SlidingWindowLimiter(settings.rate_limit_requests, settings.rate_limit_window_seconds)
    app.state.active_requests = 0

    @app.exception_handler(AppError)
    async def handle_app_error(request: Request, exc: AppError):
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after else None
        if exc.status_code >= 500:
            log.warning("[%s] %s: %s", getattr(request.state, "request_id", "-"), exc.code, exc.message)
        return JSONResponse(status_code=exc.status_code, content=_error_body(request, exc.code, exc.message, exc.details), headers=headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation(request: Request, exc: RequestValidationError):
        if not request.url.path.startswith("/api/research/"):
            return await request_validation_exception_handler(request, exc)
        details = [{"field": ".".join(str(p) for p in e.get("loc", ())[1:]), "message": str(e.get("msg", "invalid"))} for e in exc.errors()]
        first = details[0] if details else {"field": "", "message": "invalid request"}
        label = f"{first['field']}: " if first["field"] else ""
        return JSONResponse(status_code=422, content=_error_body(request, "invalid_request", f"Invalid request - {label}{first['message']}", details))

    @app.exception_handler(StarletteHTTPException)
    async def handle_http(request: Request, exc: StarletteHTTPException):
        if not request.url.path.startswith("/api/research/"):
            return await http_exception_handler(request, exc)
        return JSONResponse(status_code=exc.status_code, content=_error_body(request, f"http_{exc.status_code}", str(exc.detail)))

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        request.state.request_id = uuid.uuid4().hex[:12]
        try:
            response = await call_next(request)
        except Exception:
            log.exception("[%s] unhandled error", request.state.request_id)
            response = JSONResponse(status_code=500, content=_error_body(request, "internal_error", "Unexpected server error. See the backend log using the request id."))
        response.headers["X-Request-ID"] = request.state.request_id
        return response

    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_bytes)
    # CORS is added last so it is the outermost layer and also decorates error responses.
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_origin_list, allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Admin-Token"], allow_credentials=False, expose_headers=["X-Request-ID", "Retry-After", "X-Total-Count", "X-Data-Warnings", "X-Data-Status"],
    )

    app.include_router(health.router)
    app.include_router(research.router)
    return app
