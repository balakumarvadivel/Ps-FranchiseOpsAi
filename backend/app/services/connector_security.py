"""
Phase 4.7 Connector Security Primitives
-----------------------------------------
Defense-in-depth security controls for external connectors:
1. Outbound SSRF protection (`validate_outbound_url`):
   - HTTPS-only by default (opt-in insecure HTTP strictly for controlled tests/dev).
   - Hostname allowlist enforcement when configured.
   - DNS resolution rejecting loopback, private (RFC1918), link-local
     (including AWS/GCP/Azure metadata `169.254.169.254`), multicast, reserved,
     and unspecified IPv4/IPv6 addresses unless `allow_private_network=True`.
   - Safe redirect target revalidation helper.
2. Indirect credential references (`validate_credential_ref_key`,
   `resolve_credential_ref`):
   - Stores and resolves ONLY environment variable names (`^[A-Z][A-Z0-9_]{2,80}$`).
   - Reads `os.environ.get(ref)` strictly at execution time.
   - Never returns raw secrets in API responses, audit entries, or logs.
3. Plaintext secret rejection (`reject_plaintext_secrets_in_config`):
   - Recursively inspects connector configuration dictionaries and rejects
     keys or values resembling raw credentials, tokens, passwords, or private keys.
4. Inbound webhook HMAC-SHA256 verification:
   - Constant-time digest comparison (`hmac.compare_digest`).
   - Timestamp freshness window check (default +/- 300s) against replay attacks.
   - Payload byte-size limit (default 256 KB).
"""
import hashlib
import hmac
import ipaddress
import math
import os
import re
import socket
import time
from typing import Any, Optional
from urllib.parse import urljoin, urlparse

from app.services.realtime import SENSITIVE_KEYS

CREDENTIAL_REF_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,80}$")

# Additional secret-like config key patterns beyond `SENSITIVE_KEYS`.
_SECRET_KEY_TOKENS = frozenset({
    "password", "passwd", "pwd", "passphrase", "secret", "api_key", "apikey",
    "access_token", "refresh_token", "auth_token", "bearer_token", "client_secret",
    "private_key", "webhook_secret", "signing_secret", "smtp_password",
    "authorization", "credential", "x-api-key", "x-auth-token", "dsn",
    "connection_string", "jwt", "session_token",
})

# Keys explicitly allowed because they hold indirect reference names, not raw secrets.
_ALLOWED_REF_KEYS = frozenset({
    "credential_ref", "secret_ref", "token_ref", "api_key_ref", "webhook_secret_ref",
    "username_ref", "password_ref", "auth_header_name", "auth_method", "header_name",
})

FORBIDDEN_CREDENTIAL_REFS = frozenset({
    "SECRET_KEY",
    "DATABASE_URL",
    "TEST_DATABASE_URL",
    "TEST_PG_URL",
    "SQLALCHEMY_DATABASE_URL",
    "REDIS_URL",
    "PGPASSWORD",
    "POSTGRES_PASSWORD",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "GOOGLE_APPLICATION_CREDENTIALS",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "SMTP_PASSWORD",
    "SMTP_USERNAME",
    "PATH",
    "HOME",
    "USERPROFILE",
})

_JWT_RE = re.compile(r"^eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}$")
_BLOCKED_HOSTNAMES = frozenset({
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata.goog",
    "metadata",
    "ip6-localhost",
    "ip6-loopback",
})

# Non-routable / special-use ranges in addition to Python's built-in flags.
_EXTRA_DISALLOWED_NETWORKS = (
    ipaddress.ip_network("100.64.0.0/10"),   # RFC 6598 CGNAT
    ipaddress.ip_network("198.18.0.0/15"),   # RFC 2544 benchmarking
    ipaddress.ip_network("192.0.0.0/24"),    # RFC 6890 IETF protocol assignments
    ipaddress.ip_network("192.0.2.0/24"),    # TEST-NET-1
    ipaddress.ip_network("198.51.100.0/24"), # TEST-NET-2
    ipaddress.ip_network("203.0.113.0/24"),  # TEST-NET-3
    ipaddress.ip_network("240.0.0.0/4"),     # Reserved
)

MAX_WEBHOOK_PAYLOAD_BYTES = 256 * 1024  # 256 KB
MAX_RESPONSE_BYTES = 5 * 1024 * 1024    # 5 MB hard cap on outbound HTTP response bodies
DEFAULT_WEBHOOK_TOLERANCE_SECONDS = 300  # +/- 5 minutes
CLOUD_METADATA_IPS = frozenset({
    "169.254.169.254",
    "100.100.100.200",
    "fd00:ec2::254",
})


