"""Verify a Google Identity Services test credential without printing it."""

import os
from getpass import getpass

from fastapi import APIRouter, HTTPException
from fastapi import Request as ApiRequest
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2.id_token import verify_oauth2_token
from starlette.concurrency import run_in_threadpool

from app.support import limiter

router = APIRouter()
PAGES_ORIGIN = "https://riskfree-desk.pages.dev"
MAX_BODY_BYTES = 8192


def credential_verified(credential: str, audience: str) -> bool:
    try:
        claims = verify_oauth2_token(credential, Request(), audience=audience)
    except (GoogleAuthError, ValueError):
        return False
    return claims.get("email_verified") is True and bool(claims.get("sub"))


@router.post("/api/phase0/google-verify")
@limiter.limit("5/minute")
async def verify_phase0_google(request: ApiRequest) -> dict[str, str]:
    if os.getenv("APP_ENV") != "staging" or os.getenv("PHASE0_GOOGLE_PROBE") != "1":
        raise HTTPException(404)
    if request.headers.get("origin") != PAGES_ORIGIN:
        raise HTTPException(403, "Origin not allowed")
    audience = os.getenv("GOOGLE_CLIENT_ID")
    if not audience:
        raise HTTPException(503, "Google verification unavailable")

    # Keep verification errors independent of the submitted value.
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > MAX_BODY_BYTES:
            raise HTTPException(413, "Credential too large")
        data.extend(chunk)
    try:
        credential = data.decode("ascii")
    except UnicodeError:
        raise HTTPException(400, "Invalid Google credential") from None
    if not credential or not await run_in_threadpool(credential_verified, credential, audience):
        raise HTTPException(401, "Google credential verification failed")
    return {"status": "verified"}


def main() -> int:
    audience = os.getenv("GOOGLE_CLIENT_ID")
    if not audience:
        print("GOOGLE_CLIENT_ID is missing.")
        return 1
    credential = getpass("Google ID token: ")
    if not credential_verified(credential, audience):
        print("Google credential verification failed.")
        return 1
    print("Google ID token verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
