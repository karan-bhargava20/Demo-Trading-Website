"""Historical market replay with its own balances and serialized execution."""

import asyncio
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from app.accounts import connect, set_account_scope
from app.authentication import SignedInUser
from app.market_feeds import Candle, FeedUnavailable
from app.markets import IST, Instrument, equity_tick, instruments
from app.order_watcher import recovery_match
from app.pricing import PriceService, Quote
from app.support import limiter
from app.trading import check_mode, deadline, trading_profile
from app.trading_api import IdempotencyKey
from app.trading_rules import (
    Cost,
    ExecutionMarket,
    OrderInput,
    TradingError,
    cost,
    dec,
    paise,
    reserve_cost,
    rules,
    validate_prices,
)
from app.trading_store import (
    Db,
    allocate,
    cash_delta,
    proportional,
    request_hash,
    required_funds,
)

router = APIRouter(prefix="/api/replay")
SPEED = Annotated[int, Field(strict=True, ge=1, le=10)]
WINDOW = 480
WARMUP = 20
SESSION_FIELDS = "id,user_id,symbol,start_ts,end_ts,replay_timestamp,clock_at,speed,playing,market_metadata,fx_rates"


class NewReplay(BaseModel):
    model_config = ConfigDict(extra="forbid")
    symbol: str = Field(min_length=1, max_length=24)
    preset_inr: int = Field(default=500_000, strict=True)
    speed: SPEED = 1


class Playback(BaseModel):
    model_config = ConfigDict(extra="forbid")
    speed: SPEED
    playing: bool


class Advance(BaseModel):
    model_config = ConfigDict(extra="forbid")


def scoped_session(db: Db, user: UUID, session: UUID, *, lock: bool = False) -> DictRow:
    query = f"SELECT {SESSION_FIELDS} FROM public.replay_sessions WHERE user_id=%s AND id=%s"
    row = db.execute(query + (" FOR UPDATE" if lock else ""), (user, session)).fetchone()
    if row is None:
        raise HTTPException(404, "REPLAY_NOT_FOUND")
    return row


def visible_candles(db: Db, user: UUID, session: UUID, limit: int) -> list[Candle]:
    rows = db.execute("""
        SELECT c.time,c.open,c.high,c.low,c.close,c.volume
        FROM public.replay_sessions s, jsonb_to_recordset(s.candle_snapshot)
            AS c(time bigint, open float8, high float8, low float8, close float8, volume float8)
        WHERE s.id=%s AND s.user_id=%s AND to_timestamp(c.time+60)<=s.replay_timestamp
        ORDER BY c.time DESC LIMIT %s
    """, (session, user, limit)).fetchall()
    return [Candle.model_validate(row) for row in reversed(rows)]


async def price_snapshot(prices: PriceService, item: Instrument) -> tuple[list[Candle], dict[str, str], dict[str, str]]:
    history = await prices.candles(item, "1m", WINDOW, None)
    now = datetime.now(UTC).timestamp()
    bars = [bar for bar in history.candles if bar.time + 60 <= now]
    if len(bars) <= WARMUP:
        raise FeedUnavailable
    metadata: dict[str, str] = {}
    fx_rates: dict[str, str] = {}
    if item.asset == "crypto":
        values = await prices.metadata(item)
        if not values["tradable"]:
            raise TradingError("SYMBOL_NOT_TRADABLE")
        metadata = {key: str(values[key]) for key in ("tick_size", "lot", "min_order_value")}
        start = datetime.fromtimestamp(bars[0].time, UTC) - timedelta(days=7)
        end = datetime.fromtimestamp(bars[-1].time + 60, UTC)
        daily = await prices.yahoo.history(instruments()[rules()["fx"]["symbol"]], "1D", start, end + timedelta(days=1))
        for bar in daily:
            day = datetime.fromtimestamp(bar.time, IST).date()
            # Exclude the unfinished current-day daily price.
            if day < datetime.now(IST).date():
                fx_rates[day.isoformat()] = str(bar.close)
        if not fx_rates or min(fx_rates) > datetime.fromtimestamp(bars[0].time, IST).date().isoformat():
            raise TradingError("FX_UNAVAILABLE", 503)
    return bars, metadata, fx_rates


