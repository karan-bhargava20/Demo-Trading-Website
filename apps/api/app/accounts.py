"""Phase 1A account operations using the two staging runtime roles."""

import os
from uuid import UUID

import psycopg
from fastapi import HTTPException
from psycopg.rows import DictRow, dict_row
from pydantic import BaseModel

DISCLAIMER_VERSION = "2026-12-08"


class Account(BaseModel):
    user_id: UUID
    wallet_id: UUID
    display_name: str
    avatar_url: str | None
    language: str
    ui_mode: str | None
    experience: str | None
    age_bracket: str | None
    is_minor: bool
    consent_status: str
    onboarding_step: int
    disclaimer_version: str
    cash_paise: int


def connect(variable: str = "DATABASE_URL") -> psycopg.Connection[DictRow]:
    url = os.getenv(variable)
    if not url:
        raise HTTPException(503, "ACCOUNT_SERVICE_UNAVAILABLE")
    for prefix in ("postgresql+asyncpg://", "postgresql+psycopg://"):
        if url.startswith(prefix):
            url = "postgresql://" + url[len(prefix):]
            break
    return psycopg.connect(url, connect_timeout=5, prepare_threshold=None, row_factory=dict_row)


def set_account_scope(connection: psycopg.Connection[DictRow], user_id: UUID) -> None:
    connection.execute("SELECT set_config('app.user_id', %s, true)", (str(user_id),))


def account_state(connection: psycopg.Connection[DictRow], user_id: UUID) -> Account:
    row = connection.execute(
        """
        SELECT p.user_id, p.display_name, p.avatar_url, p.language, p.ui_mode, p.experience,
               p.age_bracket, p.is_minor, p.consent_status, p.onboarding_step,
               p.disclaimer_version, w.id AS wallet_id, w.cash_paise
          FROM public.profiles p
          JOIN public.users u ON u.id = p.user_id AND u.deleted_at IS NULL
          JOIN public.wallets w ON w.user_id = p.user_id AND w.status = 'active'
         WHERE p.user_id = %s
        """,
        (user_id,),
    ).fetchone()
    if row is None:
        raise HTTPException(401, "ACCOUNT_UNAVAILABLE")
    if row["disclaimer_version"] != DISCLAIMER_VERSION:
        row["onboarding_step"] = 1
    row["disclaimer_version"] = DISCLAIMER_VERSION
    return Account.model_validate(row)
