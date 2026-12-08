"""Persist the three-step onboarding gate and expose safe profile edits."""

from typing import Literal, Self

from fastapi import APIRouter, HTTPException, Request
from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.accounts import (
    DISCLAIMER_VERSION,
    Account,
    account_state,
    connect,
    set_account_scope,
)
from app.authentication import (
    SignedInUser,
    digest,
    secret_key,
    valid_avatar,
)
from app.flags import minors_enabled
from app.support import limiter

router = APIRouter(prefix="/api")
Language = Literal["en", "hi"]
Mode = Literal["simple", "advanced"]
Age = Literal["under_15", "15_17", "18_24", "25_34", "35_44", "45_54", "55_plus"]
Experience = Literal["new", "3_months", "6_months", "1_year", "3_years", "3_plus"]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Disclaimer(Body):
    version: str = Field(min_length=1, max_length=32)


class Answers(Body):
    experience: Experience
    language: Language
    age_bracket: Age


class SelectMode(Body):
    ui_mode: Mode


class ProfileEdit(Body):
    display_name: str | None = Field(default=None, min_length=1, max_length=80)
    avatar_url: str | None = Field(default=None, max_length=1024)
    language: Language | None = None
    ui_mode: Mode | None = None

    @model_validator(mode="after")
    def validate_changes(self) -> Self:
        changes = self.model_dump(exclude_unset=True)
        if not changes:
            raise ValueError("Select a profile field to edit")
        if any(value is None for field, value in changes.items() if field != "avatar_url"):
            raise ValueError("Only the avatar can be cleared")
        if self.avatar_url is not None and valid_avatar(self.avatar_url) is None:
            raise ValueError("Avatar must be an HTTPS URL")
        return self


class AgeBlocked(HTTPException):
    def __init__(self) -> None:
        super().__init__(403, "MINORS_DISABLED")


@router.get("/me")
@limiter.limit("60/minute")
def get_me(request: Request, user_id: SignedInUser) -> Account:
    with connect("DATABASE_URL_USER_OPS") as connection:
        set_account_scope(connection, user_id)
        return account_state(connection, user_id)


@router.patch("/me")
@limiter.limit("20/minute")
def patch_me(request: Request, user_id: SignedInUser, body: ProfileEdit) -> Account:
    fields = body.model_dump(exclude_unset=True)
    columns = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(key)) for key in fields)
    query = sql.SQL("UPDATE public.profiles SET {} WHERE user_id = %s").format(columns)
    with connect("DATABASE_URL_USER_OPS") as connection:
        set_account_scope(connection, user_id)
        account = account_state(connection, user_id)
        if account.is_minor:
            if account.consent_status != "active":
                raise HTTPException(403, "CONSENT_PENDING")
            if body.ui_mode == "advanced":
                raise HTTPException(403, "MINOR_RESTRICTED")
        connection.execute(query, (*fields.values(), user_id))
        return account_state(connection, user_id)


@router.post("/onboarding/disclaimer")
@limiter.limit("20/minute")
def acknowledge(request: Request, user_id: SignedInUser, body: Disclaimer) -> Account:
    if body.version != DISCLAIMER_VERSION:
        raise HTTPException(409, "DISCLAIMER_VERSION_CHANGED")
    with connect() as connection:
        set_account_scope(connection, user_id)
        connection.execute("SELECT public.fn_ack_disclaimer(%s, %s)", (user_id, body.version))
        return account_state(connection, user_id)


@router.post("/onboarding/answers")
@limiter.limit("20/minute")
def answer(request: Request, user_id: SignedInUser, body: Answers) -> Account:
    minor = body.age_bracket == "15_17" and minors_enabled(request)
    blocked = body.age_bracket == "under_15" or (body.age_bracket == "15_17" and not minor)
    with connect() as connection:
        set_account_scope(connection, user_id)
        connection.execute("SELECT pg_advisory_xact_lock(1, hashtext(%s))", (str(user_id),))
        account = account_state(connection, user_id)
        if account.onboarding_step != 2:
            if not blocked and account.onboarding_step >= 3 and account.age_bracket == body.age_bracket:
                return account
            raise HTTPException(409, "ONBOARDING_STEP_MISMATCH")
        if account.is_minor:
            if minor:
                return account
            raise HTTPException(403, "CONSENT_PENDING")
        if blocked:
            # Persist the deletion before reporting the blocked sign-in.
            marker = digest(f"{secret_key()}\0{user_id}")
            result = connection.execute(
                "SELECT public.fn_purge_age_blocked(%s, %s) AS purged", (user_id, marker),
            ).fetchone()
            if not result or not result["purged"]:
                raise HTTPException(409, "ONBOARDING_STEP_MISMATCH")
        elif minor:
            connection.execute(
                "SELECT public.fn_begin_minor_onboarding(%s, %s, %s)",
                (user_id, body.experience, body.language),
            )
            return account_state(connection, user_id)
        else:
            connection.execute("SELECT public.fn_set_age_bracket(%s, %s)", (user_id, body.age_bracket))
            connection.execute(
                "SELECT public.fn_complete_onboarding(%s, %s, %s)",
                (user_id, body.experience, body.language),
            )
            return account_state(connection, user_id)
    raise AgeBlocked()


@router.post("/onboarding/mode")
@limiter.limit("20/minute")
def select_mode(request: Request, user_id: SignedInUser, body: SelectMode) -> Account:
    with connect() as connection:
        set_account_scope(connection, user_id)
        account = account_state(connection, user_id)
        if account.is_minor:
            if account.consent_status != "active":
                raise HTTPException(403, "CONSENT_PENDING")
            if body.ui_mode == "advanced":
                raise HTTPException(403, "MINOR_RESTRICTED")
        if account.onboarding_step == 4:
            return account
        if account.onboarding_step != 3:
            raise HTTPException(409, "ONBOARDING_STEP_MISMATCH")
        connection.execute("SELECT public.fn_select_mode(%s, %s)", (user_id, body.ui_mode))
        return account_state(connection, user_id)