class ReplayTradingService:
    @staticmethod
    def state(db: Db, row: DictRow) -> dict[str, Any]:
        key = (row["id"], row["user_id"])
        wallet = db.execute("""
            SELECT initial_paise,cash_paise FROM public.replay_wallets WHERE replay_session_id=%s AND user_id=%s
        """, key).fetchone()
        positions = db.execute("""
            SELECT product,quantity,average_price,margin_paise FROM public.replay_positions
            WHERE replay_session_id=%s AND user_id=%s ORDER BY product
        """, key).fetchall()
        orders = db.execute("""
            SELECT o.id,o.body,o.status,o.reason,f.price,f.filled_at,f.fees_paise,f.fx_fallback
            FROM public.replay_orders o LEFT JOIN public.replay_fills f ON f.order_id=o.id AND f.user_id=o.user_id
            WHERE o.replay_session_id=%s AND o.user_id=%s ORDER BY o.created_at DESC,o.id DESC LIMIT 100
        """, key).fetchall()
        return {**{name: row[name] for name in ("id", "symbol", "replay_timestamp", "end_ts", "speed", "playing")},
                "wallet": wallet, "positions": positions, "orders": orders}

    @staticmethod
    def position(db: Db, row: DictRow, order: OrderInput) -> DictRow | None:
        return db.execute("""
            SELECT * FROM public.replay_positions WHERE replay_session_id=%s AND user_id=%s AND product=%s
        """, (row["id"], row["user_id"], order.product)).fetchone()

    @staticmethod
    def market(row: DictRow, bar: Candle) -> tuple[ExecutionMarket, bool]:
        item = instruments()[row["symbol"]]
        metadata = row["market_metadata"]
        stamp = datetime.fromtimestamp(bar.time + 60, UTC)
        price = dec(bar.close)
        day = stamp.astimezone(IST).date().isoformat()
        rates = row["fx_rates"]
        chosen = max((key for key in rates if key <= day), default=None)
        fx = dec(rates[chosen]) if chosen else None
        quote = Quote(bid=price, ask=price, last=price, ts=stamp, source=item.source, age_ms=0)
        market = ExecutionMarket(item, quote, dec(metadata["tick_size"]) if metadata else item.tick_size or equity_tick(price),
                                 dec(metadata["lot"]) if metadata else item.lot or Decimal(1),
                                 dec(metadata.get("min_order_value", 0)), fx)
        return market, chosen is not None and chosen != day

    @staticmethod
    def available(db: Db, row: DictRow, exclude: UUID | None = None) -> int:
        key = (row["id"], row["user_id"])
        funds = db.execute("""
            SELECT w.cash_paise
                -(SELECT coalesce(sum(margin_paise),0) FROM public.replay_positions
                  WHERE replay_session_id=w.replay_session_id AND user_id=w.user_id)
                -(SELECT coalesce(sum(reserved_paise),0) FROM public.replay_orders
                  WHERE replay_session_id=w.replay_session_id AND user_id=w.user_id
                    AND status='pending' AND id IS DISTINCT FROM %s) AS available
            FROM public.replay_wallets w WHERE w.replay_session_id=%s AND w.user_id=%s
        """, (exclude, *key)).fetchone()
        assert funds is not None
        return int(funds["available"])

    @staticmethod
    def queue(db: Db, row: DictRow, order: OrderInput, at: datetime, reserved: int = 0,
              key: str | None = None, group: UUID | None = None, reduce_only: bool = False) -> DictRow:
        result = db.execute("""
            INSERT INTO public.replay_orders (replay_session_id,user_id,body,created_at,expires_at,reserved_paise,
                                              idem_key,oco_group,reduce_only)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id,body,status
        """, (row["id"], row["user_id"], Jsonb(order.model_dump(mode="json")), at, deadline(order, at),
              reserved, key, group, reduce_only)).fetchone()
        assert result is not None
        return result

    def settle(self, db: Db, row: DictRow, pending: DictRow, order: OrderInput, market: ExecutionMarket,
               match: Cost, fx_fallback: bool, *, forced: bool = False) -> list[tuple[DictRow, OrderInput]]:
        session, owner, order_id, at = row["id"], row["user_id"], pending["id"], market.quote.ts
        current = self.position(db, row, order)
        split = allocate(order, current, match, market)
        allowed = self.available(db, row, order_id) if split.opening else 0
        if (pending.get("reduce_only") and split.opening) or (
            order.product in {"delivery", "crypto"} and split.new_qty < 0
        ) or (split.opening and not forced and required_funds(order, match, split) > max(0, allowed)):
            db.execute("""
                UPDATE public.replay_orders SET status='cancelled',reason='INSUFFICIENT_FUNDS',reserved_paise=0
                WHERE id=%s AND replay_session_id=%s AND user_id=%s
            """, (order_id, session, owner))
            return []
        db.execute("""
            UPDATE public.replay_wallets SET cash_paise=greatest(0,cash_paise+%s)
            WHERE replay_session_id=%s AND user_id=%s
        """, (cash_delta(order, match, split), session, owner))
        db.execute("""
            INSERT INTO public.replay_fills (replay_session_id,user_id,order_id,filled_at,price,quantity,turnover_paise,
                                             fees_paise,realized_paise,fx_fallback)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        """, (session, owner, order_id, at, match.price, order.quantity, match.turnover, match.total_fees,
              split.gross - split.released_fees - split.exit_fees if split.closing else None, fx_fallback))
        db.execute("""
            UPDATE public.replay_orders SET status='filled',reserved_paise=0
            WHERE id=%s AND replay_session_id=%s AND user_id=%s
        """, (order_id, session, owner))
        if pending.get("oco_group"):
            db.execute("""
                UPDATE public.replay_orders SET status='cancelled',reason='OCO_FILLED',reserved_paise=0
                WHERE replay_session_id=%s AND user_id=%s AND oco_group=%s AND status='pending'
            """, (session, owner, pending["oco_group"]))
        if split.closing and split.closing == abs(split.old_qty):
            db.execute("""
                UPDATE public.replay_orders SET status='cancelled',reason='POSITION_CLOSED',reserved_paise=0
                WHERE replay_session_id=%s AND user_id=%s AND body->>'product'=%s
                    AND oco_group IS NOT NULL AND status='pending'
            """, (session, owner, order.product))
        if split.new_qty:
            surviving = abs(split.old_qty) - split.closing
            old = current if current and surviving else None
            average = ((old["average_price"] * surviving if old else 0) + match.price * split.opening) / abs(split.new_qty)
            db.execute("""
                INSERT INTO public.replay_positions (replay_session_id,user_id,product,quantity,average_price,
                    margin_paise,cost_paise,entry_fees_paise,opened_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (replay_session_id,product) DO UPDATE SET quantity=excluded.quantity,
                    average_price=excluded.average_price, margin_paise=excluded.margin_paise, cost_paise=excluded.cost_paise,
                    entry_fees_paise=excluded.entry_fees_paise,opened_at=excluded.opened_at
            """, (session, owner, order.product, split.new_qty, average,
                  (old["margin_paise"] - split.released_margin if old else 0) + split.new_margin,
                  (old["cost_paise"] - split.released_cost if old else 0)
                  + proportional(match.turnover, split.opening, order.quantity),
                  (old["entry_fees_paise"] - split.released_fees if old else 0) + split.new_fees,
                  old["opened_at"] if old else at))
        else:
            db.execute("DELETE FROM public.replay_positions WHERE replay_session_id=%s AND user_id=%s AND product=%s",
                       (session, owner, order.product))
        brackets = []
        if order.stop_loss and split.opening:
            group = uuid4()
            common = {"symbol": order.symbol, "product": order.product, "side": "sell" if order.side == "buy" else "buy",
                      "quantity": split.opening, "validity": order.validity}
            stop = OrderInput.model_validate(common | {"type": "sl_m", "trigger_price": order.stop_loss})
            stop_row = self.queue(db, row, stop, at, group=group, reduce_only=True)
            brackets.append((stop_row | {"oco_group": group, "reduce_only": True}, stop))
            if order.take_profit:
                target = OrderInput.model_validate(common | {"type": "tp", "limit_price": order.take_profit})
                target_row = self.queue(db, row, target, at, group=group, reduce_only=True)
                brackets.append((target_row | {"oco_group": group, "reduce_only": True}, target))
        return brackets

    def process_bar(self, db: Db, row: DictRow, bar: Candle) -> None:
        market, fallback = self.market(row, bar)
        stamp = market.quote.ts
        key = (row["id"], row["user_id"])
        pending = db.execute("""
            SELECT * FROM public.replay_orders WHERE replay_session_id=%s AND user_id=%s AND status='pending'
            ORDER BY created_at, CASE WHEN oco_group IS NOT NULL AND body->>'type'='sl_m' THEN 0 ELSE 1 END,id
        """, key).fetchall()
        resolved_groups = set()
        for entry in pending:
            if entry["oco_group"] in resolved_groups or entry["created_at"] > stamp - timedelta(minutes=1):
                continue
            if entry["expires_at"] <= stamp - timedelta(minutes=1):
                db.execute("""
                    UPDATE public.replay_orders SET status='expired',reserved_paise=0
                    WHERE id=%s AND replay_session_id=%s AND user_id=%s AND status='pending'
                """, (entry["id"], *key))
                continue
            order = OrderInput.model_validate(entry["body"])
            matched, activated = ((cost(order, market, base=dec(bar.open)), False) if order.type == "market"
                                  else recovery_match(order, market, bar, entry["triggered"]))
            if matched:
                if entry["oco_group"] and db.execute("""
                    SELECT 1 FROM public.replay_orders WHERE id=%s AND replay_session_id=%s AND user_id=%s
                        AND status='pending'
                """, (entry["id"], *key)).fetchone() is None:
                    continue
                brackets = self.settle(db, row, entry, order, market, matched, fallback)
                if entry["oco_group"]:
                    resolved_groups.add(entry["oco_group"])
                # An entry at the candle open installs protection before that candle's range develops.
                # Orders that first cross inside the range install protection for the next candle.
                if matched.reference == dec(bar.open):
                    for child, child_order in brackets:  # Stop before target.
                        child_fill, _ = recovery_match(child_order, market, bar, False)
                        if child_fill is not None:
                            self.settle(db, row, child, child_order, market, child_fill, fallback)
                            break
            elif activated and not entry["triggered"]:
                db.execute("""
                    UPDATE public.replay_orders SET triggered=true
                    WHERE id=%s AND replay_session_id=%s AND user_id=%s AND status='pending'
                """, (entry["id"], *key))
        positions = db.execute("""
            SELECT * FROM public.replay_positions WHERE replay_session_id=%s AND user_id=%s
                AND product IN ('intraday','forex') ORDER BY product
        """, key).fetchall()
        for position in positions:
            qty = position["quantity"]
            finish = rules()["square_off_ist"]["forex" if position["product"] == "forex" else "equity_intraday"]
            local = stamp.astimezone(IST)
            adverse = dec(bar.low if qty > 0 else bar.high)
            loss = -paise((adverse - position["average_price"]) * qty / market.item.quote_per_units)
            stopped = loss * 100 >= position["margin_paise"] * rules()["risk"]["stop_out_pct"]
            if stopped or local.time() >= time.fromisoformat(finish) or local.date() > position["opened_at"].astimezone(IST).date():
                order = OrderInput(symbol=row["symbol"], product=position["product"], side="sell" if qty > 0 else "buy",
                                   quantity=abs(qty))
                forced = self.queue(db, row, order, stamp)
                self.settle(db, row, forced, order, market,
                            cost(order, market, base=adverse if stopped else dec(bar.close)), fallback, forced=True)

    def advance(self, db: Db, row: DictRow, *, step: bool) -> list[Candle]:
        cursor = row["replay_timestamp"]
        now = datetime.now(UTC)
        elapsed = max(0, (now - row["clock_at"]).total_seconds())
        target = min(row["end_ts"], cursor + timedelta(seconds=elapsed * row["speed"])) if row["playing"] else row["end_ts"]
        rows = db.execute("""
            SELECT c.time,c.open,c.high,c.low,c.close,c.volume
            FROM public.replay_sessions s, jsonb_to_recordset(s.candle_snapshot)
                AS c(time bigint, open float8, high float8, low float8, close float8, volume float8)
            WHERE s.id=%s AND s.user_id=%s AND to_timestamp(c.time+60)>s.replay_timestamp
                AND to_timestamp(c.time+60)<=%s
            ORDER BY c.time LIMIT %s
        """, (row["id"], row["user_id"], target, 1 if step else WINDOW)).fetchall()
        bars = [Candle.model_validate(candle) for candle in rows]
        for bar in bars:
            self.process_bar(db, row, bar)
        if step:
            target = datetime.fromtimestamp(bars[0].time + 60, UTC) if bars else cursor
        db.execute("""
            UPDATE public.replay_sessions SET replay_timestamp=%s, clock_at=%s, playing=%s WHERE id=%s AND user_id=%s
        """, (target, now, row["playing"] and target != row["end_ts"], row["id"], row["user_id"]))
        return bars


