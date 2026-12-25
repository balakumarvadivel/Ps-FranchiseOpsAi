def test_register_creates_user_and_returns_token(client):
    resp = client.post("/api/v1/auth/register", json={
        "full_name": "Jane Doe", "email": "jane@test.com", "password": "SecurePass123", "role": "admin",
    })
    assert resp.status_code == 201
    body = resp.json()
    assert body["access_token"]
    assert body["user"]["email"] == "jane@test.com"
    assert body["user"]["role"] == "admin"


def test_register_duplicate_email_rejected(client):
    payload = {"full_name": "Jane Doe", "email": "dupe@test.com", "password": "SecurePass123", "role": "admin"}
    client.post("/api/v1/auth/register", json=payload)
    resp = client.post("/api/v1/auth/register", json=payload)
    assert resp.status_code == 400


def test_register_outlet_manager_requires_outlet_id(client):
    resp = client.post("/api/v1/auth/register", json={
        "full_name": "Manager", "email": "mgr@test.com", "password": "SecurePass123", "role": "outlet_manager",
    })
    assert resp.status_code == 400


def test_login_with_correct_credentials(client):
    client.post("/api/v1/auth/register", json={
        "full_name": "Jane Doe", "email": "login@test.com", "password": "SecurePass123", "role": "admin",
    })
    resp = client.post("/api/v1/auth/login-json", json={"email": "login@test.com", "password": "SecurePass123"})
    assert resp.status_code == 200
    assert resp.json()["access_token"]


def test_login_with_wrong_password_rejected(client):
    client.post("/api/v1/auth/register", json={
        "full_name": "Jane Doe", "email": "wrongpw@test.com", "password": "SecurePass123", "role": "admin",
    })
    resp = client.post("/api/v1/auth/login-json", json={"email": "wrongpw@test.com", "password": "WrongPassword"})
    assert resp.status_code == 401


def test_me_endpoint_requires_auth(client):
    resp = client.get("/api/v1/auth/me")
    assert resp.status_code == 401


def test_me_endpoint_returns_current_user(client, auth_headers):
    resp = client.get("/api/v1/auth/me", headers=auth_headers)
    assert resp.status_code == 200
    assert resp.json()["email"] == "admin@test.com"


def test_forgot_password_does_not_leak_account_existence(client):
    resp_existing = client.post("/api/v1/auth/forgot-password", json={"email": "nonexistent@test.com"})
    assert resp_existing.status_code == 200
    assert "message" in resp_existing.json()


def test_password_reset_flow_and_old_password_rejected(client):
    client.post("/api/v1/auth/register", json={
        "full_name": "Reset User", "email": "resetuser@test.com",
        "password": "OldPassword123!", "role": "admin",
    })
    fp = client.post("/api/v1/auth/forgot-password", json={"email": "resetuser@test.com"})
    assert fp.status_code == 200
    dev_token = fp.json()["dev_reset_token"]
    rp = client.post("/api/v1/auth/reset-password", json={
        "token": dev_token, "new_password": "NewPassword456!",
    })
    assert rp.status_code == 200
    assert client.post("/api/v1/auth/login-json", json={"email": "resetuser@test.com", "password": "OldPassword123!"}).status_code == 401
    assert client.post("/api/v1/auth/login-json", json={"email": "resetuser@test.com", "password": "NewPassword456!"}).status_code == 200


def test_bcrypt_legacy_hash_compatibility_and_72_byte_boundary(client):
    import pytest
    from app.core.security import hash_password, verify_password

    # Hash generated with legacy bcrypt 3.2.0 must continue verifying cleanly.
    legacy_hash = "$2b$12$MTKhKRm3F68ozmh1Rjvrve2dxoxPpXNlgcDUm.XCNxTRUTDzQc/We"
    assert verify_password("LegacyPass123!", legacy_hash) is True
    assert verify_password("WrongPass!", legacy_hash) is False

    # Exactly 72 ASCII bytes succeeds; 73 bytes MUST NOT collide or silently truncate.
    p72 = "a" * 72
    p73 = p72 + "B"
    h72 = hash_password(p72)
    assert verify_password(p72, h72) is True
    assert verify_password(p73, h72) is False
    with pytest.raises(ValueError, match="72"):
        hash_password(p73)

    # Multi-byte UTF-8: 25 x 3-byte chars = 75 bytes (<72 chars, >72 bytes) rejected.
    utf8_long = "\u20ac" * 25
    assert len(utf8_long) < 72 and len(utf8_long.encode("utf-8")) > 72
    reg_utf8 = client.post("/api/v1/auth/register", json={
        "full_name": "Utf User", "email": "utf8@test.com", "password": utf8_long, "role": "admin",
    })
    assert reg_utf8.status_code == 422

    # API boundary: 72 bytes allowed, 73 bytes rejected (422), no prefix collision on login.
    r72 = client.post("/api/v1/auth/register", json={
        "full_name": "Boundary User", "email": "b72@test.com", "password": p72, "role": "admin",
    })
    assert r72.status_code == 201
    assert client.post("/api/v1/auth/login-json", json={"email": "b72@test.com", "password": p72}).status_code == 200
    assert client.post("/api/v1/auth/login-json", json={"email": "b72@test.com", "password": p73}).status_code == 401
    r73 = client.post("/api/v1/auth/register", json={
        "full_name": "Too Long", "email": "b73@test.com", "password": p73, "role": "admin",
    })
    assert r73.status_code == 422


