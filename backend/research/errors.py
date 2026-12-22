"""Application errors. Each maps to one HTTP status and a stable error code
that the frontend can show to the user. Messages never contain secrets."""
from __future__ import annotations


class AppError(Exception):
    status_code = 500
    code = "internal_error"

    def __init__(self, message: str, *, code: str | None = None, status_code: int | None = None,
                 details: object | None = None, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code:
            self.code = code
        if status_code:
            self.status_code = status_code
        self.details = details
        self.retry_after = retry_after


class ConfigurationError(AppError):
    """A required key or setting is missing or invalid."""
    status_code = 503
    code = "not_configured"


class UpstreamError(AppError):
    """Claude or the search provider failed."""
    status_code = 502
    code = "upstream_error"


class InvalidAIResponseError(UpstreamError):
    code = "ai_invalid_response"


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"


class BusyError(AppError):
    status_code = 503
    code = "busy"


class ResearchTimeoutError(AppError):
    status_code = 504
    code = "research_timeout"
