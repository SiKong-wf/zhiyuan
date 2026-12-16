import time
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient
import jwt
import pytest

from app.core.auth import verify_access_token
from app.core.config import settings
from app.main import app


def _make_token(
    user_id: int = 1001,
    username: str = "xiaoming",
    role: str = "USER",
    token_type: str = "access",
    exp_offset: int = 3600,
    jti: str = "jti-test-001",
    secret: str | None = None,
) -> str:
    now = int(time.time())
    payload = {
        "sub": str(user_id),
        "username": username,
        "displayName": username,
        "role": role,
        "type": token_type,
        "jti": jti,
        "iat": now,
        "exp": now + exp_offset,
    }
    return jwt.encode(payload, secret or settings.jwt_secret, algorithm="HS256")


def test_verify_access_token_accepts_valid_jwt():
    token = _make_token(user_id=1004, username="admin", role="ADMIN")
    with patch("app.core.auth._is_token_blacklisted", return_value=False):
        user = verify_access_token(token)
    assert user.user_id == 1004
    assert user.username == "admin"
    assert user.is_admin is True


def test_verify_access_token_rejects_refresh_expired_tampered_and_blacklisted():
    from fastapi import HTTPException

    refresh = _make_token(token_type="refresh")
    expired = _make_token(exp_offset=-30)
    wrong_sig = _make_token(secret="wrong-secret-key-with-more-than-32-characters!!")
    revoked = _make_token(jti="revoked-jti")

    with patch("app.core.auth._is_token_blacklisted", return_value=False):
        for bad in (refresh, expired, wrong_sig):
            with pytest.raises(HTTPException) as exc_info:
                verify_access_token(bad)
            assert exc_info.value.status_code == 401

    with patch("app.core.auth._is_token_blacklisted", return_value=True):
        with pytest.raises(HTTPException) as exc_info:
            verify_access_token(revoked)
        assert exc_info.value.status_code == 401


def test_api_rejects_spoofed_x_user_id_and_enforces_admin_rbac():
    client = TestClient(app)

    # Spoofed X-User-Id without Bearer JWT must be rejected with 401 and echo X-Trace-Id
    resp = client.get(
        "/ai/tutor/conversations",
        headers={"X-User-Id": "1004", "X-Trace-Id": "trace_py_test01"},
    )
    assert resp.status_code == 401
    assert resp.headers.get("X-Trace-Id") == "trace_py_test01"

    # Regular USER JWT cannot access /internal/rag/stats (403)
    user_token = _make_token(user_id=1001, username="xiaoming", role="USER")
    with patch("app.core.auth._is_token_blacklisted", return_value=False):
        resp_user = client.get(
            "/internal/rag/stats",
            headers={"Authorization": f"Bearer {user_token}"},
        )
    assert resp_user.status_code == 403

    # ADMIN JWT succeeds on /internal/rag/eval/latest
    admin_token = _make_token(user_id=1004, username="admin", role="ADMIN")
    with (
        patch("app.core.auth._is_token_blacklisted", return_value=False),
        patch("app.main.get_latest_evaluation", return_value={"id": 1, "runName": "ok"}),
    ):
        resp_admin = client.get(
            "/internal/rag/eval/latest",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
    assert resp_admin.status_code == 200
    assert resp_admin.json()["id"] == 1
