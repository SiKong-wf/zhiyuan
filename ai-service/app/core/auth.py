from dataclasses import dataclass
import logging
from typing import Optional

from fastapi import Depends, Header, HTTPException
import jwt

from app.core.config import settings
from app.core.db import get_redis_client

logger = logging.getLogger(__name__)
BLACKLIST_KEY_PREFIX = "zhiyuan:jwt:blacklist:"


@dataclass(frozen=True)
class AuthUser:
    user_id: int
    username: str
    display_name: str
    role: str

    @property
    def is_admin(self) -> bool:
        return self.role.upper() == "ADMIN"


def _is_token_blacklisted(jti: Optional[str]) -> bool:
    if not jti:
        return False
    try:
        r = get_redis_client()
        return bool(r.exists(f"{BLACKLIST_KEY_PREFIX}{jti}"))
    except Exception as exc:
        logger.warning("Redis JWT blacklist check failed (fail-open): %s", exc)
        return False


def verify_access_token(token: str) -> AuthUser:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "exp", "type"]},
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="登录令牌已过期，请重新登录")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="无效的身份令牌，请重新登录")

    if payload.get("type") != "access":
        raise HTTPException(status_code=401, detail="令牌类型无效（需要 access token）")

    if _is_token_blacklisted(payload.get("jti")):
        raise HTTPException(status_code=401, detail="令牌已注销，请重新登录")

    try:
        user_id = int(payload["sub"])
    except (KeyError, ValueError, TypeError):
        raise HTTPException(status_code=401, detail="令牌中缺少有效的用户标识")

    return AuthUser(
        user_id=user_id,
        username=str(payload.get("username") or ""),
        display_name=str(payload.get("displayName") or ""),
        role=str(payload.get("role") or "USER").upper(),
    )


def get_current_user(authorization: Optional[str] = Header(default=None, alias="Authorization")) -> AuthUser:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="未提供 Bearer 身份令牌，请先登录")
    token = authorization[7:].strip()
    if not token:
        raise HTTPException(status_code=401, detail="未提供 Bearer 身份令牌，请先登录")
    return verify_access_token(token)


def require_admin(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if not user.is_admin:
        raise HTTPException(status_code=403, detail="当前账号无权访问管理接口（需要 ADMIN 角色）")
    return user