class ConnectorSecurityError(ValueError):
    """Raised when an outbound URL, credential ref, config, or webhook fails security validation."""


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if str(ip_obj) in CLOUD_METADATA_IPS:
        return True
    if isinstance(ip_obj, ipaddress.IPv6Address):
        if ip_obj.ipv4_mapped is not None:
            return _is_disallowed_ip(ip_obj.ipv4_mapped)
        if ip_obj.sixtofour is not None and _is_disallowed_ip(ip_obj.sixtofour):
            return True
        if ip_obj.teredo is not None:
            server_ip, client_ip = ip_obj.teredo
            if _is_disallowed_ip(server_ip) or _is_disallowed_ip(client_ip):
                return True
        if ip_obj.is_site_local:
            return True
    else:
        for net in _EXTRA_DISALLOWED_NETWORKS:
            if ip_obj in net:
                return True
    return bool(
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def _parse_ip_strict(ip_str: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address:
    """Strictly parses an IP string, rejecting IPv6 zone/scope IDs and malformed values."""
    if not ip_str or "%" in ip_str:
        raise ConnectorSecurityError(f"Disallowed or zone-scoped address '{ip_str}'.")
    try:
        return ipaddress.ip_address(ip_str)
    except ValueError as exc:
        raise ConnectorSecurityError(f"Unparseable resolved IP address '{ip_str}'.") from exc


def safe_origin(url: str) -> tuple[str, str, int]:
    """Returns normalized `(scheme, hostname, effective_port)` for origin comparisons."""
    parsed = urlparse(url)
    scheme = (parsed.scheme or "").lower()
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    port = parsed.port or (443 if scheme == "https" else 80)
    return scheme, host, port


def validate_and_resolve_outbound_url(
    url: str,
    *,
    allowed_hosts: Optional[list[str]] = None,
    allow_insecure_http: bool = False,
    allow_private_network: bool = False,
) -> tuple[str, str, int, list[str]]:
    """
    Validates an outbound HTTP(S) URL against SSRF & host-allowlist rules and
    resolves DNS ONCE, returning `(normalized_url, hostname, port, approved_ips)`.

    Callers performing HTTP requests MUST pin their TCP connection to
    `approved_ips` while keeping the original hostname for TLS SNI, certificate
    verification, and the HTTP `Host` header (eliminating DNS rebinding TOCTOU).
    """
    if not isinstance(url, str) or not url.strip():
        raise ConnectorSecurityError("Outbound URL must be a non-empty string.")
    cleaned = url.strip()
    if any(ch in cleaned for ch in ("\r", "\n", "\x00", "\t")):
        raise ConnectorSecurityError("Outbound URL contains illegal control characters.")

    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("https", "http"):
        raise ConnectorSecurityError(f"Unsupported URL scheme '{scheme}'. Only HTTPS is allowed.")
    if scheme == "http" and not allow_insecure_http:
        raise ConnectorSecurityError("Insecure HTTP URLs are blocked by default; use HTTPS.")

    if parsed.username is not None or parsed.password is not None:
        raise ConnectorSecurityError("Embedded URL credentials (user:pass@host) are prohibited.")

    raw_host = (parsed.hostname or "").strip().lower()
    if not raw_host:
        raise ConnectorSecurityError("Outbound URL is missing a valid hostname.")
    if "%" in raw_host:
        raise ConnectorSecurityError("IPv6 zone-scoped hostnames are prohibited.")
    host = raw_host.rstrip(".")
    if not host:
        raise ConnectorSecurityError("Outbound URL is missing a valid hostname.")

    try:
        port = parsed.port if parsed.port is not None else (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise ConnectorSecurityError(f"Invalid port in outbound URL: {exc}") from exc
    if not (1 <= port <= 65535):
        raise ConnectorSecurityError(f"Invalid port {port} in outbound URL.")

    if allowed_hosts:
        normalized_allow = {h.strip().lower().rstrip(".") for h in allowed_hosts if h and h.strip()}
        if host not in normalized_allow:
            raise ConnectorSecurityError(f"Host '{host}' is not in connector allowed_hosts.")

    # Direct IP literal check
    try:
        literal_ip = ipaddress.ip_address(host)
    except ValueError:
        literal_ip = None

    approved_ips: list[str] = []
    if literal_ip is not None:
        if not allow_private_network and _is_disallowed_ip(literal_ip):
            raise ConnectorSecurityError(f"IP address '{host}' is blocked by SSRF policy.")
        approved_ips.append(str(literal_ip))
    else:
        if not allow_private_network and (host in _BLOCKED_HOSTNAMES or host.endswith(".localhost")):
            raise ConnectorSecurityError(f"Host '{host}' is blocked by SSRF policy.")
        try:
            addr_info = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as exc:
            raise ConnectorSecurityError(f"Unable to resolve host '{host}': {exc}") from exc
        if not addr_info:
            raise ConnectorSecurityError(f"Host '{host}' resolved to no addresses.")

        seen: set[str] = set()
        for _family, _type, _proto, _canon, sockaddr in addr_info:
            ip_str = str(sockaddr[0])
            resolved_ip = _parse_ip_strict(ip_str)
            if not allow_private_network and _is_disallowed_ip(resolved_ip):
                raise ConnectorSecurityError(
                    f"Host '{host}' resolves to disallowed address '{ip_str}'."
                )
            canonical = str(resolved_ip)
            if canonical not in seen:
                seen.add(canonical)
                approved_ips.append(canonical)

        if not approved_ips:
            raise ConnectorSecurityError(f"Host '{host}' resolved to no approved addresses.")

    return cleaned, host, port, approved_ips


def validate_outbound_url(
    url: str,
    *,
    allowed_hosts: Optional[list[str]] = None,
    allow_insecure_http: bool = False,
    allow_private_network: bool = False,
) -> str:
    """
    Validates an outbound HTTP(S) URL against SSRF and host-allowlist policies.
    Returns the normalized URL string on success or raises `ConnectorSecurityError`.
    """
    normalized, _host, _port, _ips = validate_and_resolve_outbound_url(
        url,
        allowed_hosts=allowed_hosts,
        allow_insecure_http=allow_insecure_http,
        allow_private_network=allow_private_network,
    )
    return normalized


def resolve_redirect_and_validate(
    current_url: str,
    location: str,
    *,
    allowed_hosts: Optional[list[str]] = None,
    allow_insecure_http: bool = False,
    allow_private_network: bool = False,
) -> tuple[str, str, int, list[str]]:
    """Resolves a redirect Location header, validates it against SSRF rules, and returns pinned IPs."""
    if not location or not location.strip():
        raise ConnectorSecurityError("Redirect response missing Location header.")
    target = urljoin(current_url, location.strip())
    return validate_and_resolve_outbound_url(
        target,
        allowed_hosts=allowed_hosts,
        allow_insecure_http=allow_insecure_http,
        allow_private_network=allow_private_network,
    )


def resolve_redirect_url(
    current_url: str,
    location: str,
    *,
    allowed_hosts: Optional[list[str]] = None,
    allow_insecure_http: bool = False,
    allow_private_network: bool = False,
) -> str:
    """Resolves a redirect Location header and revalidates it against SSRF rules."""
    normalized, _host, _port, _ips = resolve_redirect_and_validate(
        current_url,
        location,
        allowed_hosts=allowed_hosts,
        allow_insecure_http=allow_insecure_http,
        allow_private_network=allow_private_network,
    )
    return normalized


def validate_credential_ref_key(reference_key: str) -> str:
    """Ensures a credential reference is a safe environment variable identifier."""
    if not isinstance(reference_key, str):
        raise ConnectorSecurityError("Credential reference key must be a string.")
    key = reference_key.strip()
    if not CREDENTIAL_REF_RE.match(key):
        raise ConnectorSecurityError(
            "Credential reference_key must be an UPPER_SNAKE_CASE env var name (3-81 chars)."
        )
    if key in FORBIDDEN_CREDENTIAL_REFS:
        raise ConnectorSecurityError(f"Referencing core system secret '{key}' is prohibited.")
    return key


def resolve_credential_ref(reference_key: Optional[str]) -> Optional[str]:
    """Resolves an env-var credential reference at call time only. Never logs the value."""
    if not reference_key:
        return None
    validated = validate_credential_ref_key(reference_key)
    val = os.environ.get(validated)
    return val if val else None


def is_credential_ref_present(reference_key: Optional[str]) -> bool:
    """Checks whether an env var exists and is non-empty without returning its value."""
    if not reference_key:
        return False
    try:
        validated = validate_credential_ref_key(reference_key)
    except ConnectorSecurityError:
        return False
    return bool(os.environ.get(validated))


def _looks_like_plaintext_secret_key(key: str) -> bool:
    low = key.strip().lower()
    if low in _ALLOWED_REF_KEYS:
        return False
    if low in SENSITIVE_KEYS or low in _SECRET_KEY_TOKENS:
        return True
    if low.endswith("_ref"):
        return False
    return any(
        tok in low
        for tok in (
            "password", "passwd", "passphrase", "secret", "api_key", "apikey",
            "private_key", "access_token", "refresh_token", "auth_token", "connection_string",
        )
    )


def _looks_like_secret_value(val: str) -> bool:
    s = val.strip()
    if "-----BEGIN " in s and "PRIVATE KEY-----" in s:
        return True
    if s.startswith(("sk_live_", "sk_test_", "ghp_", "gho_", "ghs_", "AKIA", "AIza", "xoxb-", "xoxp-")):
        return True
    if s.lower().startswith("bearer ") and len(s) > 20:
        return True
    if _JWT_RE.match(s):
        return True
    if "://" in s:
        try:
            p = urlparse(s)
            if p.username is not None or p.password is not None:
                return True
        except ValueError:
            pass
    return False


def reject_plaintext_secrets_in_config(config: Any, path: str = "config") -> None:
    """
    Recursively verifies connector configuration contains NO plaintext secrets.
    Raises `ConnectorSecurityError` on the first violation.
    """
    if isinstance(config, dict):
        for k, v in config.items():
            key_str = str(k)
            if _looks_like_plaintext_secret_key(key_str):
                raise ConnectorSecurityError(
                    f"Plaintext secret field '{path}.{key_str}' is prohibited in connector config; "
                    "attach a credential reference slot instead."
                )
            reject_plaintext_secrets_in_config(v, f"{path}.{key_str}")
    elif isinstance(config, list):
        for idx, item in enumerate(config):
            reject_plaintext_secrets_in_config(item, f"{path}[{idx}]")
    elif isinstance(config, str) and _looks_like_secret_value(config):
        raise ConnectorSecurityError(
            f"Value at '{path}' resembles a plaintext secret or private key; store it via env credential reference."
        )


def compute_payload_sha256(raw_bytes: bytes) -> str:
    return hashlib.sha256(raw_bytes).hexdigest()


def verify_webhook_timestamp(
    timestamp_header: Optional[str],
    *,
    tolerance_seconds: int = DEFAULT_WEBHOOK_TOLERANCE_SECONDS,
    now_ts: Optional[float] = None,
) -> tuple[bool, Optional[str]]:
    """Checks webhook timestamp header (finite Unix seconds) is within freshness tolerance."""
    if not timestamp_header:
        return False, "Missing X-FranchiseOps-Timestamp header."
    try:
        ts = float(timestamp_header.strip())
    except ValueError:
        return False, "Invalid webhook timestamp format; expected Unix epoch seconds."
    if not math.isfinite(ts):
        return False, "Invalid webhook timestamp; NaN and Infinity are rejected."
    current = now_ts if now_ts is not None else time.time()
    skew = abs(current - ts)
    if skew > tolerance_seconds:
        return False, f"Webhook timestamp outside allowed tolerance ({int(skew)}s > {tolerance_seconds}s)."
    return True, None


def compute_hmac_signature(secret: str, timestamp: str, raw_body: bytes) -> str:
    """Computes `sha256=<hex>` HMAC over `<timestamp>.<raw_body>`."""
    mac = hmac.new(
        secret.encode("utf-8"),
        timestamp.encode("utf-8") + b"." + raw_body,
        hashlib.sha256,
    )
    return f"sha256={mac.hexdigest()}"


def verify_webhook_signature(
    secret: Optional[str],
    timestamp_header: Optional[str],
    signature_header: Optional[str],
    raw_body: bytes,
) -> tuple[bool, Optional[str]]:
    """Constant-time HMAC-SHA256 verification bound to timestamp and raw body."""
    if not secret:
        return False, "Webhook signing secret reference is not configured in environment."
    if not signature_header:
        return False, "Missing X-FranchiseOps-Signature header."
    if not timestamp_header:
        return False, "Missing X-FranchiseOps-Timestamp header."
    expected = compute_hmac_signature(secret, timestamp_header.strip(), raw_body)
    provided = signature_header.strip()
    if not hmac.compare_digest(expected, provided):
        return False, "Invalid HMAC-SHA256 webhook signature."
    return True, None


def mask_url_for_display(url: Optional[str]) -> Optional[str]:
    """Strips query strings/fragments when rendering URLs in logs or diagnostics."""
    if not url:
        return None
    parsed = urlparse(url)
    if not parsed.scheme or not parsed.netloc:
        return url[:120]
    host = parsed.hostname or parsed.netloc
    port_part = f":{parsed.port}" if parsed.port else ""
    return f"{parsed.scheme}://{host}{port_part}{parsed.path}"


def redact_headers(
    headers: Optional[dict[str, str]],
    *,
    extra_sensitive: Optional[set[str]] = None,
) -> dict[str, str]:
    """Masks sensitive header values for safe diagnostics."""
    if not headers:
        return {}
    extra = {h.lower() for h in (extra_sensitive or set())}
    out: dict[str, str] = {}
    for k, v in headers.items():
        low = str(k).lower()
        if (
            low in ("authorization", "x-api-key", "x-auth-token", "cookie", "set-cookie", "proxy-authorization", "apikey", "api-key", "credential")
            or low in extra
            or "secret" in low
            or "token" in low
            or "api-key" in low
        ):
            out[k] = "***REDACTED***"
        else:
            out[k] = str(v)
    return out