service = ReplayTradingService()


def persist_session(user: UUID, body: NewReplay, bars: list[Candle],
                    metadata: dict[str, str], fx: dict[str, str]) -> dict[str, Any]:
    start = datetime.fromtimestamp(bars[WARMUP - 1].time + 60, UTC)
    end = datetime.fromtimestamp(bars[-1].time + 60, UTC)
    with connect() as db:
        set_account_scope(db, user)
        trading_profile(db, user)
        session = db.execute("""
            INSERT INTO public.replay_sessions
                (user_id,symbol,start_ts,end_ts,replay_timestamp,speed,candle_snapshot,market_metadata,fx_rates)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id
        """, (user, body.symbol, start, end, start, body.speed, Jsonb([bar.model_dump() for bar in bars]),
              Jsonb(metadata), Jsonb(fx))).fetchone()
        assert session is not None
        db.execute("""
            INSERT INTO public.replay_wallets (replay_session_id,user_id,initial_paise,cash_paise)
            VALUES (%s,%s,%s,%s)
        """, (session["id"], user, body.preset_inr * 100, body.preset_inr * 100))
        return service.state(db, scoped_session(db, user, session["id"]))


@router.post("/sessions", status_code=201)
@limiter.limit("5/minute")
async def create(request: Request, user_id: SignedInUser, body: NewReplay) -> dict[str, Any]:
    item = instruments().get(body.symbol)
    if item is None or not item.tradable:
        raise TradingError("SYMBOL_NOT_TRADABLE")
    if body.preset_inr not in rules()["wallet"]["presets"]:
        raise TradingError("INVALID_PRESET")
    try:
        async with asyncio.timeout(20):
            bars, metadata, fx = await price_snapshot(request.app.state.prices, item)
    except (FeedUnavailable, TimeoutError) as exc:
        raise TradingError("REPLAY_HISTORY_UNAVAILABLE", 503) from exc
    return await run_in_threadpool(persist_session, user_id, body, bars, metadata, fx)


