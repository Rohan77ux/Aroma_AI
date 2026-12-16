import os
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import Depends, HTTPException, Request, Response, Security, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from redis_client import redis_client, is_token_blacklisted

JWT_SECRET = os.environ.get("JWT_SECRET", "")
if len(JWT_SECRET.encode()) < 32:
    raise RuntimeError("Set JWT_SECRET to a random value of at least 32 bytes")
JWT_ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 15  # short-lived access token
REFRESH_TOKEN_EXPIRE_MINUTES = 60 * 24 * 7  # 7 days ("remember me")
REFRESH_TOKEN_SHORT_MINUTES = 60  # 1 hour (shared device / no remember)

# Cookie configuration
COOKIE_DOMAIN = os.getenv("COOKIE_DOMAIN", None)  # None = current host
COOKIE_SECURE = (
    os.getenv("COOKIE_SECURE", "false").lower() == "true"
)  # True in production with HTTPS
if os.getenv("AROMA_ENV") == "production" and not COOKIE_SECURE:
    raise RuntimeError("Production requires COOKIE_SECURE=true")
COOKIE_SAMESITE = "lax"  # "none" if frontend is on a different domain + HTTPS

# Legacy header-based auth kept as fallback (e.g. Swagger /docs)
security = HTTPBearer(auto_error=False)


def _create_token(data: dict, expires_delta: timedelta) -> str:
    """Create a JWT with a unique jti for blacklist support."""
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    to_encode.update(
        {
            "exp": now + expires_delta,
            "iat": now,
            "jti": str(uuid.uuid4()),  # unique token ID for blacklisting
        }
    )
    return jwt.encode(to_encode, JWT_SECRET, algorithm=JWT_ALGORITHM)


def issue_pair(user, remember, deadline=None, sid=None):
    ttl = (
        REFRESH_TOKEN_EXPIRE_MINUTES if remember else REFRESH_TOKEN_SHORT_MINUTES
    ) * 60
    deadline = deadline or int(time.time()) + ttl
    claims = {**user, "sid": sid or str(uuid.uuid4()), "remember": remember}
    remaining = deadline - time.time()
    if remaining <= 0:
        raise HTTPException(401, "Session expired")
    return (
        _create_token(
            {**claims, "type": "access"}, timedelta(seconds=min(900, remaining))
        ),
        _create_token({**claims, "type": "refresh"}, timedelta(seconds=remaining)),
    )


def revoke(payload, *, once=False, family=False):
    key = payload["sid" if family else "jti"]
    ttl = 604800 if family else max(1, payload["exp"] - int(time.time()) + 1)
    return redis_client.set(f"blacklist:{key}", "1", ex=ttl, nx=once)


def limit(category, identity, maximum):
    key = f"rate:{category}:{identity}:{int(time.time()) // 60}"
    count, _ = redis_client.pipeline().incr(key).expire(key, 120).execute()
    if count > maximum:
        raise HTTPException(429, "Too many requests. Try again in a minute.")


def _set_auth_cookies(
    response: Response, access_token: str, refresh_token: str, remember_me: bool = False
):
    """Set HTTP-only, secure cookies for both tokens."""
    expires = jwt.decode(refresh_token, JWT_SECRET, algorithms=[JWT_ALGORITHM])["exp"]
    remaining = max(1, expires - int(time.time()))
    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite=COOKIE_SAMESITE,
        domain=COOKIE_DOMAIN,
        max_age=min(remaining, ACCESS_TOKEN_EXPIRE_MINUTES * 60),
        path="/",
    )
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite=COOKIE_SAMESITE,
        domain=COOKIE_DOMAIN,
        max_age=remaining,
        path="/auth",  # refresh cookie only sent to /auth/* endpoints
    )


def _clear_auth_cookies(response: Response):
    """Clear both auth cookies."""
    for key, path in [("access_token", "/"), ("refresh_token", "/auth")]:
        response.delete_cookie(
            key=key,
            httponly=True,
            secure=COOKIE_SECURE,
            samesite=COOKIE_SAMESITE,
            domain=COOKIE_DOMAIN,
            path=path,
        )


def _decode_token(token: str, expected_type: str = "access") -> dict:
    """Decode and validate a JWT. Raises HTTPException on failure."""
    try:
        payload = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=[JWT_ALGORITHM],
            options={"require": ["exp", "iat", "sub", "type", "email", "sid", "jti"]},
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has expired",
        )
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
        )

    if payload.get("type") != expected_type:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid token type (expected {expected_type})",
        )

    jti = payload.get("jti")
    if is_token_blacklisted(jti) or is_token_blacklisted(payload["sid"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked",
        )

    if not payload.get("sub"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
        )

    return payload


def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Security(security),
) -> dict:
    """
    Extract authenticated user info from:
      1. HTTP-only cookie 'access_token' (preferred)
      2. Authorization: Bearer header (fallback for external clients / Swagger docs)
    """
    token = request.cookies.get("access_token")

    if not token and credentials:
        token = credentials.credentials

    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
        )

    payload = _decode_token(token, expected_type="access")
    return {
        "user_id": payload["sub"],
        "email": payload.get("email", ""),
    }


def get_current_user_id(
    user: dict = Depends(get_current_user),
) -> str:
    return user["user_id"]
