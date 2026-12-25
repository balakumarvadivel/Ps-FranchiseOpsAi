"""
Phase 4.7 Connector Provider Registry & Adapters
--------------------------------------------------
Explicit allowlisted registry of connector providers (ZERO dynamic imports,
ZERO eval/exec, ZERO fabricated connections).

Implemented providers:
1. `generic_rest`        — real httpx REST adapter with SSRF redirect revalidation,
                           bounded retries, timeouts, 429 handling, masked auth.
2. `generic_webhook`     — inbound HMAC-SHA256 webhook receiver definition.
3. `smtp_email`          — wraps existing `app.services.email_service.send_email()`;
                           honestly reports `not_configured` when SMTP env vars absent.
4. `pos_inventory_base`  — normalized POS/Inventory contract adapter (honestly
                           reports `not_connected` until real vendor credentials &
                           endpoint are configured).
5. `hr_workforce_base`   — normalized HR/Workforce contract adapter (honestly
                           reports `not_connected` until real vendor credentials &
                           endpoint are configured).
"""
import base64
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

import httpcore
import httpx
from pydantic import BaseModel, ConfigDict, Field

# Prevent httpx/httpcore from logging full outbound URLs (which may contain query
# tokens) at INFO level in production logs.
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

from app.config import settings
from app.services.connector_security import (
    MAX_RESPONSE_BYTES,
    ConnectorSecurityError,
    mask_url_for_display,
    resolve_credential_ref,
    resolve_redirect_and_validate,
    safe_origin,
    validate_and_resolve_outbound_url,
)

DEFAULT_HTTP_TIMEOUT_SECONDS = 10.0
MAX_HTTP_TIMEOUT_SECONDS = 30.0
MAX_REDIRECT_HOPS = 3
MAX_RETRY_ATTEMPTS = 2
ALLOWED_HTTP_METHODS = frozenset({"GET", "POST", "HEAD"})
_BLOCKED_CUSTOM_HEADERS = frozenset({
    "host", "content-length", "transfer-encoding", "connection",
    "te", "upgrade", "keep-alive", "proxy-authorization", "cookie",
})
_SENSITIVE_REDIRECT_HEADERS = frozenset({
    "authorization", "proxy-authorization", "cookie", "x-api-key",
    "x-auth-token", "apikey", "api-key",
})


# --- Normalized External Entity Contracts -----------------------------------

