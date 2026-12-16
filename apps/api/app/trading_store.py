"""Scoped persistence for live orders, positions and their cash ledger."""

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, time
from decimal import Decimal
from typing import Any
from uuid import UUID

from psycopg import Connection
from psycopg.rows import DictRow
from psycopg.types.json import Jsonb

from app.markets import IST
from app.pricing import Quote
from app.trading_rules import (
    Cost,
    ExecutionMarket,
    OrderInput,
    TradingError,
    leverage,
    paise,
    rounded_paise,
)

Db = Connection[DictRow]


def request_hash(order: OrderInput, replaces: UUID | None) -> str:
    body = order.model_dump(mode="json")
    for field in ("quantity", "limit_price", "trigger_price", "stop_loss", "take_profit"):
        value = getattr(order, field)
        if value is not None:
            body[field] = format(value.normalize(), "f")
    return hashlib.sha256(json.dumps([body, str(replaces)], sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class AccountFunds:
    wallet: UUID
    cash: int
    margin: int
    reserved: int

    @property
    def available(self) -> int:
        return self.cash - self.margin - self.reserved


def locked_wallet(db: Db, user: UUID) -> DictRow:
    row = db.execute(
        "SELECT * FROM public.wallets WHERE user_id=%s AND status='active' FOR UPDATE", (user,),
    ).fetchone()
    if row is None:
        raise TradingError("WALLET_UNAVAILABLE", 409)
    return row


def funds(db: Db, wallet: DictRow, exclude: UUID | None = None) -> AccountFunds:
    wallet_id = wallet["id"]
    row = db.execute("""
        SELECT (SELECT coalesce(sum(margin_paise),0) FROM public.positions WHERE wallet_id=%s) AS margin,
               (SELECT coalesce(sum(reserved_paise),0) FROM public.orders
                WHERE wallet_id=%s AND status='pending' AND id IS DISTINCT FROM %s) AS reserved
        """, (wallet_id, wallet_id, exclude)).fetchone()
    assert row is not None
    return AccountFunds(wallet_id, wallet["cash_paise"], int(row["margin"]), int(row["reserved"]))


def position(db: Db, wallet: UUID, order: OrderInput) -> DictRow | None:
    return db.execute("""
        SELECT * FROM public.positions WHERE wallet_id=%s AND symbol=%s AND product=%s
        """, (wallet, order.symbol, order.product)).fetchone()


def proportional(value: int, part: Decimal, total: Decimal) -> int:
    return rounded_paise(Decimal(value) * part / total) if total else 0


@dataclass(frozen=True)
class Allocation:
    old_qty: Decimal
    new_qty: Decimal
    closing: Decimal
    opening: Decimal
    released_margin: int
    new_margin: int
    released_cost: int
    released_fees: int
    exit_fees: int
    new_fees: int
    gross: int
    price_effect: int
    fx_effect: int


def allocate(order: OrderInput, current: DictRow | None, fill: Cost, market: ExecutionMarket) -> Allocation:
    old: Decimal = current["quantity"] if current else Decimal(0)
    delta = order.quantity if order.side == "buy" else -order.quantity
    closing = min(abs(old), order.quantity) if old * delta < 0 else Decimal(0)
    opening = order.quantity - closing
    cash_product = order.product in {"delivery", "crypto"}
    exit_fees = proportional(fill.total_fees, closing, order.quantity)
    closed_value = proportional(fill.turnover, closing, order.quantity)
    blocked = (paise(market.inr(fill.price, opening) / leverage(order.product)) if not cash_product else 0)
    release = basis = entry_fees = gross = price_effect = fx_effect = 0
    if closing and current is not None:
        release = proportional(current["margin_paise"], closing, abs(old))
        basis = proportional(current["cost_paise"], closing, abs(old))
        entry_fees = proportional(current["entry_fees_paise"], closing, abs(old))
        sign = 1 if old > 0 else -1
        if market.fx_rate is None:
            gross = price_effect = paise((fill.price - current["average_price"]) * closing * sign
                                         / market.item.quote_per_units)
        else:
            gross = closed_value - basis
            entry_native = current["average_price"] * closing
            effective_entry_fx = Decimal(basis) / (100 * entry_native)
            price_effect = paise((fill.price - current["average_price"]) * closing * effective_entry_fx)
            fx_effect = gross - price_effect
    return Allocation(old, old + delta, closing, opening, release, blocked, basis, entry_fees,
                      exit_fees, fill.total_fees - exit_fees, gross, price_effect, fx_effect)


def required_funds(order: OrderInput, fill: Cost, split: Allocation) -> int:
    if order.product in {"delivery", "crypto"}:
        return fill.turnover + fill.total_fees if order.side == "buy" else max(0, fill.total_fees - fill.turnover)
    return max(0, split.new_margin + fill.total_fees + max(0, -split.gross) - split.released_margin)


def cash_delta(order: OrderInput, fill: Cost, split: Allocation) -> int:
    if order.product in {"delivery", "crypto"}:
        return (fill.turnover if order.side == "sell" else -fill.turnover) - fill.total_fees
    return split.gross - fill.total_fees


def notify(db: Db, user: UUID, event: str, **data: object) -> None:
    db.execute("INSERT INTO public.notifications (user_id,type,payload) VALUES (%s,%s,%s)",
               (user, event, Jsonb(data)))


def usage(db: Db, user: UUID, event: str, order_id: UUID) -> None:
    db.execute("INSERT INTO public.usage_events (user_id,feature_key,event,meta) VALUES (%s,'orders',%s,%s)",
               (user, event, Jsonb({"order_id": str(order_id)})))


def record_tick(db: Db, symbol: str, key: str, quote: Quote) -> int:
    db.execute("""
        INSERT INTO public.tick_sequences (symbol,tick_key,observed_at,source,bid,ask,last)
        VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
        """, (symbol, key, quote.ts, quote.source, quote.bid, quote.ask, quote.last))
    row = db.execute("SELECT id FROM public.tick_sequences WHERE symbol=%s AND tick_key=%s", (symbol, key)).fetchone()
    assert row is not None
    return int(row["id"])


def account_mark(db: Db, balance: AccountFunds, markets: dict[str, ExecutionMarket]) -> tuple[int, list[DictRow]]:
    rows = db.execute("SELECT * FROM public.positions WHERE wallet_id=%s", (balance.wallet,)).fetchall()
    equity = balance.cash
    for row in rows:
        market = markets.get(row["symbol"])
        qty = row["quantity"]
        entry = row["average_price"]
        if row["product"] in {"delivery", "crypto"}:
            marked = paise(market.inr(market.quote.last, qty)) if market else row["cost_paise"]
            pnl = marked - row["cost_paise"]
            equity += marked
        else:
            pnl = paise((market.quote.last - entry) * qty / market.item.quote_per_units) if market else 0
            equity += pnl
        row.update(unrealized_paise=pnl, mark_price=(market.quote.last if market else None))
    return equity, rows


def carried_positions(db: Db, user: UUID, wallet: UUID, at: datetime) -> list[DictRow]:
    start = datetime.combine(at.astimezone(IST).date(), time(0), IST)
    return db.execute("""
        SELECT o.symbol,o.product,sum(CASE WHEN o.body->>'side'='buy' THEN f.quantity ELSE -f.quantity END) AS quantity
          FROM public.fills f JOIN public.orders o ON f.order_id=o.id AND f.user_id=o.user_id
         WHERE o.user_id=%s AND o.wallet_id=%s AND f.filled_at < %s
         GROUP BY o.symbol,o.product
        HAVING sum(CASE WHEN o.body->>'side'='buy' THEN f.quantity ELSE -f.quantity END) <> 0
        """, (user, wallet, start)).fetchall()


def day_equity(db: Db, user: UUID, wallet: UUID, at: datetime, opening_marks: dict[str, Decimal]) -> int | None:
    positions = carried_positions(db, user, wallet, at)
    if any(row["symbol"] not in opening_marks or row["product"] in {"intraday", "forex"} for row in positions):
        # An overnight margin position needs recovery before a new margin position may open.
        return None
    start = datetime.combine(at.astimezone(IST).date(), time(0), IST)
    result = db.execute("""
        SELECT coalesce(sum(delta_paise),0) AS cash FROM public.ledger
        WHERE wallet_id=%s AND (ts < %s OR ref_type='initial_credit')
        """, (wallet, start)).fetchone()
    assert result is not None
    return int(result["cash"]) + sum(paise(opening_marks[row["symbol"]] * row["quantity"]) for row in positions)


def apply_position(db: Db, user: UUID, wallet: UUID, order: OrderInput, fill: Cost, split: Allocation,
                   current: DictRow | None, when: datetime, source: str) -> tuple[UUID | None, UUID | None]:
    trade_id = current["trade_id"] if current else None
    exit_trade_id = trade_id if split.closing else None
    if current and split.closing:
        ending = split.closing == abs(split.old_qty)
        db.execute("""
            UPDATE public.trades SET realized_paise=realized_paise+%s,
                price_effect_paise=price_effect_paise+%s, fx_effect_paise=fx_effect_paise+%s,
                exit_fees_paise=exit_fees_paise+%s,
                average_exit=(coalesce(average_exit,0)*closed_quantity + %s*%s)/(closed_quantity+%s),
                closed_quantity=closed_quantity+%s,
                closed_at=%s, exit_reason=%s WHERE id=%s AND user_id=%s
            """, (split.gross - split.released_fees - split.exit_fees, split.price_effect, split.fx_effect,
                  split.exit_fees, fill.price, split.closing, split.closing, split.closing, when if ending else None,
                  source if ending else None, trade_id, user))
    if split.new_qty == 0:
        db.execute("DELETE FROM public.positions WHERE wallet_id=%s AND symbol=%s AND product=%s AND user_id=%s",
                   (wallet, order.symbol, order.product, user))
        return None, exit_trade_id
    surviving = abs(split.old_qty) - split.closing
    average = fill.price
    if surviving and current:
        average = (current["average_price"] * surviving + fill.price * split.opening) / abs(split.new_qty)
        if split.opening:
            db.execute("""
                UPDATE public.trades SET average_entry=(average_entry*opened_quantity + %s*%s)/(opened_quantity+%s),
                    opened_quantity=opened_quantity+%s,entry_fees_paise=entry_fees_paise+%s
                WHERE id=%s AND user_id=%s
                """, (fill.price, split.opening, split.opening, split.opening, split.new_fees, trade_id, user))
    else:
        row = db.execute("""
            INSERT INTO public.trades (user_id,wallet_id,symbol,product,side,opened_at,opened_quantity,average_entry,entry_fees_paise)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id
            """, (user, wallet, order.symbol, order.product, order.side, when,
                  split.opening, fill.price, split.new_fees)).fetchone()
        assert row is not None
        trade_id = row["id"]
    def carry(column: str) -> int:
        return int(current[column]) if current else 0

    basis = carry("cost_paise") - split.released_cost + proportional(fill.turnover, split.opening, order.quantity)
    db.execute("""
        INSERT INTO public.positions (user_id,wallet_id,symbol,product,quantity,average_price,trade_id,
                                      margin_paise,cost_paise,entry_fees_paise)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT (wallet_id,symbol,product) DO UPDATE SET quantity=excluded.quantity,
            average_price=excluded.average_price, trade_id=excluded.trade_id, margin_paise=excluded.margin_paise,
            cost_paise=excluded.cost_paise, entry_fees_paise=excluded.entry_fees_paise
        """, (user, wallet, order.symbol, order.product, split.new_qty, average, trade_id,
              carry("margin_paise") - split.released_margin + split.new_margin,
              basis, carry("entry_fees_paise") - split.released_fees + split.new_fees))
    return trade_id if split.opening else None, exit_trade_id


def response(row: DictRow, fill: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"id": str(row["id"]), "symbol": row["symbol"], "product": row["product"], "status": row["status"],
            "reason": row.get("reason"), "order": row["body"], "reserved_paise": row["reserved_paise"],
            "created_at": row["created_at"].isoformat(), "expires_at": row["expires_at"].isoformat(),
            "source": row["source"], "fill": fill}
