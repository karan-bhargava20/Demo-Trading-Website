"""Verify Google credentials and issue short-lived sessions."""

import os
import secrets
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from app.accounts import Account, account_state, connect, set_account_scope
from app.flags import require_minor_access
from app.probe_google import verify_google_claims
from app.support import limiter

router = APIRouter(prefix="/api/auth")
COOKIE = "rfd_refresh"
COOKIE_PATH = "/api/auth"
REFRESH_SECONDS = 30 * 24 * 60 * 60
ACCESS_SECONDS = 15 * 60
ISSUER = "riskfree-desk"
AUDIENCE = "riskfree-desk-api"
bearer = HTTPBearer(auto_error=False)


class GoogleLogin(BaseModel):
    model_config = ConfigDict(extra="forbid")
    credential: str = Field(min_length=1, max_length=8192)
    restore: bool = False


class SessionPayload(BaseModel):
    access_token: str
    expires_in: int = ACCESS_SECONDS
    user: Account


class InvalidSession(ValueError):
    """The expected access token or session is missing or invalid."""


def secret_key() -> str:
    secret = os.getenv("JWT_SECRET", "")
    if len(secret.encode("utf-8")) < 32:
        raise HTTPException(503, "ACCOUNT_SERVICE_UNAVAILABLE")
    return secret


def digest(text: str) -> str:
    return sha256(text.encode()).hexdigest()


def mint_access(user_id: UUID, session_id: UUID, secret: str) -> str:
    now = datetime.now(UTC)
    return jwt.encode(
        {
            "sub": str(user_id), "sid": str(session_id), "iss": ISSUER, "aud": AUDIENCE,
            "iat": now, "exp": now + timedelta(seconds=ACCESS_SECONDS),
        },
        secret,
        algorithm="HS256",
    )


def access_ids(token: str, secret: str) -> tuple[UUID, UUID]:
    try:
        claims = jwt.decode(
            token, secret, algorithms=["HS256"], issuer=ISSUER, audience=AUDIENCE,
            options={"require": ["sub", "sid", "iss", "aud", "iat", "exp"]},
        )
        return UUID(claims["sub"]), UUID(claims["sid"])
    except (jwt.InvalidTokenError, ValueError, TypeError, AttributeError):
        raise InvalidSession from None


def require_user(
    request: Request,
    credential: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> UUID:
    return authenticate_access(request, credential.credentials if credential else "")


def authenticate_access(request: Request | WebSocket, token: str) -> UUID:
    if not token or len(token) > 2048:
        raise HTTPException(401, "AUTH_REQUIRED")
    try:
        user_id, session_id = access_ids(token, secret_key())
    except InvalidSession:
        raise HTTPException(401, "AUTH_REQUIRED") from None
    with connect("DATABASE_URL_USER_OPS") as connection:
        set_account_scope(connection, user_id)
        session = connection.execute(
            """
            SELECT p.is_minor, p.consent_status
              FROM public.sessions s JOIN public.users u ON u.id = s.user_id
              JOIN public.profiles p ON p.user_id = s.user_id
             WHERE s.id = %s AND s.user_id = %s AND s.revoked_at IS NULL
               AND s.expires_at > now() AND u.deleted_at IS NULL
            """,
            (session_id, user_id),
        ).fetchone()
    if session is None:
        raise HTTPException(401, "AUTH_REQUIRED")
    require_minor_access(request, session["is_minor"], session["consent_status"])
    return user_id


SignedInUser = Annotated[UUID, Depends(require_user)]
OptionalBearer = Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]


def allowed_web_origins() -> list[str]:
    origins = []
    for item in os.getenv("ALLOWED_ORIGINS", "").split(","):
        origin = item.strip()
        try:
            parsed = urlsplit(origin)
            secure = parsed.scheme == "https"
            loopback = parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        except ValueError:
            continue
        if ((secure or loopback) and parsed.hostname and "*" not in parsed.hostname
                and not any((parsed.username, parsed.password, parsed.path, parsed.query, parsed.fragment))):
            origins.append(origin)
    return origins


def require_web_origin(request: Request | WebSocket) -> None:
    if request.headers.get("origin") not in allowed_web_origins():
        raise HTTPException(403, "ORIGIN_NOT_ALLOWED")


def clear_refresh(response: Response) -> None:
    response.delete_cookie(COOKIE, path=COOKIE_PATH, secure=True, httponly=True, samesite="none")


def require_recent_google(claims: dict[str, object]) -> None:
    issued = claims.get("iat")
    if not isinstance(issued, int) or not 0 <= datetime.now(UTC).timestamp() - issued <= 600:
        raise HTTPException(403, "GOOGLE_REAUTH_REQUIRED")


