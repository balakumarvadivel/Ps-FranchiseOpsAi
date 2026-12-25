import json
import logging
import re
import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from app.config import settings

logger = logging.getLogger("franchiseops")
logging.basicConfig(
    level=getattr(logging, settings.LOG_LEVEL.upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(message)s",
)

_SENSITIVE_PARAM_RE = re.compile(r"(token|password|secret|authorization|key)=[^&]+", re.IGNORECASE)


def redact_sensitive(text: str) -> str:
    return _SENSITIVE_PARAM_RE.sub(r"\1=[REDACTED]", text)


class RequestLoggingMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        req_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
        request.state.request_id = req_id
        start = time.perf_counter()
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)

        # Correlation & security headers
        response.headers["X-Request-ID"] = req_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = "geolocation=(), microphone=(), camera=()"
        if settings.is_production:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        safe_path = redact_sensitive(request.url.path)
        if settings.LOG_FORMAT.lower() == "json":
            logger.info(json.dumps({
                "request_id": req_id,
                "method": request.method,
                "path": safe_path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
            }))
        else:
            logger.info(
                f"{request.method} {safe_path} -> {response.status_code} ({duration_ms}ms) [req={req_id}]"
            )
        return response