def test_jwt_security_semantics_and_legacy_token_compatibility(client):
    import base64
    import hashlib
    import hmac
    import json
    from datetime import datetime, timedelta, timezone
    import jwt
    from app.config import settings
    from app.core.security import create_access_token, decode_access_token

    # 1. Valid token round-trip preserves exact claims (user_id, role, exp)
    tok = create_access_token({"user_id": 42, "role": "admin"})
    payload = decode_access_token(tok)
    assert payload is not None
    assert payload["user_id"] == 42
    assert payload["role"] == "admin"
    assert "exp" in payload

    # 2. Pre-migration python-jose HS256 token format (header.payload.sig) remains valid
    def _b64u(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    exp_ts = int((datetime.now(timezone.utc) + timedelta(minutes=15)).timestamp())
    legacy_hdr = _b64u(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    legacy_body = _b64u(json.dumps({"user_id": 7, "role": "regional_manager", "exp": exp_ts}, separators=(",", ":")).encode())
    legacy_sig = _b64u(hmac.new(settings.SECRET_KEY.encode(), f"{legacy_hdr}.{legacy_body}".encode(), hashlib.sha256).digest())
    legacy_tok = f"{legacy_hdr}.{legacy_body}.{legacy_sig}"
    dec_legacy = decode_access_token(legacy_tok)
    assert dec_legacy is not None and dec_legacy["user_id"] == 7 and dec_legacy["role"] == "regional_manager"

    # 3. Expired token rejected
    expired_tok = create_access_token({"user_id": 42, "role": "admin"}, expires_delta=timedelta(seconds=-10))
    assert decode_access_token(expired_tok) is None

    # 4. Wrong signing key rejected
    wrong_key_tok = jwt.encode(
        {"user_id": 42, "role": "admin", "exp": datetime.now(timezone.utc) + timedelta(minutes=10)},
        "wrong-signing-key-completely-different-value",
        algorithm="HS256",
    )
    assert decode_access_token(wrong_key_tok) is None

    # 5. Unsigned alg=none token rejected
    none_hdr = _b64u(json.dumps({"alg": "none", "typ": "JWT"}, separators=(",", ":")).encode())
    none_tok = f"{none_hdr}.{legacy_body}."
    assert decode_access_token(none_tok) is None

    # 6. Unsupported algorithm (HS384) rejected even with valid server secret
    hs384_tok = jwt.encode(
        {"user_id": 42, "role": "admin", "exp": datetime.now(timezone.utc) + timedelta(minutes=10)},
        settings.SECRET_KEY,
        algorithm="HS384",
    )
    assert decode_access_token(hs384_tok) is None

    # 7. Missing exp claim rejected
    no_exp_tok = jwt.encode({"user_id": 42, "role": "admin"}, settings.SECRET_KEY, algorithm="HS256")
    assert decode_access_token(no_exp_tok) is None

    # 8. Invalid signature & malformed token rejected
    parts = tok.split(".")
    tampered_sig = parts[2][:-2] + ("AA" if not parts[2].endswith("AA") else "BB")
    assert decode_access_token(f"{parts[0]}.{parts[1]}.{tampered_sig}") is None
    assert decode_access_token("not.a.jwt.token") is None
    assert decode_access_token("") is None

    # 9. HTTP endpoint rejects missing user_id claim even with valid signature & exp
    no_uid_tok = create_access_token({"role": "admin"})
    resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {no_uid_tok}"})
    assert resp.status_code == 401