class NormalizedProduct(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(..., min_length=1, max_length=120)
    sku: str = Field(..., min_length=1, max_length=50)
    name: str = Field(..., min_length=1, max_length=150)
    category: str = Field(..., min_length=1, max_length=100)
    unit_price: Decimal = Field(..., ge=0)
    cost_price: Decimal = Field(default=Decimal("0.00"), ge=0)
    reorder_level: int = Field(default=20, ge=0)
    updated_at: Optional[datetime] = None


class NormalizedInventory(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(..., min_length=1, max_length=120)
    sku: str = Field(..., min_length=1, max_length=50)
    quantity: int = Field(..., ge=0)
    warehouse_status: Optional[str] = Field(None, pattern="^(in_stock|low_stock|out_of_stock|overstock)$")
    updated_at: Optional[datetime] = None


class NormalizedSupplier(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(..., min_length=1, max_length=120)
    name: str = Field(..., min_length=1, max_length=150)
    contact_person: Optional[str] = Field(None, max_length=100)
    phone: Optional[str] = Field(None, max_length=20)
    email: Optional[str] = Field(None, max_length=150)
    updated_at: Optional[datetime] = None


class NormalizedEmployee(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(..., min_length=1, max_length=120)
    full_name: str = Field(..., min_length=1, max_length=150)
    designation: Optional[str] = Field(None, max_length=100)
    status: str = Field(default="active", pattern="^(active|on_leave|resigned)$")
    updated_at: Optional[datetime] = None


class NormalizedShift(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(..., min_length=1, max_length=120)
    employee_external_id: str = Field(..., min_length=1, max_length=120)
    shift_date: str = Field(..., pattern=r"^\d{4}-\d{2}-\d{2}$")
    start_time: str = Field(..., pattern=r"^\d{2}:\d{2}(:\d{2})?$")
    end_time: str = Field(..., pattern=r"^\d{2}:\d{2}(:\d{2})?$")
    status: str = Field(default="scheduled", pattern="^(scheduled|completed|missed|cancelled)$")


class NormalizedSale(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(..., min_length=1, max_length=120)
    sku: str = Field(..., min_length=1, max_length=50)
    quantity: int = Field(..., ge=1)
    unit_price: Decimal = Field(..., ge=0)
    total_amount: Decimal = Field(..., ge=0)
    discount: Decimal = Field(default=Decimal("0.00"), ge=0)
    sale_date: Optional[datetime] = None


class NormalizedPurchaseOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(..., min_length=1, max_length=120)
    po_number: str = Field(..., min_length=1, max_length=40)
    status: str = Field(..., min_length=1, max_length=40)
    currency: str = Field(default="INR", pattern="^[A-Z]{3}$")
    total_cost: Decimal = Field(..., ge=0)
    updated_at: Optional[datetime] = None


class NormalizedOutlet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    external_id: str = Field(..., min_length=1, max_length=120)
    name: str = Field(..., min_length=1, max_length=150)
    code: str = Field(..., min_length=1, max_length=40)
    region: Optional[str] = Field(None, max_length=100)
    city: Optional[str] = Field(None, max_length=100)


# --- Adapter Result Types ---------------------------------------------------

@dataclass
class AdapterCheckResult:
    success: bool
    health_status: str  # healthy | degraded | unhealthy | not_configured
    status_code: Optional[int] = None
    duration_ms: float = 0.0
    error_category: Optional[str] = None
    diagnostic_summary: str = ""
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class AdapterSyncPayload:
    success: bool
    records: list[dict[str, Any]] = field(default_factory=list)
    next_cursor: Optional[str] = None
    status_code: Optional[int] = None
    duration_ms: float = 0.0
    error_category: Optional[str] = None
    error_summary: Optional[str] = None


# --- Adapter Base -----------------------------------------------------------

class BaseConnectorAdapter:
    provider_type: str = ""
    display_name: str = ""
    category: str = ""
    description: str = ""
    auth_methods: tuple[str, ...] = ("none",)
    credential_slots: tuple[str, ...] = ()
    capabilities: tuple[str, ...] = ()
    supported_entities: tuple[str, ...] = ()
    config_fields: tuple[str, ...] = ()
    external_vendor_status: str = "contract_only"  # real_transport | contract_only

    def metadata(self) -> dict[str, Any]:
        return {
            "provider_type": self.provider_type,
            "display_name": self.display_name,
            "category": self.category,
            "description": self.description,
            "auth_methods": list(self.auth_methods),
            "credential_slots": list(self.credential_slots),
            "capabilities": list(self.capabilities),
            "supported_entities": list(self.supported_entities),
            "config_fields": list(self.config_fields),
            "external_vendor_status": self.external_vendor_status,
        }

    def build_auth_headers(self, auth_method: str, config: dict[str, Any], cred_refs: dict[str, str]) -> dict[str, str]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if auth_method == "bearer_env":
            tok = resolve_credential_ref(cred_refs.get("api_token"))
            if tok:
                headers["Authorization"] = f"Bearer {tok}"
        elif auth_method == "api_key_header_env":
            key = resolve_credential_ref(cred_refs.get("api_key"))
            header_name = str(config.get("auth_header_name") or "X-API-Key").strip()
            if (
                key
                and header_name
                and not any(ch in header_name for ch in ("\r", "\n", ":"))
                and header_name.lower() not in _BLOCKED_CUSTOM_HEADERS
            ):
                headers[header_name] = key
        return headers

    def test_connection(
        self,
        *,
        config: dict[str, Any],
        auth_method: str,
        cred_refs: dict[str, str],
        allow_insecure_http: bool = False,
        allow_private_network: bool = False,
    ) -> AdapterCheckResult:
        raise NotImplementedError

    def fetch_records(
        self,
        *,
        entity_type: str,
        config: dict[str, Any],
        auth_method: str,
        cred_refs: dict[str, str],
        cursor: Optional[str] = None,
        allow_insecure_http: bool = False,
        allow_private_network: bool = False,
    ) -> AdapterSyncPayload:
        return AdapterSyncPayload(
            success=False,
            error_category="not_supported",
            error_summary=f"Provider '{self.provider_type}' does not implement automated sync for '{entity_type}'.",
        )


class _PinnedIPNetworkBackend(httpcore.SyncBackend):
    """
    `httpcore` network backend that pins outbound TCP connections strictly to
    the pre-validated IP literal list produced by `validate_and_resolve_outbound_url`.

    Because `httpcore` still receives the original hostname on its origin object,
    TLS SNI, TLS certificate hostname verification, and HTTP `Host` header all
    remain bound to the original hostname while ZERO second DNS lookup occurs
    at connect time (eliminating DNS rebinding TOCTOU).
    """

    def __init__(self, expected_host: str, approved_ips: list[str]) -> None:
        super().__init__()
        self._expected_host = expected_host.strip().lower().rstrip(".")
        self._approved_ips = list(approved_ips)

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: Optional[float] = None,
        local_address: Optional[str] = None,
        socket_options: Optional[Any] = None,
    ) -> httpcore.NetworkStream:
        normalized_host = host.strip().lower().rstrip(".")
        if normalized_host != self._expected_host:
            raise httpcore.ConnectError(
                f"Pinned transport refused unexpected host '{normalized_host}'."
            )
        if not self._approved_ips:
            raise httpcore.ConnectError("No approved IP addresses available for pinned connection.")

        last_exc: Optional[Exception] = None
        for ip_literal in self._approved_ips:
            try:
                return super().connect_tcp(
                    ip_literal,
                    port,
                    timeout=timeout,
                    local_address=local_address,
                    socket_options=socket_options,
                )
            except (httpcore.ConnectError, httpcore.ConnectTimeout, OSError) as exc:
                last_exc = exc
        if last_exc is not None:
            raise last_exc
        raise httpcore.ConnectError("Failed to connect to any approved IP address.")


def _build_pinned_client(
    *,
    expected_host: str,
    approved_ips: list[str],
    timeout_seconds: float,
) -> httpx.Client:
    """
    Builds a per-hop isolated `httpx.Client` with:
    - TLS verification strictly enabled (`verify=True`, never disabled).
    - Proxy environment vars ignored (`trust_env=False`) to prevent SSRF bypass.
    - Automatic redirects disabled (`follow_redirects=False`).
    - TCP connections pinned to `approved_ips` via `_PinnedIPNetworkBackend`.
    """
    backend = _PinnedIPNetworkBackend(expected_host, approved_ips)
    transport = httpx.HTTPTransport(verify=True, trust_env=False, retries=0)
    # Replace the underlying pool with an identical pool bound to our pinned backend.
    transport._pool = httpcore.ConnectionPool(
        ssl_context=transport._pool._ssl_context,
        max_connections=2,
        max_keepalive_connections=0,
        http1=True,
        http2=False,
        retries=0,
        network_backend=backend,
    )
    return httpx.Client(
        timeout=timeout_seconds,
        follow_redirects=False,
        trust_env=False,
        verify=True,
        transport=transport,
    )


def _strip_sensitive_headers_for_redirect(
    headers: dict[str, str],
    extra_sensitive: Optional[set[str]] = None,
) -> dict[str, str]:
    extra = {h.lower() for h in (extra_sensitive or set())}
    return {
        k: v
        for k, v in headers.items()
        if (
            k.lower() not in _SENSITIVE_REDIRECT_HEADERS
            and k.lower() not in extra
            and "secret" not in k.lower()
            and "token" not in k.lower()
            and "api-key" not in k.lower()
        )
    }


def _read_bounded_response(resp: httpx.Response, max_bytes: int = MAX_RESPONSE_BYTES) -> tuple[Optional[bytes], Optional[str]]:
    """Reads a streaming response body up to `max_bytes`, failing closed if exceeded."""
    content_length = resp.headers.get("content-length")
    if content_length:
        try:
            if int(content_length) > max_bytes:
                return None, f"Upstream response exceeds max allowed size ({max_bytes} bytes)."
        except ValueError:
            pass
    chunks: list[bytes] = []
    total = 0
    for chunk in resp.iter_bytes():
        total += len(chunk)
        if total > max_bytes:
            return None, f"Upstream response exceeds max allowed size ({max_bytes} bytes)."
        chunks.append(chunk)
    return b"".join(chunks), None


def _parse_bounded_timeout(raw: Any) -> float:
    if raw is None:
        return DEFAULT_HTTP_TIMEOUT_SECONDS
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return DEFAULT_HTTP_TIMEOUT_SECONDS
    return max(1.0, min(val, MAX_HTTP_TIMEOUT_SECONDS))


def _parse_bounded_retries(raw: Any, default: int = 1) -> int:
    if raw is None:
        return max(0, min(default, MAX_RETRY_ATTEMPTS))
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return max(0, min(default, MAX_RETRY_ATTEMPTS))
    return max(0, min(val, MAX_RETRY_ATTEMPTS))


def _safe_http_request(
    *,
    method: str,
    url: str,
    headers: dict[str, str],
    params: Optional[dict[str, Any]] = None,
    json_body: Optional[dict[str, Any]] = None,
    allowed_hosts: Optional[list[str]] = None,
    auth_header_name: Optional[str] = None,
    timeout_seconds: float = DEFAULT_HTTP_TIMEOUT_SECONDS,
    max_retries: int = MAX_RETRY_ATTEMPTS,
    max_response_bytes: int = MAX_RESPONSE_BYTES,
    allow_insecure_http: bool = False,
    allow_private_network: bool = False,
) -> tuple[Optional[httpx.Response], Optional[str], Optional[str], float]:
    """
    Executes an outbound HTTP request with:
    - Single-shot DNS validation + IP-pinned TCP transport (eliminates DNS rebinding TOCTOU).
    - Full TLS certificate verification & SNI preserved against the original hostname.
    - `trust_env=False` (no proxy env-var bypass) and isolated per-hop connection pool.
    - Redirect target SSRF revalidation + cross-origin credential header stripping.
    - Streaming bounded response size (`MAX_RESPONSE_BYTES`).
    - Explicit method allowlist, bounded timeout/retries, and masked error messages.
    """
    verb = method.upper()
    if verb not in ALLOWED_HTTP_METHODS:
        return None, "invalid_method", f"HTTP method '{verb}' is not allowed.", 0.0

    bounded_timeout = _parse_bounded_timeout(timeout_seconds)
    bounded_retries = _parse_bounded_retries(max_retries, default=MAX_RETRY_ATTEMPTS)
    t0 = time.perf_counter()

    try:
        init_url, init_host, _init_port, init_ips = validate_and_resolve_outbound_url(
            url,
            allowed_hosts=allowed_hosts,
            allow_insecure_http=allow_insecure_http,
            allow_private_network=allow_private_network,
        )
    except ConnectorSecurityError as exc:
        return None, "ssrf_blocked", str(exc), round((time.perf_counter() - t0) * 1000, 2)

    extra_sensitive = {auth_header_name.strip().lower()} if auth_header_name else set()
    last_err: Optional[str] = None
    last_cat: Optional[str] = None

    for attempt in range(bounded_retries + 1):
        req_url, req_host, req_ips = init_url, init_host, init_ips
        req_headers = dict(headers)
        req_method = verb
        req_params = params
        req_json = json_body
        prev_origin = safe_origin(req_url)

        try:
            for _hop in range(MAX_REDIRECT_HOPS + 1):
                with _build_pinned_client(
                    expected_host=req_host,
                    approved_ips=req_ips,
                    timeout_seconds=bounded_timeout,
                ) as client:
                    with client.stream(req_method, req_url, headers=req_headers, params=req_params, json=req_json) as stream_resp:
                        status_code = stream_resp.status_code
                        if status_code in (301, 302, 303, 307, 308):
                            loc = stream_resp.headers.get("location")
                            try:
                                next_url, next_host, _next_port, next_ips = resolve_redirect_and_validate(
                                    req_url,
                                    loc or "",
                                    allowed_hosts=allowed_hosts,
                                    allow_insecure_http=allow_insecure_http,
                                    allow_private_network=allow_private_network,
                                )
                            except ConnectorSecurityError as sec_exc:
                                return None, "ssrf_redirect_blocked", str(sec_exc), round((time.perf_counter() - t0) * 1000, 2)

                            next_origin = safe_origin(next_url)
                            if next_origin != prev_origin or (prev_origin[0] == "https" and next_origin[0] == "http"):
                                req_headers = _strip_sensitive_headers_for_redirect(req_headers, extra_sensitive)
                            if status_code == 303 and req_method not in ("GET", "HEAD"):
                                req_method = "GET"
                                req_json = None
                            req_url, req_host, req_ips = next_url, next_host, next_ips
                            prev_origin = next_origin
                            req_params = None
                            redirected = True
                        else:
                            body_bytes, size_err = _read_bounded_response(stream_resp, max_response_bytes)
                            if size_err is not None:
                                return None, "response_too_large", size_err, round((time.perf_counter() - t0) * 1000, 2)
                            resp = httpx.Response(
                                status_code=status_code,
                                headers=stream_resp.headers,
                                content=body_bytes or b"",
                                request=stream_resp.request,
                            )
                            redirected = False
                if redirected:
                    continue
                break
            else:
                return None, "too_many_redirects", f"Exceeded {MAX_REDIRECT_HOPS} redirect hops.", round((time.perf_counter() - t0) * 1000, 2)

            if resp.status_code == 429 and attempt < bounded_retries:
                try:
                    retry_after = min(max(0.0, float(resp.headers.get("Retry-After", "0.2") or 0.2)), 1.0)
                except ValueError:
                    retry_after = 0.2
                time.sleep(retry_after)
                last_cat, last_err = "rate_limited", f"HTTP 429 from {mask_url_for_display(req_url)}"
                continue
            if resp.status_code >= 500 and attempt < bounded_retries:
                time.sleep(0.15 * (attempt + 1))
                last_cat, last_err = "upstream_5xx", f"HTTP {resp.status_code} from {mask_url_for_display(req_url)}"
                continue

            return resp, None, None, round((time.perf_counter() - t0) * 1000, 2)
        except httpx.TimeoutException:
            # Do not echo raw exception text (it can include URL query parameters).
            last_cat = "timeout"
            last_err = f"Request to {mask_url_for_display(req_url)} timed out after {bounded_timeout}s."
        except httpx.RequestError as exc:
            last_cat = "network_error"
            last_err = f"Network error contacting {mask_url_for_display(req_url)}: {type(exc).__name__}"

        if attempt < bounded_retries:
            time.sleep(0.1 * (attempt + 1))

    return None, last_cat or "request_failed", last_err or "Outbound request failed.", round((time.perf_counter() - t0) * 1000, 2)


# --- Concrete Adapters ------------------------------------------------------

class GenericRestAdapter(BaseConnectorAdapter):
    provider_type = "generic_rest"
    display_name = "Generic REST API Connector"
    category = "rest_api"
    description = "Secure outbound HTTPS REST connector with SSRF protection, host allowlisting, redirect validation, and env-ref authentication."
    auth_methods = ("none", "bearer_env", "api_key_header_env", "basic_env")
    credential_slots = ("api_token", "api_key", "username", "password")
    capabilities = ("health_check", "connection_test", "sync_inventory", "sync_products", "outbound_request")
    supported_entities = ("inventory", "products", "sales", "employees")
    config_fields = ("base_url", "health_path", "sync_paths", "allowed_hosts", "auth_header_name", "timeout_seconds", "max_retries")
    external_vendor_status = "real_transport"

    def _build_auth(
        self,
        auth_method: str,
        config: dict[str, Any],
        cred_refs: dict[str, str],
    ) -> tuple[dict[str, str], Optional[str]]:
        headers = self.build_auth_headers(auth_method, config, cred_refs)
        if auth_method == "basic_env":
            u = resolve_credential_ref(cred_refs.get("username"))
            p = resolve_credential_ref(cred_refs.get("password"))
            if not (u and p):
                return headers, "Basic auth username/password credential references are missing or unset in environment."
            tok = base64.b64encode(f"{u}:{p}".encode("utf-8")).decode("ascii")
            headers["Authorization"] = f"Basic {tok}"
        elif auth_method == "bearer_env" and "Authorization" not in headers:
            return headers, "Bearer token credential reference is missing or unset in environment."
        elif auth_method == "api_key_header_env":
            header_name = str(config.get("auth_header_name") or "X-API-Key").strip()
            if header_name not in headers:
                return headers, "API key credential reference is missing or unset in environment."
        return headers, None

    def test_connection(
        self,
        *,
        config: dict[str, Any],
        auth_method: str,
        cred_refs: dict[str, str],
        allow_insecure_http: bool = False,
        allow_private_network: bool = False,
    ) -> AdapterCheckResult:
        base_url = str(config.get("base_url") or "").strip()
        if not base_url:
            return AdapterCheckResult(
                success=False,
                health_status="not_configured",
                error_category="missing_config",
                diagnostic_summary="Connector config is missing 'base_url'.",
            )
        health_path = str(config.get("health_path") or "/health").strip()
        if not health_path.startswith("/"):
            health_path = "/" + health_path
        url = base_url.rstrip("/") + health_path
        allowed_hosts = config.get("allowed_hosts") if isinstance(config.get("allowed_hosts"), list) else None
        headers, cred_err = self._build_auth(auth_method, config, cred_refs)
        if cred_err:
            return AdapterCheckResult(
                success=False,
                health_status="not_configured",
                error_category="missing_credential",
                diagnostic_summary=cred_err,
            )

        resp, err_cat, err_msg, duration_ms = _safe_http_request(
            method="GET",
            url=url,
            headers=headers,
            allowed_hosts=allowed_hosts,
            auth_header_name=str(config.get("auth_header_name") or "X-API-Key").strip(),
            timeout_seconds=_parse_bounded_timeout(config.get("timeout_seconds")),
            max_retries=_parse_bounded_retries(config.get("max_retries"), default=1),
            allow_insecure_http=allow_insecure_http,
            allow_private_network=allow_private_network,
        )
        if err_cat or resp is None:
            return AdapterCheckResult(
                success=False,
                health_status="unhealthy",
                duration_ms=duration_ms,
                error_category=err_cat or "network_error",
                diagnostic_summary=err_msg or "Connection test failed.",
            )

        ok = 200 <= resp.status_code < 300
        return AdapterCheckResult(
            success=ok,
            health_status="healthy" if ok else ("degraded" if resp.status_code == 429 else "unhealthy"),
            status_code=resp.status_code,
            duration_ms=duration_ms,
            error_category=None if ok else f"http_{resp.status_code}",
            diagnostic_summary=f"GET {mask_url_for_display(url)} returned HTTP {resp.status_code}.",
        )

    def fetch_records(
        self,
        *,
        entity_type: str,
        config: dict[str, Any],
        auth_method: str,
        cred_refs: dict[str, str],
        cursor: Optional[str] = None,
        allow_insecure_http: bool = False,
        allow_private_network: bool = False,
    ) -> AdapterSyncPayload:
        base_url = str(config.get("base_url") or "").strip()
        if not base_url:
            return AdapterSyncPayload(
                success=False, error_category="missing_config", error_summary="Missing 'base_url'.",
            )
        sync_paths = config.get("sync_paths") if isinstance(config.get("sync_paths"), dict) else {}
        path = str(sync_paths.get(entity_type) or f"/{entity_type}").strip()
        if not path.startswith("/"):
            path = "/" + path
        url = base_url.rstrip("/") + path
        allowed_hosts = config.get("allowed_hosts") if isinstance(config.get("allowed_hosts"), list) else None
        headers, cred_err = self._build_auth(auth_method, config, cred_refs)
        if cred_err:
            return AdapterSyncPayload(
                success=False, error_category="missing_credential", error_summary=cred_err,
            )
        params = {"cursor": cursor} if cursor else None

        resp, err_cat, err_msg, duration_ms = _safe_http_request(
            method="GET",
            url=url,
            headers=headers,
            params=params,
            allowed_hosts=allowed_hosts,
            auth_header_name=str(config.get("auth_header_name") or "X-API-Key").strip(),
            timeout_seconds=_parse_bounded_timeout(config.get("timeout_seconds")),
            max_retries=_parse_bounded_retries(config.get("max_retries"), default=1),
            allow_insecure_http=allow_insecure_http,
            allow_private_network=allow_private_network,
        )
        if err_cat or resp is None:
            return AdapterSyncPayload(
                success=False, duration_ms=duration_ms,
                error_category=err_cat or "network_error", error_summary=err_msg,
            )
        if not (200 <= resp.status_code < 300):
            return AdapterSyncPayload(
                success=False, status_code=resp.status_code, duration_ms=duration_ms,
                error_category=f"http_{resp.status_code}",
                error_summary=f"Upstream returned HTTP {resp.status_code}.",
            )
        try:
            body = resp.json()
        except ValueError:
            return AdapterSyncPayload(
                success=False, status_code=resp.status_code, duration_ms=duration_ms,
                error_category="invalid_json", error_summary="Upstream response was not valid JSON.",
            )
        if isinstance(body, dict):
            records = body.get("records") if isinstance(body.get("records"), list) else body.get("items", [])
            next_cursor = body.get("next_cursor")
        elif isinstance(body, list):
            records = body
            next_cursor = None
        else:
            return AdapterSyncPayload(
                success=False, status_code=resp.status_code, duration_ms=duration_ms,
                error_category="invalid_schema", error_summary="Expected JSON object or list of records.",
            )
        return AdapterSyncPayload(
            success=True,
            records=[r for r in records if isinstance(r, dict)],
            next_cursor=str(next_cursor) if next_cursor is not None else None,
            status_code=resp.status_code,
            duration_ms=duration_ms,
        )


class GenericWebhookAdapter(BaseConnectorAdapter):
    provider_type = "generic_webhook"
    display_name = "Inbound Webhook Connector"
    category = "webhook"
    description = "Receives signed external webhook events (HMAC-SHA256 + timestamp freshness + replay/idempotency protection) and routes safe events into the agent dispatcher."
    auth_methods = ("hmac_sha256_env",)
    credential_slots = ("webhook_secret",)
    capabilities = ("inbound_webhook", "hmac_verification", "event_routing")
    supported_entities = ("events",)
    config_fields = ("allowed_event_types", "timestamp_tolerance_seconds")
    external_vendor_status = "real_transport"

    def test_connection(
        self,
        *,
        config: dict[str, Any],
        auth_method: str,
        cred_refs: dict[str, str],
        allow_insecure_http: bool = False,
        allow_private_network: bool = False,
    ) -> AdapterCheckResult:
        t0 = time.perf_counter()
        secret_ref = cred_refs.get("webhook_secret")
        if not secret_ref:
            return AdapterCheckResult(
                success=False,
                health_status="not_configured",
                duration_ms=round((time.perf_counter() - t0) * 1000, 2),
                error_category="missing_credential_ref",
                diagnostic_summary="Attach a 'webhook_secret' env var reference before enabling webhook ingestion.",
            )
        secret_val = resolve_credential_ref(secret_ref)
        if not secret_val:
            return AdapterCheckResult(
                success=False,
                health_status="not_configured",
                duration_ms=round((time.perf_counter() - t0) * 1000, 2),
                error_category="missing_credential",
                diagnostic_summary=f"Environment variable '{secret_ref}' is not set.",
            )
        return AdapterCheckResult(
            success=True,
            health_status="healthy",
            duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            diagnostic_summary=f"Inbound HMAC-SHA256 webhook ready (secret ref '{secret_ref}' resolved).",
        )


class SmtpEmailAdapter(BaseConnectorAdapter):
    provider_type = "smtp_email"
    display_name = "SMTP Email Notification Gateway"
    category = "email"
    description = "Wraps the built-in SMTP email service (app.services.email_service). Honestly reports not_configured when SMTP environment settings are absent."
    auth_methods = ("smtp_env",)
    credential_slots = ("password",)
    capabilities = ("send_email", "health_check")
    supported_entities = ("notifications",)
    config_fields = ("from_email", "use_tls")
    external_vendor_status = "real_transport"

    def test_connection(
        self,
        *,
        config: dict[str, Any],
        auth_method: str,
        cred_refs: dict[str, str],
        allow_insecure_http: bool = False,
        allow_private_network: bool = False,
    ) -> AdapterCheckResult:
        t0 = time.perf_counter()
        if not settings.email_configured:
            return AdapterCheckResult(
                success=False,
                health_status="not_configured",
                duration_ms=round((time.perf_counter() - t0) * 1000, 2),
                error_category="smtp_not_configured",
                diagnostic_summary="SMTP is not configured (set SMTP_HOST, SMTP_USERNAME, SMTP_PASSWORD in environment). No test email was sent.",
            )
        return AdapterCheckResult(
            success=True,
            health_status="healthy",
            duration_ms=round((time.perf_counter() - t0) * 1000, 2),
            diagnostic_summary=f"SMTP environment configured for host '{settings.SMTP_HOST}:{settings.SMTP_PORT}'.",
        )


class PosInventoryBaseAdapter(BaseConnectorAdapter):
    provider_type = "pos_inventory_base"
    display_name = "POS & Inventory Connector (Contract)"
    category = "pos_inventory"
    description = "Normalized contract adapter for external POS/ERP inventory & sales feeds. Reports not_connected until a vendor adapter and credentials are configured."
    auth_methods = ("bearer_env", "api_key_header_env", "hmac_sha256_env")
    credential_slots = ("api_token", "api_key", "webhook_secret")
    capabilities = ("contract_only", "normalized_products", "normalized_inventory", "normalized_sales")
    supported_entities = ("products", "inventory", "sales", "suppliers", "purchase_orders")
    config_fields = ("base_url", "allowed_hosts", "sync_paths", "outlet_external_map")
    external_vendor_status = "contract_only"

    def test_connection(
        self,
        *,
        config: dict[str, Any],
        auth_method: str,
        cred_refs: dict[str, str],
        allow_insecure_http: bool = False,
        allow_private_network: bool = False,
    ) -> AdapterCheckResult:
        return AdapterCheckResult(
            success=False,
            health_status="not_configured",
            error_category="vendor_not_connected",
            diagnostic_summary="POS/Inventory vendor adapter is a contract-only base. Configure a real vendor implementation or use generic_rest with verified endpoints.",
        )


class HrWorkforceBaseAdapter(BaseConnectorAdapter):
    provider_type = "hr_workforce_base"
    display_name = "HR & Workforce Connector (Contract)"
    category = "hr_workforce"
    description = "Normalized contract adapter for external HRIS/attendance/shift feeds. Reports not_connected until a vendor adapter and credentials are configured."
    auth_methods = ("bearer_env", "api_key_header_env", "hmac_sha256_env")
    credential_slots = ("api_token", "api_key", "webhook_secret")
    capabilities = ("contract_only", "normalized_employees", "normalized_shifts")
    supported_entities = ("employees", "shifts")
    config_fields = ("base_url", "allowed_hosts", "sync_paths", "outlet_external_map")
    external_vendor_status = "contract_only"

    def test_connection(
        self,
        *,
        config: dict[str, Any],
        auth_method: str,
        cred_refs: dict[str, str],
        allow_insecure_http: bool = False,
        allow_private_network: bool = False,
    ) -> AdapterCheckResult:
        return AdapterCheckResult(
            success=False,
            health_status="not_configured",
            error_category="vendor_not_connected",
            diagnostic_summary="HR/Workforce vendor adapter is a contract-only base. Configure a real vendor implementation or use generic_rest with verified endpoints.",
        )


# Explicit Allowlisted Registry (no dynamic imports)
CONNECTOR_REGISTRY: dict[str, BaseConnectorAdapter] = {
    "generic_rest": GenericRestAdapter(),
    "generic_webhook": GenericWebhookAdapter(),
    "smtp_email": SmtpEmailAdapter(),
    "pos_inventory_base": PosInventoryBaseAdapter(),
    "hr_workforce_base": HrWorkforceBaseAdapter(),
}


def get_adapter(provider_type: str) -> BaseConnectorAdapter:
    adapter = CONNECTOR_REGISTRY.get(provider_type)
    if adapter is None:
        raise ValueError(f"Unsupported provider_type '{provider_type}'. Allowed: {sorted(CONNECTOR_REGISTRY)}")
    return adapter


def list_provider_metadata() -> list[dict[str, Any]]:
    return [adapter.metadata() for adapter in CONNECTOR_REGISTRY.values()]
