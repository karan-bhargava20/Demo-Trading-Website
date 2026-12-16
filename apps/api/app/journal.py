"""Private trade reflections backed by the live trade ledger."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field

from app.accounts import connect, set_account_scope
from app.authentication import SignedInUser
from app.support import limiter

router = APIRouter(prefix="/api/journal")
MistakeTag = Literal["FOMO", "MOVED_STOP_LOSS", "OVERSIZED", "NO_PLAN"]

ENTRIES = sql.SQL("""
    SELECT j.id,j.trade_id,j.notes,j.tags,j.created_at,t.symbol,t.product,t.side,
           t.realized_paise,t.opened_at,t.closed_at,coalesce(t.exit_reason IN ('stop_out','square_off'),false) AS auto_closed
    FROM public.journal_entries j
    JOIN public.trades t ON t.id=j.trade_id AND t.user_id=j.user_id
    WHERE j.user_id=%(user)s
""")


class Entry(BaseModel):
    id: UUID
    trade_id: UUID
    created_at: datetime
    opened_at: datetime
    closed_at: datetime
    symbol: str
    product: str
    side: Literal["buy", "sell"]
    realized_paise: int
    notes: str
    tags: list[MistakeTag]
    auto_closed: bool


class OrderNote(BaseModel):
    id: UUID
    symbol: str
    updated_at: datetime


class JournalPage(BaseModel):
    entries: list[Entry]
    next_cursor: UUID | None
    insufficient_funds: list[OrderNote]


class CreateEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    trade_id: UUID


class EditEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notes: str = Field(max_length=2000, pattern=r"^[^\x00]*$")
    tags: list[MistakeTag] = Field(max_length=4)


@router.get("")
@limiter.limit("30/minute")
def list_entries(request: Request, user_id: SignedInUser, limit: Annotated[int, Query(ge=1, le=100)] = 25,
                 before: UUID | None = None) -> JournalPage:
    with connect() as db:
        set_account_scope(db, user_id)
        rows = db.execute(ENTRIES + sql.SQL("""
            AND (%(before)s::uuid IS NULL OR (j.created_at,j.id) < (
                SELECT created_at,id FROM public.journal_entries WHERE id=%(before)s AND user_id=%(user)s
            ))
            ORDER BY j.created_at DESC,j.id DESC LIMIT %(limit)s
        """), {"user": user_id, "before": before, "limit": limit + 1}).fetchall()
        cancellations = db.execute("""
            SELECT id,symbol,updated_at FROM public.orders
            WHERE user_id=%s AND status='cancelled_insufficient_funds' ORDER BY updated_at DESC,id DESC LIMIT 25
        """, (user_id,)).fetchall() if before is None else []
    entries = [Entry.model_validate(row) for row in rows[:limit]]
    return JournalPage(entries=entries, next_cursor=entries[-1].id if len(rows) > limit else None,
                       insufficient_funds=[OrderNote.model_validate(row) for row in cancellations])


@router.post("")
@limiter.limit("20/minute")
def create_entry(request: Request, user_id: SignedInUser, body: CreateEntry) -> Entry:
    with connect() as db:
        set_account_scope(db, user_id)
        db.execute("""
            INSERT INTO public.journal_entries (trade_id,user_id,created_at)
            SELECT id,user_id,closed_at FROM public.trades WHERE id=%s AND user_id=%s AND closed_at IS NOT NULL
            ON CONFLICT (trade_id) DO NOTHING
        """, (body.trade_id, user_id))
        row = db.execute(ENTRIES + sql.SQL(" AND j.trade_id=%(trade)s"),
                         {"user": user_id, "trade": body.trade_id}).fetchone()
        if row is None:
            raise HTTPException(404, "JOURNAL_TRADE_NOT_FOUND")
        return Entry.model_validate(row)


@router.patch("/{entry_id}")
@limiter.limit("30/minute")
def edit_entry(request: Request, user_id: SignedInUser, entry_id: UUID, body: EditEntry) -> Entry:
    with connect() as db:
        set_account_scope(db, user_id)
        altered = db.execute("""
            UPDATE public.journal_entries SET notes=%s,tags=%s
            WHERE id=%s AND user_id=%s RETURNING id
        """, (body.notes, list(dict.fromkeys(body.tags)), entry_id, user_id)).fetchone()
        if altered is None:
            raise HTTPException(404, "JOURNAL_ENTRY_NOT_FOUND")
        row = db.execute(ENTRIES + sql.SQL(" AND j.id=%(id)s"), {"user": user_id, "id": entry_id}).fetchone()
        assert row is not None
        return Entry.model_validate(row)