def session_response(
    response: Response, account: Account, session_id: UUID, refresh: str, secret: str,
) -> SessionPayload:
    response.set_cookie(
        COOKIE, refresh, max_age=REFRESH_SECONDS, path=COOKIE_PATH,
        secure=True, httponly=True, samesite="none",
    )
    response.headers["Cache-Control"] = "no-store"
    return SessionPayload(user=account, access_token=mint_access(account.user_id, session_id, secret))


def valid_avatar(value: object) -> str | None:
    if not isinstance(value, str) or not value or len(value) > 1024:
        return None
    try:
        url = urlsplit(value)
        if url.scheme == "https" and url.hostname and url.username is None and url.password is None:
            return value
    except ValueError:
        pass
    return None


@router.post("/google")
@limiter.limit("10/minute")
def google_login(request: Request, response: Response, body: GoogleLogin) -> SessionPayload:
    require_web_origin(request)
    audience = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    secret = secret_key()
    if not audience:
        raise HTTPException(503, "ACCOUNT_SERVICE_UNAVAILABLE")
    result, claims = verify_google_claims(body.credential, audience)
    if result != "verified":
        raise HTTPException(503 if result == "GOOGLE_KEYS_UNAVAILABLE" else 401, "GOOGLE_LOGIN_FAILED")
    sub, email, name = claims.get("sub"), claims.get("email"), claims.get("name")
    if not isinstance(sub, str) or not sub or not isinstance(email, str) or not email:
        raise HTTPException(401, "GOOGLE_LOGIN_FAILED")
    display_name = (name.strip()[:80] if isinstance(name, str) else "") or "Trader"
    refresh = secrets.token_urlsafe(32)
    with connect() as connection:
        if body.restore:
            require_recent_google(claims)
            restored = connection.execute("SELECT public.fn_restore_account(%s) AS restored", (sub,)).fetchone()
            if restored is None or not restored["restored"]:
                raise HTTPException(409, "ACCOUNT_RESTORE_UNAVAILABLE")
        identity = connection.execute(
            "SELECT account_id, session_id FROM public.fn_google_login(%s, %s, %s, %s, %s, %s)",
            (
                sub, email, display_name, valid_avatar(claims.get("picture")), digest(refresh),
                digest(request.headers.get("user-agent", "")),
            ),
        ).fetchone()
        if identity is None:
            pending = connection.execute("SELECT public.fn_account_deletion_pending(%s) AS pending", (sub,)).fetchone()
            if pending and pending["pending"]:
                raise HTTPException(409, "ACCOUNT_DELETION_PENDING")
            raise HTTPException(403, "ACCOUNT_UNAVAILABLE")
        set_account_scope(connection, identity["account_id"])
        account = account_state(connection, identity["account_id"])
        require_minor_access(request, account.is_minor, account.consent_status)
    return session_response(response, account, identity["session_id"], refresh, secret)


@router.post("/refresh")
@limiter.limit("30/minute")
def refresh_login(request: Request, response: Response) -> SessionPayload:
    require_web_origin(request)
    current = request.cookies.get(COOKIE, "")
    if not current or len(current) > 128:
        raise HTTPException(401, "AUTH_REQUIRED")
    secret = secret_key()
    refresh = secrets.token_urlsafe(32)
    with connect() as connection:
        identity = connection.execute(
            "SELECT account_id, session_id FROM public.fn_rotate_session(%s, %s)",
            (digest(current), digest(refresh)),
        ).fetchone()
        if identity is not None:
            set_account_scope(connection, identity["account_id"])
            account = account_state(connection, identity["account_id"])
            require_minor_access(request, account.is_minor, account.consent_status)
    # A reused token can revoke the session even when rotation returns no row.
    if identity is None:
        raise HTTPException(401, "AUTH_REQUIRED")
    return session_response(response, account, identity["session_id"], refresh, secret)


@router.post("/logout", status_code=204)
@limiter.limit("30/minute")
def logout(request: Request, response: Response, credential: OptionalBearer) -> None:
    require_web_origin(request)
    current = request.cookies.get(COOKIE, "")
    identity = None
    if credential and len(credential.credentials) <= 2048:
        try:
            identity = access_ids(credential.credentials, secret_key())
        except InvalidSession:
            pass
    if identity or (current and len(current) <= 128):
        with connect() as connection:
            if identity:
                connection.execute("SELECT public.fn_revoke_access_session(%s, %s)", identity)
            else:
                connection.execute("SELECT public.fn_revoke_session(%s)", (digest(current),))
    clear_refresh(response)