@router.get("/sessions")
@limiter.limit("30/minute")
def sessions(request: Request, user_id: SignedInUser) -> list[dict[str, Any]]:
    with connect() as db:
        set_account_scope(db, user_id)
        return db.execute("""
            SELECT id,symbol,replay_timestamp,created_at FROM public.replay_sessions WHERE user_id=%s
            ORDER BY created_at DESC,id DESC LIMIT 25
        """, (user_id,)).fetchall()


@router.get("/sessions/{session_id}/candles")
@limiter.limit("45/minute")
def candles(request: Request, user_id: SignedInUser, session_id: UUID,
            limit: Annotated[int, Query(ge=1, le=WINDOW)] = WINDOW) -> dict[str, Any]:
    with connect() as db:
        set_account_scope(db, user_id)
        row = scoped_session(db, user_id, session_id, lock=True)
        return {"session": service.state(db, row), "candles": visible_candles(db, user_id, session_id, limit)}


@router.post("/sessions/{session_id}/advance")
@limiter.limit("30/minute")
def advance(request: Request, user_id: SignedInUser, session_id: UUID, body: Advance) -> dict[str, Any]:
    with connect() as db:
        set_account_scope(db, user_id)
        row = scoped_session(db, user_id, session_id, lock=True)
        advanced = service.advance(db, row, step=not row["playing"])
        return {"session": service.state(db, scoped_session(db, user_id, session_id)),
                "candles": advanced}


