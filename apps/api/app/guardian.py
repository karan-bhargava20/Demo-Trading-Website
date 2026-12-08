"""Request and confirm parental consent without storing a plain email or token."""

import hmac
import os
import secrets

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, EmailStr, Field
from requests import RequestException, post  # type: ignore[import-untyped]

from app.accounts import connect, set_account_scope
from app.authentication import SignedInUser, digest, require_web_origin, secret_key
from app.flags import minors_enabled
from app.support import limiter

router = APIRouter(prefix="/api/onboarding/guardian")
BREVO_ENDPOINT = "https://api.brevo.com/v3/smtp/email"


class GuardianRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    parent_email: EmailStr


class GuardianConfirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    approved: bool = Field(strict=True)


def mail_configured() -> bool:
    return all(os.getenv(name, "").strip() for name in ("PARENTAL_EMAIL_API_KEY", "PARENTAL_EMAIL_FROM"))


def send_guardian_link(recipient: str, link: str) -> None:
    try:
        response = post(
            BREVO_ENDPOINT,
            headers={"api-key": os.environ["PARENTAL_EMAIL_API_KEY"], "accept": "application/json"},
            json={
                "sender": {"email": os.environ["PARENTAL_EMAIL_FROM"], "name": "RiskFree Desk"},
                "to": [{"email": recipient}],
                "subject": "Review a RiskFree Desk parental consent request",
                "textContent": (
                    "Someone requested your permission to use RiskFree Desk, a paper-trading simulator. "
                    "If you are their parent or legal guardian, open this link to review the request. "
                    "It expires in 24 hours. If you did not expect this email, you can ignore it.\n\n" + link
                ),
            },
            timeout=5,
            allow_redirects=False,
        )
    except RequestException:
        raise HTTPException(503, "GUARDIAN_EMAIL_UNAVAILABLE") from None
    if response.status_code != 201:
        raise HTTPException(503, "GUARDIAN_EMAIL_UNAVAILABLE")


@router.post("", status_code=204)
@limiter.limit("5/hour")
def request_consent(request: Request, user_id: SignedInUser, body: GuardianRequest) -> None:
    require_web_origin(request)
    origin = request.headers["origin"]
    if not minors_enabled(request):
        raise HTTPException(403, "MINORS_DISABLED")
    if not mail_configured():
        raise HTTPException(503, "GUARDIAN_EMAIL_UNAVAILABLE")
    token = secrets.token_urlsafe(32)
    email_hash = hmac.digest(secret_key().encode(), f"guardian\0{body.parent_email.lower()}".encode(), "sha256").hex()
    with connect() as connection:
        set_account_scope(connection, user_id)
        row = connection.execute(
            "SELECT public.fn_request_guardian_consent(%s, %s, %s, %s) AS outcome",
            (user_id, body.parent_email, email_hash, digest(token)),
        ).fetchone()
        outcome = row["outcome"] if row else "unavailable"
        if outcome == "same":
            raise HTTPException(422, "GUARDIAN_EMAIL_EQUALS_ACCOUNT")
        if outcome == "wait":
            raise HTTPException(429, "GUARDIAN_EMAIL_WAIT", headers={"Retry-After": "300"})
        if outcome != "ready":
            raise HTTPException(409, "CONSENT_REQUEST_UNAVAILABLE")
        send_guardian_link(body.parent_email, f"{origin}/guardian-consent#{token}")


@router.post("/confirm", status_code=204)
@limiter.limit("10/minute")
def confirm_consent(request: Request, body: GuardianConfirmation) -> None:
    require_web_origin(request)
    if not minors_enabled(request):
        raise HTTPException(403, "MINORS_DISABLED")
    if not body.approved:
        raise HTTPException(422, "GUARDIAN_APPROVAL_REQUIRED")
    with connect() as connection:
        row = connection.execute(
            "SELECT public.fn_confirm_guardian_consent(%s) AS confirmed", (digest(body.token),),
        ).fetchone()
        if row is None or not row["confirmed"]:
            raise HTTPException(400, "GUARDIAN_LINK_INVALID")
