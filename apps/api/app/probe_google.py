"""Verify a Google Identity Services test credential without printing it."""

import os
from getpass import getpass
from hashlib import sha256
from hmac import compare_digest
from typing import Literal

from fastapi import APIRouter, HTTPException
from fastapi import Request as ApiRequest
from google.auth.exceptions import GoogleAuthError, TransportError
from google.auth.transport.requests import Request
from google.oauth2.id_token import verify_oauth2_token
from starlette.concurrency import run_in_threadpool

from app.support import limiter

router = APIRouter()
PAGES_ORIGIN = "https://riskfree-desk.pages.dev"
MAX_BODY_BYTES = 8192
Verification = Literal[
    "verified", "GOOGLE_AUDIENCE_MISMATCH", "GOOGLE_TOKEN_INVALID",
    "GOOGLE_IDENTITY_UNVERIFIED", "GOOGLE_KEYS_UNAVAILABLE",
]


def verify_google_claims(
    credential: str, audience: str,
) -> tuple[Verification, dict[str, object]]:
    try:
        # Verify signature, issuer and timestamps before inspecting the audience.
        claims = verify_oauth2_token(credential, Request())
    except TransportError:
        return "GOOGLE_KEYS_UNAVAILABLE", {}
    except (GoogleAuthError, ValueError):
        return "GOOGLE_TOKEN_INVALID", {}
    if claims.get("aud") != audience:
        return "GOOGLE_AUDIENCE_MISMATCH", {}
    if claims.get("email_verified") is not True or not claims.get("sub"):
        return "GOOGLE_IDENTITY_UNVERIFIED", {}
    return "verified", claims


def verify_credential(credential: str, audience: str) -> Verification:
    return verify_google_claims(credential, audience)[0]


@router.post("/api/phase0/google-verify")
@limiter.limit("5/minute")
async def verify_phase0_google(request: ApiRequest) -> dict[str, str]:
    if os.getenv("APP_ENV") != "staging" or os.getenv("PHASE0_GOOGLE_PROBE") != "1":
        raise HTTPException(404)
    if request.headers.get("origin") != PAGES_ORIGIN:
        raise HTTPException(403, "Origin not allowed")
    audience = os.getenv("GOOGLE_CLIENT_ID", "").strip()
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
    if not credential:
        expected_hash = request.headers.get("x-phase0-audience-sha256")
        if expected_hash:
            configured_hash = sha256(audience.encode()).hexdigest()
            if not compare_digest(expected_hash.encode(), configured_hash.encode()):
                raise HTTPException(409, "GOOGLE_AUDIENCE_MISMATCH")
            return {"status": "audience_matches"}
        raise HTTPException(401, "GOOGLE_TOKEN_INVALID")
    result = await run_in_threadpool(verify_credential, credential, audience)
    if result == "GOOGLE_KEYS_UNAVAILABLE":
        raise HTTPException(503, result)
    if result != "verified":
        raise HTTPException(401, result)
    return {"status": "verified"}


def main() -> int:
    audience = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    if not audience:
        print("GOOGLE_CLIENT_ID is missing.")
        return 1
    credential = getpass("Google ID token: ")
    result = verify_credential(credential, audience)
    if result != "verified":
        print(f"Google credential verification failed ({result}).")
        return 1
    print("Google ID token verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