@router.patch("/sessions/{session_id}/playback")
@limiter.limit("30/minute")
def playback(request: Request, user_id: SignedInUser, session_id: UUID, body: Playback) -> dict[str, Any]:
    with connect() as db:
        set_account_scope(db, user_id)
        row = scoped_session(db, user_id, session_id, lock=True)
        if row["playing"]:
            service.advance(db, row, step=False)
        db.execute("""
            UPDATE public.replay_sessions SET speed=%s,playing=(%s AND replay_timestamp<end_ts),clock_at=clock_timestamp()
            WHERE id=%s AND user_id=%s
        """, (body.speed, body.playing, session_id, user_id))
        return service.state(db, scoped_session(db, user_id, session_id))


@router.post("/sessions/{session_id}/orders", status_code=201)
@limiter.limit("30/minute")
def place(request: Request, user_id: SignedInUser, session_id: UUID, body: OrderInput,
          key: IdempotencyKey) -> dict[str, Any]:
    with connect() as db:
        set_account_scope(db, user_id)
        row = scoped_session(db, user_id, session_id, lock=True)
        existing = db.execute("""
            SELECT id,body,status FROM public.replay_orders WHERE replay_session_id=%s AND user_id=%s AND idem_key=%s
        """, (session_id, user_id, key)).fetchone()
        if existing:
            if request_hash(OrderInput.model_validate(existing["body"]), None) != request_hash(body, None):
                raise TradingError("IDEMPOTENCY_MISMATCH", 409)
            return existing
        if row["playing"]:
            service.advance(db, row, step=False)
            row = scoped_session(db, user_id, session_id)
        if body.symbol != row["symbol"]:
            raise TradingError("REPLAY_SYMBOL_MISMATCH")
        if row["replay_timestamp"] >= row["end_ts"]:
            raise TradingError("REPLAY_FINISHED")
        visible = visible_candles(db, user_id, session_id, 1)
        market, _ = service.market(row, visible[-1])
        check_mode(db, user_id, body, market)
        validate_prices(body, market)
        current = service.position(db, row, body)
        reserved = reserve_cost(body, market)
        split = allocate(body, current, reserved, market)
        if body.product in {"delivery", "crypto"} and split.new_qty < 0:
            raise TradingError("SHORT_NOT_ALLOWED")
        funds = service.available(db, row)
        balance = service.state(db, row)
        equity = balance["wallet"]["cash_paise"] if balance["wallet"] else 0
        for position in balance["positions"]:
            qty = dec(position["quantity"])
            equity += (paise(market.inr(market.quote.last, qty)) if position["product"] in {"crypto", "delivery"}
                       else paise(market.inr(market.quote.last - dec(position["average_price"]), qty)))
        if split.opening:
            if body.stop_loss is None and not body.no_stop_ack:
                raise TradingError("NO_STOP_ACK_REQUIRED")
            if body.stop_loss is not None:
                entry = body.limit_price or body.trigger_price or market.quote.last
                risk = paise(market.inr(abs(entry - body.stop_loss), body.quantity)) * 100
                if risk > max(1, equity) * rules()["risk"]["risk_hard_cap_pct"]:
                    raise TradingError("RISK_LIMIT_EXCEEDED")
                if risk > max(1, equity) and not body.risk_ack:
                    raise TradingError("RISK_ACK_REQUIRED")
        needed = required_funds(body, reserved, split) if split.opening else 0
        if needed > max(0, funds):
            raise TradingError("INSUFFICIENT_FUNDS")
        return service.queue(db, row, body, row["replay_timestamp"], needed, key, reduce_only=not split.opening)


@router.delete("/sessions/{session_id}/orders/{order_id}", status_code=204)
@limiter.limit("30/minute")
def cancel(request: Request, user_id: SignedInUser, session_id: UUID, order_id: UUID) -> None:
    with connect() as db:
        set_account_scope(db, user_id)
        scoped_session(db, user_id, session_id, lock=True)
        result = db.execute("""
            UPDATE public.replay_orders SET status='cancelled',reason='USER_CANCELLED',reserved_paise=0
            WHERE replay_session_id=%s AND user_id=%s AND id=%s AND status='pending' RETURNING id
        """, (session_id, user_id, order_id)).fetchone()
        if result is None:
            raise TradingError("ORDER_NOT_PENDING", 404)
