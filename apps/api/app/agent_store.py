"""Account-scoped consent, usage quotas, and non-executable order proposals."""

from datetime import UTC, datetime
from secrets import token_urlsafe
from uuid import UUID

from fastapi import HTTPException
from psycopg.types.json import Jsonb

from app.accounts import connect, set_account_scope
from app.authentication import digest
from app.trading_rules import OrderInput, TradingError
from app.trading_store import Db, request_hash

CONSENT_VERSION = "2026-12-18-browser-speech"


def account_state(user: UUID) -> tuple[bool, bool, str, str, str]:
    with connect() as db:
        set_account_scope(db, user)
        row = db.execute("""
            SELECT is_minor, language, ui_mode, display_name, EXISTS (
                SELECT 1 FROM public.consents WHERE user_id=%s AND type='ai_third_party' AND version=%s
            ) consent FROM public.profiles WHERE user_id=%s
            """, (user, CONSENT_VERSION, user)).fetchone()
    if not row:
        raise HTTPException(401, "AUTH_REQUIRED")
    return (bool(row["is_minor"]), bool(row["consent"]), str(row["language"]),
            str(row["ui_mode"] or ""), str(row["display_name"] or ""))


def accept(user: UUID) -> None:
    with connect() as db:
        set_account_scope(db, user)
        db.execute("""
            INSERT INTO public.consents (user_id,type,version) VALUES (%s,'ai_third_party',%s)
            ON CONFLICT DO NOTHING
            """, (user, CONSENT_VERSION))


def next_tip(user: UUID) -> str | None:
    with connect() as db:
        set_account_scope(db, user)
        used = {row["feature_key"] for row in db.execute("""
            SELECT feature_key FROM public.feature_usage WHERE user_id=%s
            UNION SELECT feature_key FROM public.usage_events WHERE user_id=%s
            """, (user, user))}
    for feature, label in (("journal", "keeping a trade journal"), ("replay", "practising with replay"),
                           ("analytics", "reviewing your paper-trading results")):
        if feature not in used:
            return f"Try asking me about {label}."
    return None

def charge(user: UUID, metric: str, units: int, daily: int, global_limits: tuple[int, int]) -> None:
    now = datetime.now(UTC)
    day = now.replace(hour=0, minute=0, second=0, microsecond=0)
    hour = now.replace(minute=0, second=0, microsecond=0)
    if units > min(daily, *global_limits):
        raise HTTPException(429, "AI_QUOTA_REACHED")
    with connect() as db:
        set_account_scope(db, user)
        if not db.execute("""
            INSERT INTO public.usage_counters (user_id,day,metric,count) VALUES (%s,%s,%s,%s)
            ON CONFLICT (user_id,day,metric) DO UPDATE SET count=usage_counters.count+excluded.count
                WHERE usage_counters.count+excluded.count<=%s
            RETURNING count
            """, (user, day.date(), metric, units, daily)).fetchone():
            raise HTTPException(429, "AI_QUOTA_REACHED")
        for suffix, window, ceiling in zip(("daily", "hourly"), (day, hour), global_limits, strict=True):
            if not db.execute("""
                INSERT INTO public.agent_quota_windows (metric,window_start,count) VALUES (%s,%s,%s)
                ON CONFLICT (metric,window_start) DO UPDATE SET count=agent_quota_windows.count+excluded.count
                    WHERE agent_quota_windows.count+excluded.count<=%s
                RETURNING count
                """, (f"{metric}:{suffix}", window, units, ceiling)).fetchone():
                raise HTTPException(429, "AI_QUOTA_REACHED")
        db.execute("DELETE FROM public.agent_quota_windows WHERE window_start<%s-interval '2 days'", (day,))


def create_proposal(user: UUID, order: OrderInput) -> tuple[str, str]:
    token = token_urlsafe(32)
    with connect() as db:
        set_account_scope(db, user)
        row = db.execute("""
            INSERT INTO public.order_proposals(user_id,params,params_hash,token_hash,expires_at)
            VALUES (%s,%s,%s,%s,now()+interval '60 seconds') RETURNING expires_at
            """, (user, Jsonb(order.model_dump(mode="json")), request_hash(order, None), digest(token))).fetchone()
    assert row is not None
    return token, row["expires_at"].isoformat()


def proposal(db: Db, user: UUID, token_hash: str, *, lock: bool = False) -> tuple[UUID, OrderInput]:
    suffix = " FOR UPDATE" if lock else ""
    row = db.execute("""
        SELECT id,params,params_hash FROM public.order_proposals
        WHERE user_id=%s AND token_hash=%s AND status='proposed' AND expires_at>clock_timestamp()
        """ + suffix, (user, token_hash)).fetchone()
    if not row:
        raise TradingError("PROPOSAL_UNAVAILABLE", 404)
    order = OrderInput.model_validate(row["params"])
    if row["params_hash"] != request_hash(order, None):
        raise TradingError("PROPOSAL_UNAVAILABLE", 404)
    return row["id"], order


def proposal_terms(user: UUID, token_hash: str) -> OrderInput:
    with connect() as db:
        set_account_scope(db, user)
        _, order = proposal(db, user, token_hash)
        return order
