"""Authenticated account export, consent history and deletion."""

import asyncio
import csv
import io
import json
import logging
import os
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID
from zipfile import ZIP_DEFLATED, ZipFile

import psycopg
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.accounts import connect, set_account_scope
from app.authentication import (
    SignedInUser,
    clear_refresh,
    require_recent_google,
    require_web_origin,
)
from app.market_stream import offer
from app.probe_google import verify_google_claims
from app.support import limiter
from app.trading_api import marks_for, watcher
from app.trading_rules import ExecutionMarket

router = APIRouter(prefix="/api/me")
logger = logging.getLogger(__name__)
CSV_FILES = {"wallets", "orders", "fills", "trades", "ledger"}


class Reauthenticate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    credential: str = Field(min_length=1, max_length=8192)


class DeleteAccount(Reauthenticate):
    confirm: Literal[True]


class ExportStatus(BaseModel):
    id: UUID
    status: Literal["pending", "ready"]
    requested_at: datetime
    expires_at: datetime


class NoticeAcceptance(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal["2026-12-09"]


def authorize_privacy(user_id: UUID, credential: str) -> None:
    audience = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    if not audience:
        raise HTTPException(503, "GOOGLE_KEYS_UNAVAILABLE")
    status, claims = verify_google_claims(credential, audience)
    if status == "GOOGLE_KEYS_UNAVAILABLE":
        raise HTTPException(503, status)
    sub = claims.get("sub")
    if status != "verified" or not isinstance(sub, str):
        raise HTTPException(403, "GOOGLE_REAUTH_REQUIRED")
    require_recent_google(claims)
    with connect() as db:
        set_account_scope(db, user_id)
        row = db.execute("SELECT public.fn_privacy_identity(%s,%s) AS matches", (user_id, sub)).fetchone()
        if not row or not row["matches"]:
            raise HTTPException(403, "GOOGLE_REAUTH_REQUIRED")


def create_archive(bundle: dict[str, Any]) -> bytes:
    buffer = io.BytesIO()
    with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
        for name, data in bundle.items():
            archive.writestr(f"{name}.json", json.dumps(data, ensure_ascii=False, indent=2, default=str))
            if name in CSV_FILES and data:
                stream = io.StringIO(newline="")
                columns = sorted({key for row in data for key in row})
                writer = csv.DictWriter(stream, columns)
                writer.writeheader()
                for row in data:
                    cleaned = {}
                    for key, value in row.items():
                        text = json.dumps(value, ensure_ascii=False, default=str) if isinstance(value, (dict, list)) else value
                        # CSV exports can be opened by spreadsheet apps.
                        if isinstance(text, str) and text.lstrip().startswith(("=", "+", "-", "@")):
                            text = "'" + text
                        cleaned[key] = text
                    writer.writerow(cleaned)
                archive.writestr(f"{name}.csv", stream.getvalue())
            elif name in CSV_FILES:
                archive.writestr(f"{name}.csv", "")
    return buffer.getvalue()


def build_export(user_id: UUID, request_id: UUID) -> None:
    try:
        with connect() as db:
            set_account_scope(db, user_id)
            row = db.execute("""
                SELECT id FROM public.data_requests WHERE id=%s AND user_id=%s
                    AND archive IS NULL AND expires_at>now() FOR UPDATE
                """, (request_id, user_id)).fetchone()
            if row is None:
                return
            snapshot = db.execute("""
                SELECT (public.fn_privacy_export(%(user)s) || jsonb_build_object('journal', coalesce((
                    SELECT jsonb_agg(jsonb_build_object(
                        'id', j.id, 'trade_id', j.trade_id, 'notes', j.notes, 'tags',
                        CASE WHEN t.exit_reason IN ('stop_out','square_off')
                            THEN array_append(j.tags, 'AUTO_CLOSED') ELSE j.tags END,
                        'created_at', j.created_at) ORDER BY j.created_at,j.id)
                    FROM public.journal_entries j JOIN public.trades t ON t.id=j.trade_id AND t.user_id=j.user_id
                    WHERE j.user_id=%(user)s
                ), '[]'::jsonb)) || CASE WHEN EXISTS (
                    SELECT 1 FROM public.replay_sessions WHERE user_id=%(user)s
                ) THEN jsonb_build_object('replay', jsonb_build_object(
                    'sessions', coalesce((SELECT jsonb_agg(to_jsonb(s)-'candle_snapshot'-'market_metadata'-'fx_rates'-'clock_at')
                        FROM public.replay_sessions s WHERE s.user_id=%(user)s),'[]'),
                    'wallets', coalesce((SELECT jsonb_agg(to_jsonb(w))
                        FROM public.replay_wallets w WHERE w.user_id=%(user)s),'[]'),
                    'orders', coalesce((SELECT jsonb_agg(to_jsonb(o)-'idem_key')
                        FROM public.replay_orders o WHERE o.user_id=%(user)s),'[]'),
                    'fills', coalesce((SELECT jsonb_agg(to_jsonb(f))
                        FROM public.replay_fills f WHERE f.user_id=%(user)s),'[]'),
                    'positions', coalesce((SELECT jsonb_agg(to_jsonb(p))
                        FROM public.replay_positions p WHERE p.user_id=%(user)s),'[]')
                )) ELSE '{}'::jsonb END || CASE WHEN EXISTS (
                    SELECT 1 FROM public.order_proposals WHERE user_id=%(user)s
                ) THEN jsonb_build_object('order_proposals', (
                    SELECT jsonb_agg(to_jsonb(p)-'token_hash'-'params_hash')
                    FROM public.order_proposals p WHERE p.user_id=%(user)s
                )) ELSE '{}'::jsonb END)::text AS bundle
            """, {"user": user_id}).fetchone()
            if snapshot and snapshot["bundle"] is not None:
                db.execute("UPDATE public.data_requests SET archive=%s WHERE id=%s AND user_id=%s",
                           (create_archive(json.loads(snapshot["bundle"], parse_float=Decimal)), request_id, user_id))
    except psycopg.Error:
        logger.warning("An account export could not complete and can retry on the next status request")


@router.post("/export", status_code=202)
@limiter.limit("6/hour")
def request_export(request: Request, user_id: SignedInUser, body: Reauthenticate,
                   background_tasks: BackgroundTasks) -> ExportStatus:
    require_web_origin(request)
    authorize_privacy(user_id, body.credential)
    with connect() as db:
        set_account_scope(db, user_id)
        row = db.execute("""
            INSERT INTO public.data_requests (user_id)
                SELECT id FROM public.users WHERE id=%s AND deleted_at IS NULL
            ON CONFLICT (user_id,request_day) DO NOTHING RETURNING id,requested_at,expires_at
            """, (user_id,)).fetchone()
        if row is None:
            raise HTTPException(429, "DAILY_EXPORT_LIMIT")
    status = ExportStatus(id=row["id"], status="pending", requested_at=row["requested_at"], expires_at=row["expires_at"])
    background_tasks.add_task(build_export, user_id, status.id)
    return status


@router.get("/export")
@limiter.limit("30/minute")
def export_status(request: Request, user_id: SignedInUser, background_tasks: BackgroundTasks) -> ExportStatus | None:
    with connect() as db:
        set_account_scope(db, user_id)
        row = db.execute("""
            SELECT id,requested_at,expires_at,archive IS NOT NULL AS ready FROM public.data_requests
            WHERE user_id=%s AND expires_at>now() ORDER BY requested_at DESC LIMIT 1
            """, (user_id,)).fetchone()
    if row is None:
        return None
    if not row["ready"]:
        background_tasks.add_task(build_export, user_id, row["id"])
    return ExportStatus(id=row["id"], status="ready" if row["ready"] else "pending",
                        requested_at=row["requested_at"], expires_at=row["expires_at"])


@router.get("/export/{request_id}/file")
@limiter.limit("12/minute")
def download_export(request: Request, user_id: SignedInUser, request_id: UUID) -> Response:
    with connect() as db:
        set_account_scope(db, user_id)
        row = db.execute("""
            SELECT archive FROM public.data_requests WHERE id=%s AND user_id=%s AND expires_at>now()
            """, (request_id, user_id)).fetchone()
    if row is None:
        raise HTTPException(404, "EXPORT_UNAVAILABLE")
    if row["archive"] is None:
        raise HTTPException(409, "EXPORT_PENDING")
    return Response(row["archive"], media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="riskfree-desk-export.zip"'})


def margin_symbols(user_id: UUID) -> set[str]:
    with connect() as db:
        set_account_scope(db, user_id)
        return {row["symbol"] for row in db.execute("""
            SELECT DISTINCT symbol FROM public.positions WHERE user_id=%s AND product IN ('intraday','forex')
            """, (user_id,)).fetchall()}


@router.delete("", status_code=204)
@limiter.limit("6/hour")
async def delete_account(request: Request, response: Response, user_id: SignedInUser, body: DeleteAccount) -> None:
    require_web_origin(request)
    await run_in_threadpool(authorize_privacy, user_id, body.credential)
    hub = watcher(request)
    symbols = await run_in_threadpool(margin_symbols, user_id)
    try:
        async with asyncio.timeout(6):
            marks = await marks_for(hub, symbols)
    except TimeoutError:
        marks = {}

    def delete_with_positions(prices: dict[str, ExecutionMarket]) -> None:
        with connect() as db:
            set_account_scope(db, user_id)
            hub.trading.close_for_account_deletion(db, user_id, prices)
            result = db.execute("SELECT public.fn_account_deletion(%s) AS deleted", (user_id,)).fetchone()
            if not result or not result["deleted"]:
                raise HTTPException(409, "ACCOUNT_UNAVAILABLE")

    await run_in_threadpool(delete_with_positions, marks)
    async with hub.registry_lock:
        hub._replace([], [], user_id)
        for queue in hub.listeners.get(user_id, ()):
            offer(queue, {"type": "account_revoked"})
    clear_refresh(response)


@router.get("/consents")
@limiter.limit("30/minute")
def consent_history(request: Request, user_id: SignedInUser) -> list[dict[str, Any]]:
    with connect() as db:
        set_account_scope(db, user_id)
        return db.execute("""
            SELECT type,version,accepted_at FROM public.consents WHERE user_id=%s ORDER BY accepted_at DESC
            """, (user_id,)).fetchall()


@router.post("/consents/privacy", status_code=204)
@limiter.limit("10/minute")
def accept_notice(request: Request, user_id: SignedInUser, body: NoticeAcceptance) -> None:
    require_web_origin(request)
    with connect() as db:
        set_account_scope(db, user_id)
        db.execute("""
            INSERT INTO public.consents (user_id,type,version) VALUES (%s,'privacy',%s) ON CONFLICT DO NOTHING
            """, (user_id, body.version))
