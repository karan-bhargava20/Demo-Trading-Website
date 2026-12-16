"""Live-order transactions shared by the authenticated API and offline watcher."""

from datetime import UTC, datetime, time, timedelta
from decimal import ROUND_FLOOR, Decimal
from typing import Any
from uuid import UUID, uuid4

from psycopg.rows import DictRow
from psycopg.types.json import Jsonb

from app.accounts import DISCLAIMER_VERSION, connect, set_account_scope
from app.agent_store import proposal
from app.markets import IST, instruments
from app.pricing import Quote
from app.trading_rules import (
    Cost,
    ExecutionMarket,
    OrderInput,
    TradingError,
    cost,
    paise,
    reserve_cost,
    rules,
    validate_prices,
)
from app.trading_store import (
    Db,
    account_mark,
    allocate,
    apply_position,
    carried_positions,
    cash_delta,
    day_equity,
    funds,
    locked_wallet,
    notify,
    position,
    record_tick,
    request_hash,
    required_funds,
    response,
    usage,
)


def deadline(order: OrderInput, at: datetime) -> datetime:
    validity = order.validity or ("GTC" if order.product == "crypto" else "DAY")
    if validity == "GTC":
        if order.product not in {"crypto", "delivery"}:
            raise TradingError("PRODUCT_NOT_ALLOWED")
        return at + timedelta(days=rules()["gtc_max_days"])
    local = at.astimezone(IST)
    close = {"forex": time(17), "crypto": time(0)}.get(order.product, time(15, 30))
    return datetime.combine(local.date() + timedelta(days=order.product == "crypto"), close, IST)


def find_order(db: Db, user: UUID, order_id: UUID) -> DictRow:
    row = db.execute("SELECT * FROM public.orders WHERE user_id=%s AND id=%s", (user, order_id)).fetchone()
    if row is None:
        raise TradingError("ORDER_NOT_FOUND", 404)
    return row


def check_mutable(row: DictRow) -> None:
    if row["status"] == "filled":
        raise TradingError("ORDER_ALREADY_FILLED", 409)
    if row["status"] != "pending":
        raise TradingError("ORDER_NOT_PENDING", 409)


def trading_profile(db: Db, user: UUID) -> DictRow:
    profile = db.execute("""
        SELECT p.ui_mode,p.is_minor,p.onboarding_step,p.disclaimer_version
        FROM public.profiles p JOIN public.users u ON u.id=p.user_id
        WHERE p.user_id=%s AND u.deleted_at IS NULL
        """, (user,)).fetchone()
    if profile is None or profile["onboarding_step"] != 4 or profile["disclaimer_version"] != DISCLAIMER_VERSION:
        raise TradingError("ONBOARDING_REQUIRED", 403)
    return profile


def check_mode(db: Db, user: UUID, order: OrderInput, market: ExecutionMarket) -> None:
    profile = trading_profile(db, user)
    allowed = {"equity": {"delivery", "intraday"}, "etf": {"delivery", "intraday"},
               "forex": {"forex"}, "crypto": {"crypto"}}
    if order.product not in allowed.get(market.item.asset, set()):
        raise TradingError("PRODUCT_NOT_ALLOWED")
    if profile["is_minor"] and (order.product != "delivery" or market.item.asset not in {"equity", "etf"}):
        raise TradingError("MINOR_RESTRICTED", 403)
    if profile["ui_mode"] != "advanced" and order.product in {"intraday", "forex"}:
        raise TradingError("MODE_RESTRICTED")


def close_order(db: Db, user: UUID, order_id: UUID, status: str, reason: str | None = None) -> DictRow:
    row = db.execute("""
        UPDATE public.orders SET status=%s,reason=%s,reserved_paise=0,updated_at=now()
         WHERE id=%s AND user_id=%s RETURNING *
        """, (status, reason, order_id, user)).fetchone()
    assert row is not None
    return row


class TradingService:
    def existing(self, user: UUID, key: str, order: OrderInput, replaces: UUID | None) -> dict[str, Any] | None:
        with connect() as db:
            set_account_scope(db, user)
            return self._existing(db, user, key, request_hash(order, replaces))

    @staticmethod
    def _existing(db: Db, user: UUID, key: str, body_hash: str) -> dict[str, Any] | None:
        row = db.execute("SELECT idem_body_hash,submit_result FROM public.orders WHERE user_id=%s AND idem_key=%s",
                         (user, key)).fetchone()
        if row is None:
            return None
        if row["idem_body_hash"] != body_hash:
            raise TradingError("IDEMPOTENCY_MISMATCH", 409)
        result: dict[str, Any] = row["submit_result"]
        return result

    def submit(self, user: UUID, order: OrderInput, key: str, market: ExecutionMarket,
               replaces: UUID | None = None, *, preview: bool = False,
               marks: dict[str, ExecutionMarket] | None = None,
               opening_marks: dict[str, Decimal] | None = None, size_by_risk: bool = False,
               proposal_token_hash: str | None = None) -> dict[str, Any]:
        digest = request_hash(order, replaces)
        with connect() as db:
            set_account_scope(db, user)
            proposal_id = None
            if proposal_token_hash is not None:
                proposal_id, proposed_order = proposal(db, user, proposal_token_hash, lock=True)
                if order.model_copy(update={"risk_ack": False, "no_stop_ack": False}) != proposed_order:
                    raise TradingError("PROPOSAL_UNAVAILABLE", 404)
            wallet = locked_wallet(db, user)
            if not preview and (existing := self._existing(db, user, key, digest)) is not None:
                return existing
            check_mode(db, user, order, market)
            if size_by_risk:
                order = order.model_copy(update={"quantity": market.step})
            validate_prices(order, market, check_minimum=not size_by_risk)
            now = datetime.now(UTC)
            expires = deadline(order, now)
            original = find_order(db, user, replaces) if replaces else None
            if original:
                check_mutable(original)
                if original["oco_group"] and (original["symbol"] != order.symbol or original["product"] != order.product
                                              or original["body"]["side"] != order.side or order.type == "market"
                                              or order.stop_loss is not None):
                    raise TradingError("INVALID_TRIGGER")
            balance = funds(db, wallet, replaces)
            current = position(db, balance.wallet, order)
            equity, positions = account_mark(db, balance, {**(marks or {}), order.symbol: market})
            sized_quantity = None
            if size_by_risk:
                sized_quantity = self._size(order, market, equity, balance.available, current)
                if sized_quantity is None:
                    raise TradingError("RISK_SIZE_UNAVAILABLE")
                order = order.model_copy(update={"quantity": Decimal(sized_quantity)})
            reserve = reserve_cost(order, market)
            split = allocate(order, current, reserve, market)
            if order.type == "tp" and current and order.limit_price is not None and not (
                order.limit_price > current["average_price"] if order.side == "sell"
                else order.limit_price < current["average_price"]
            ):
                raise TradingError("INVALID_TRIGGER")
            self._check_trade(db, user, order, split.opening, split.new_qty, wallet["id"], now, replaces)
            if original and original["reduce_only"] and split.opening:
                raise TradingError("SHORT_NOT_ALLOWED")
            reserved = required_funds(order, reserve, split)
            if reserved > max(0, balance.available):
                raise TradingError("INSUFFICIENT_FUNDS", shortfall_paise=reserved - balance.available)
            if split.opening and order.product in {"intraday", "forex"}:
                baseline = day_equity(db, user, wallet["id"], now, opening_marks or {})
                if baseline is None or any(row["mark_price"] is None for row in positions):
                    raise TradingError("PRICE_UNAVAILABLE", 503)
                if (baseline - equity) * 100 >= max(1, baseline) * rules()["risk"]["daily_loss_lock_pct"]:
                    raise TradingError("DAILY_LOSS_LOCK")
            risk = self._risk(order, market, equity, split.opening)
            if preview:
                fx_warning = market.fx_at is not None and (
                    now - market.fx_at > timedelta(minutes=rules()["fx"]["warn_age_minutes"]))
                return {"price": str(reserve.price), "turnover_paise": reserve.turnover,
                        "fees": [line.model_dump() for line in reserve.fees], "reserved_paise": reserved,
                        "equity_paise": equity, "available_paise": balance.available,
                        "risk_pct": str(risk) if risk is not None else None, "requires_stop_ack": (
                            split.opening > 0 and order.stop_loss is None),
                        "suggested_quantity": sized_quantity or (
                            self._size(order, market, equity, balance.available, current) if risk else None),
                        "risk_entry_price": str(order.limit_price or order.trigger_price or market.quote.last),
                        "concentration_warning": bool(split.opening and reserve.turnover * 100 >
                                                      equity * rules()["risk"]["concentration_warn_pct"]),
                        "quote_per_units": market.item.quote_per_units, "fx_rate": str(market.fx_rate) if market.fx_rate else None,
                        "fx_at": market.fx_at.isoformat() if fx_warning and market.fx_at else None,
                        "spread_bps": str(reserve.spread_bps), "slippage_bps": str(reserve.slippage_bps)}
            if split.opening:
                if risk is not None and risk > rules()["risk"]["risk_hard_cap_pct"]:
                    raise TradingError("RISK_LIMIT_EXCEEDED", risk_pct=str(risk))
                if risk is None and not order.no_stop_ack:
                    raise TradingError("NO_STOP_ACK_REQUIRED")
                if risk is not None and risk > rules()["risk"]["risk_per_trade_pct"] and not order.risk_ack:
                    raise TradingError("RISK_ACK_REQUIRED", risk_pct=str(risk))
            if original:
                close_order(db, user, original["id"], "cancelled", "REPLACED")
                usage(db, user, "order_cancelled", original["id"])
            row = self._insert(db, user, wallet["id"], order, now, expires, reserved, original, key, digest,
                               close_only=split.opening == 0, source="ai" if proposal_id else "manual",
                               proposal_id=proposal_id)
            usage(db, user, "order_placed", row["id"])
            if split.opening and (risk is None or risk > rules()["risk"]["risk_per_trade_pct"]):
                db.execute("INSERT INTO public.risk_acks (order_id,user_id,risk_pct,equity_paise,kind) VALUES (%s,%s,%s,%s,%s)",
                           (row["id"], user, risk, equity, "no_stop" if risk is None else "over_1pct"))
            match = live_match(order, market, False)
            result = response(row)
            if match is not None:
                result = self.fill(db, user, wallet, row, market, match, f"submit:{row['id']}", False, False)
            db.execute("UPDATE public.orders SET submit_result=%s WHERE id=%s AND user_id=%s",
                       (Jsonb(result), row["id"], user))
            if proposal_id is not None:
                updated = db.execute("""
                    UPDATE public.order_proposals SET status='confirmed',order_id=%s,confirmed_at=clock_timestamp()
                    WHERE user_id=%s AND id=%s AND expires_at>clock_timestamp()
                    """, (row["id"], user, proposal_id))
                if not updated.rowcount:
                    raise TradingError("PROPOSAL_UNAVAILABLE", 404)
            return result

    @staticmethod
    def _risk(order: OrderInput, market: ExecutionMarket, equity: int, opening: Decimal) -> Decimal | None:
        if order.stop_loss is None or not opening:
            return None
        entry = order.limit_price or order.trigger_price or market.quote.last
        distance = abs(entry - order.stop_loss)
        risk = Decimal(paise(market.inr(distance, order.quantity))) * 100 / max(1, equity)
        return risk

    @staticmethod
    def _size(order: OrderInput, market: ExecutionMarket, equity: int, available: int,
              current: DictRow | None) -> str | None:
        if order.stop_loss is None:
            return None
        entry = order.limit_price or order.trigger_price or market.quote.last
        per_step = market.inr(abs(entry - order.stop_loss), market.step) * 100
        if per_step <= 0 or equity <= 0:
            return None
        risk_budget = Decimal(equity) * rules()["risk"]["risk_per_trade_pct"] / 100
        low = 0
        high = min(10 ** 18, int((risk_budget / per_step).to_integral_value(rounding=ROUND_FLOOR)))
        if order.side == "sell" and order.product in {"delivery", "crypto"}:
            high = min(high, int(current["quantity"] // market.step) if current else 0)
        while low < high:
            mid = (low + high + 1) // 2
            sized = order.model_copy(update={"quantity": market.step * mid})
            reserve = reserve_cost(sized, market)
            split = allocate(sized, current, reserve, market)
            if required_funds(sized, reserve, split) <= max(0, available):
                low = mid
            else:
                high = mid - 1
        quantity = market.step * low
        return format(quantity, "f") if quantity and quantity * entry >= market.min_notional else None

    @staticmethod
    def _check_trade(db: Db, user: UUID, order: OrderInput, opening: Decimal, new_qty: Decimal,
                     wallet: UUID, now: datetime, replaces: UUID | None) -> None:
        if new_qty < 0 and order.product in {"delivery", "crypto"}:
            raise TradingError("SHORT_NOT_ALLOWED")
        if order.type == "tp" and opening:
            raise TradingError("INVALID_TRIGGER")
        limits = rules()["limits"]
        since = datetime.combine(now.astimezone(IST).date(), time(0), IST)
        counts = db.execute("""
            SELECT count(*) FILTER (WHERE status='pending' AND id IS DISTINCT FROM %s) AS pending,
                   count(*) FILTER (WHERE created_at >= %s AND source='manual') AS daily,
                   (SELECT count(*) FROM public.positions WHERE wallet_id=%s) AS positions
             FROM public.orders WHERE user_id=%s AND (status='pending' OR created_at >= %s)
            """, (replaces, since, wallet, user, since)).fetchone()
        assert counts is not None
        if counts["daily"] >= limits["max_orders_per_day"] or (
            order.type != "market" and counts["pending"] >= limits["max_pending_orders"]
        ) or (opening == abs(new_qty) and opening > 0 and new_qty == (
            order.quantity if order.side == "buy" else -order.quantity
        ) and counts["positions"] >= limits["max_open_positions"]):
            raise TradingError("LIMIT_EXCEEDED")
        if order.take_profit is not None and counts["pending"] + 2 > limits["max_pending_orders"]:
            raise TradingError("LIMIT_EXCEEDED")

    @staticmethod
    def _insert(db: Db, user: UUID, wallet: UUID, order: OrderInput, now: datetime, expires: datetime,
                reserved: int, original: DictRow | None, key: str | None = None, digest: str | None = None,
                *, source: str = "manual", parent: UUID | None = None, oco: UUID | None = None,
                close_only: bool = False, proposal_id: UUID | None = None) -> DictRow:
        body = order.model_dump(mode="json")
        body["quantity"] = format(order.quantity, "f")
        row = db.execute("""
            INSERT INTO public.orders (user_id,wallet_id,symbol,product,body,source,idem_key,idem_body_hash,
                parent_id,oco_group,reduce_only,reserved_paise,created_at,expires_at,proposal_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING *
            """, (user, wallet, order.symbol, order.product, Jsonb(body), source, key, digest,
                  original["parent_id"] if original else parent, original["oco_group"] if original else oco,
                  bool(oco or close_only or (original and original["reduce_only"]) or order.type == "tp"),
                  reserved, now, expires, proposal_id)).fetchone()
        assert row is not None
        return row

    def fill(self, db: Db, user: UUID, wallet: DictRow, row: DictRow, market: ExecutionMarket, match: Cost,
             tick_key: str, catch_up: bool, offline: bool, *, booked_at: datetime | None = None) -> dict[str, Any]:
        if row["status"] != "pending":
            return response(row)
        order = OrderInput.model_validate(row["body"])
        current = position(db, wallet["id"], order)
        split = allocate(order, current, match, market)
        balance = funds(db, wallet, row["id"])
        forced = row["source"] in {"square_off", "stop_out", "reset", "account_delete"}
        budget = (rules()["pricing"]["crypto_quote_max_age_ms"] if market.quote.source == "binance"
                  else rules()["pricing"]["equity_cache_refresh_seconds"] * 1000)
        if not catch_up and not forced and not 0 <= (
            datetime.now(UTC) - market.quote.ts
        ).total_seconds() * 1000 <= budget:
            raise TradingError("PRICE_UNAVAILABLE", 503)
        if split.opening and current is None:
            count = db.execute("SELECT count(*) AS positions FROM public.positions WHERE wallet_id=%s AND user_id=%s",
                               (wallet["id"], user)).fetchone()
            if count and count["positions"] >= rules()["limits"]["max_open_positions"]:
                cancelled = close_order(db, user, row["id"], "cancelled", "LIMIT_EXCEEDED")
                notify(db, user, "order_cancelled", order_id=str(row["id"]), reason="LIMIT_EXCEEDED")
                usage(db, user, "order_cancelled", row["id"])
                return response(cancelled)
        allowance = balance.available
        closing_only = not split.opening
        if closing_only and order.product in {"intraday", "forex"}:
            # A risk-reducing exit remains available when cash has been depleted by losses.
            allowance = max(allowance, required_funds(order, match, split))
        if (row["reduce_only"] and split.opening) or (
            order.product in {"delivery", "crypto"} and split.new_qty < 0
        ) or (not forced and required_funds(order, match, split) > max(0, allowance)):
            cancelled = close_order(db, user, row["id"], "cancelled_insufficient_funds", "INSUFFICIENT_FUNDS")
            notify(db, user, "order_cancelled", order_id=str(row["id"]), reason="INSUFFICIENT_FUNDS")
            usage(db, user, "order_cancelled", row["id"])
            return response(cancelled)
        at = booked_at or market.quote.ts
        tick = record_tick(db, order.symbol, tick_key, market.quote)
        entry_trade, exit_trade = apply_position(db, user, wallet["id"], order, match, split, current, at, row["source"])
        breakdown = {"fees": [fee.model_dump() for fee in match.fees], "reference_price": str(match.reference),
                     "spread_bps": str(match.spread_bps),
                     "slippage_bps": str(match.slippage_bps),
                     "fx_at": market.fx_at.isoformat() if market.fx_at else None,
                     "price_effect_paise": split.price_effect, "fx_effect_paise": split.fx_effect}
        filled = db.execute("""
            INSERT INTO public.fills (user_id,order_id,tick_seq,quantity,price,turnover_paise,fees_paise,
                quote_json,breakdown,fx_rate,fx_markup_bps,catch_up,filled_at,entry_trade_id,exit_trade_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id
            """, (user, row["id"], tick, order.quantity, match.price, match.turnover, match.total_fees,
                  Jsonb(market.quote.model_dump(mode="json")), Jsonb(breakdown), market.fx_rate,
                  rules()["fx"]["markup_bps"] if market.fx_rate is not None else None, catch_up, at,
                  entry_trade, exit_trade)).fetchone()
        assert filled is not None
        change = cash_delta(order, match, split)
        after = max(0, balance.cash + change)
        db.execute("UPDATE public.wallets SET cash_paise=%s WHERE id=%s AND user_id=%s", (after, wallet["id"], user))
        if after != balance.cash:
            db.execute("""
                INSERT INTO public.ledger (wallet_id,ref_type,ref_id,delta_paise,balance_after,ts)
                VALUES (%s,'fill',%s,%s,%s,%s)
                """, (wallet["id"], filled["id"], after - balance.cash, after, at))
        if balance.cash + change < 0:
            notify(db, user, "WIPEOUT", wallet_id=str(wallet["id"]))
        if forced and row["source"] not in {"reset", "account_delete"}:
            notify(db, user, "AUTO_CLOSED", order_id=str(row["id"]), reason=row["source"])
        updated = close_order(db, user, row["id"], "filled")
        if row["oco_group"]:
            self._cancel_oco(db, user, row)
        if order.stop_loss and split.opening:
            self._brackets(db, user, wallet["id"], row, order, at, split.opening)
        if offline:
            notify(db, user, "order_filled_offline", order_id=str(row["id"]), symbol=order.symbol,
                   price=str(match.price), filled_at=at.isoformat(), catch_up=catch_up)
            usage(db, user, "order_filled_offline", row["id"])
        return response(updated, {"id": str(filled["id"]), "price": str(match.price), "quantity": str(order.quantity),
                                  "fees_paise": match.total_fees, "turnover_paise": match.turnover,
                                  "catch_up": catch_up, "filled_at": at.isoformat(), **breakdown})

    @staticmethod
    def _cancel_oco(db: Db, user: UUID, row: DictRow) -> None:
        records = db.execute("""
            SELECT id FROM public.orders WHERE user_id=%s AND oco_group=%s AND id<>%s AND status='pending'
            """, (user, row["oco_group"], row["id"])).fetchall()
        for sibling in records:
            close_order(db, user, sibling["id"], "cancelled", "OCO_FILLED")
            notify(db, user, "order_cancelled", order_id=str(sibling["id"]), reason="OCO_FILLED")

    def _brackets(self, db: Db, user: UUID, wallet: UUID, entry: DictRow,
                  order: OrderInput, at: datetime, qty: Decimal) -> None:
        group = uuid4()
        opposite = "sell" if order.side == "buy" else "buy"
        common = {"symbol": order.symbol, "product": order.product, "side": opposite,
                  "quantity": qty, "validity": order.validity}
        stop = OrderInput.model_validate({**common, "type": "sl_m", "trigger_price": order.stop_loss})
        self._insert(db, user, wallet, stop, at, deadline(stop, at), 0, None,
                     source="bracket", parent=entry["id"], oco=group)
        if order.take_profit:
            target = OrderInput.model_validate({**common, "type": "tp", "limit_price": order.take_profit})
            self._insert(db, user, wallet, target, at, deadline(target, at), 0, None,
                         source="bracket", parent=entry["id"], oco=group)

    def cancel(self, user: UUID, order_id: UUID) -> dict[str, Any]:
        with connect() as db:
            set_account_scope(db, user)
            locked_wallet(db, user)
            row = find_order(db, user, order_id)
            check_mutable(row)
            usage(db, user, "order_cancelled", order_id)
            return response(close_order(db, user, order_id, "cancelled"))

    def order_symbol(self, user: UUID, order_id: UUID) -> str:
        with connect() as db:
            set_account_scope(db, user)
            return str(find_order(db, user, order_id)["symbol"])

    def order(self, user: UUID, order_id: UUID) -> dict[str, Any]:
        with connect() as db:
            set_account_scope(db, user)
            row = find_order(db, user, order_id)
            filled = db.execute("""
                SELECT jsonb_build_object('price',price::text,'catch_up',catch_up,'filled_at',filled_at,
                    'fees_paise',fees_paise,'turnover_paise',turnover_paise) || breakdown AS detail
                FROM public.fills WHERE user_id=%s AND order_id=%s
                """, (user, order_id)).fetchone()
            return response(row, filled["detail"] if filled else None)

    def position_symbols(self, user: UUID) -> set[str]:
        with connect() as db:
            set_account_scope(db, user)
            rows = db.execute("""
                SELECT DISTINCT p.symbol FROM public.positions p JOIN public.wallets w ON w.id=p.wallet_id
                WHERE p.user_id=%s AND w.status='active'
                """, (user,)).fetchall()
            return {row["symbol"] for row in rows}

    def carried_symbols(self, user: UUID, at: datetime) -> set[str]:
        with connect() as db:
            set_account_scope(db, user)
            wallet = db.execute("SELECT id FROM public.wallets WHERE user_id=%s AND status='active'", (user,)).fetchone()
            if wallet is None:
                raise TradingError("WALLET_UNAVAILABLE", 409)
            return {row["symbol"] for row in carried_positions(db, user, wallet["id"], at)}

    def portfolio(self, user: UUID, markets: dict[str, ExecutionMarket], opening_marks: dict[str, Decimal]) -> dict[str, Any]:
        with connect() as db:
            set_account_scope(db, user)
            wallet = db.execute("SELECT * FROM public.wallets WHERE user_id=%s AND status='active'", (user,)).fetchone()
            if wallet is None:
                raise TradingError("WALLET_UNAVAILABLE", 409)
            balance = funds(db, wallet)
            equity, positions = account_mark(db, balance, markets)
            daily = db.execute("""
                SELECT coalesce(sum(realized_paise),0) AS realized
                FROM public.trades WHERE user_id=%s AND wallet_id=%s
                """, (user, wallet["id"])).fetchone()
            assert daily is not None
            baseline = day_equity(db, user, wallet["id"], datetime.now(UTC), opening_marks)
            marked = all(row["mark_price"] is not None for row in positions)
            return {"equity_paise": equity, "cash_paise": balance.cash, "reserved_paise": balance.reserved,
                    "available_paise": balance.available, "margin_used_paise": balance.margin,
                    "realized_paise": int(daily["realized"]),
                    "day_pnl_paise": equity - baseline if baseline is not None and marked else None,
                    "marks_complete": marked,
                    "positions": positions, "reset_presets": rules()["wallet"]["presets"]}

    def history(self, user: UUID, kind: str) -> list[dict[str, Any]]:
        with connect() as db:
            set_account_scope(db, user)
            if kind == "orders":
                rows = db.execute("""
                    SELECT o.*, CASE WHEN f.id IS NULL THEN NULL ELSE jsonb_build_object(
                        'price',f.price::text,'catch_up',f.catch_up,'filled_at',f.filled_at,
                        'fees_paise',f.fees_paise,'turnover_paise',f.turnover_paise) || f.breakdown END AS fill
                    FROM public.orders o LEFT JOIN public.fills f ON f.order_id=o.id AND f.user_id=o.user_id
                    WHERE o.user_id=%s ORDER BY o.created_at DESC,o.id LIMIT 100
                    """, (user,)).fetchall()
                return [response(row, row["fill"]) for row in rows]
            if kind == "trades":
                return db.execute("""
                    SELECT * FROM public.trades WHERE user_id=%s ORDER BY opened_at DESC,id LIMIT 100
                    """, (user,)).fetchall()
            return db.execute("""
                SELECT * FROM public.notifications WHERE user_id=%s ORDER BY created_at DESC,id LIMIT 100
                """, (user,)).fetchall()

    def mark_read(self, user: UUID, notification: UUID) -> None:
        with connect() as db:
            set_account_scope(db, user)
            updated = db.execute("UPDATE public.notifications SET read_at=now() WHERE user_id=%s AND id=%s",
                                 (user, notification))
            if not updated.rowcount:
                raise TradingError("NOTIFICATION_NOT_FOUND", 404)

    def reset(self, user: UUID, preset: int, marks: dict[str, ExecutionMarket]) -> dict[str, Any]:
        if preset not in rules()["wallet"]["presets"]:
            raise TradingError("INVALID_PRESET")
        now = datetime.now(UTC)
        with connect() as db:
            set_account_scope(db, user)
            wallet = locked_wallet(db, user)
            trading_profile(db, user)
            cooldown = timedelta(hours=rules()["wallet"]["reset_cooldown_hours"])
            if wallet["reset_at"] is not None and now < wallet["reset_at"] + cooldown:
                raise TradingError("RESET_COOLDOWN", 409, next_reset=wallet["reset_at"] + cooldown)
            positions = db.execute("SELECT * FROM public.positions WHERE wallet_id=%s AND user_id=%s",
                                   (wallet["id"], user)).fetchall()
            if any(row["symbol"] not in marks for row in positions):
                raise TradingError("PRICE_UNAVAILABLE", 503)
            db.execute("""
                UPDATE public.orders SET status='cancelled', reserved_paise=0, reason='WALLET_RESET',updated_at=now()
                WHERE user_id=%s AND wallet_id=%s AND status='pending'
                """, (user, wallet["id"]))
            for row in positions:
                self._force_exit(db, user, wallet, row, marks[row["symbol"]], now, "reset")
                wallet = locked_wallet(db, user)
            db.execute("UPDATE public.wallets SET status='archived',archived_at=%s WHERE id=%s AND user_id=%s",
                       (now, wallet["id"], user))
            amount = preset * 100
            new = db.execute("""
                INSERT INTO public.wallets (user_id,initial_paise,cash_paise,reset_at) VALUES (%s,%s,%s,%s)
                RETURNING id
                """, (user, amount, amount, now)).fetchone()
            assert new is not None
            db.execute("""
                INSERT INTO public.ledger (wallet_id,ref_type,delta_paise,balance_after)
                VALUES (%s,'initial_credit',%s,%s)
                """, (new["id"], amount, amount))
            return {"wallet_id": str(new["id"]), "cash_paise": amount}

    def _force_exit(self, db: Db, user: UUID, wallet: DictRow, position_row: DictRow,
                    market: ExecutionMarket, now: datetime, source: str) -> dict[str, Any]:
        order = OrderInput.model_validate({"symbol": position_row["symbol"], "product": position_row["product"],
                                          "side": "sell" if position_row["quantity"] > 0 else "buy",
                                          "quantity": abs(position_row["quantity"])})
        row = self._insert(db, user, wallet["id"], order, now, now, 0, None, source=source)
        last_mark = source == "account_delete"
        match = cost(order, market, base=market.quote.last, market_fill=False) if last_mark else cost(order, market)
        result = self.fill(db, user, wallet, row, market, match, f"{source}:{row['id']}",
                           False, source not in {"reset", "account_delete"}, booked_at=now if last_mark else None)
        related = db.execute("""
            SELECT id FROM public.orders WHERE user_id=%s AND wallet_id=%s AND status='pending'
            AND symbol=%s AND product=%s AND (reduce_only OR %s<>'reset')
            """, (user, wallet["id"], order.symbol, order.product, source)).fetchall()
        for item in related:
            close_order(db, user, item["id"], "cancelled", "AUTO_CLOSED")
            notify(db, user, "order_cancelled", order_id=str(item["id"]), reason="AUTO_CLOSED")
        return result

    def close_for_account_deletion(self, db: Db, user: UUID, marks: dict[str, ExecutionMarket]) -> None:
        wallet = locked_wallet(db, user)
        records = db.execute("""
            SELECT id FROM public.orders WHERE user_id=%s AND status='pending' FOR UPDATE
            """, (user,)).fetchall()
        for row in records:
            close_order(db, user, row["id"], "cancelled", "ACCOUNT_DELETION")
        positions = db.execute("""
            SELECT * FROM public.positions WHERE user_id=%s AND wallet_id=%s AND product IN ('intraday','forex')
            """, (user, wallet["id"])).fetchall()
        now = datetime.now(UTC)
        for row in positions:
            symbol = row["symbol"]
            market = marks.get(symbol)
            if market is None:
                recorded = db.execute("""
                    SELECT f.quote_json FROM public.fills f JOIN public.orders o ON o.id=f.order_id
                    WHERE o.user_id=%s AND o.wallet_id=%s AND o.symbol=%s AND o.product=%s
                    ORDER BY f.filled_at DESC LIMIT 1
                    """, (user, wallet["id"], symbol, row["product"])).fetchone()
                if recorded is None:
                    raise TradingError("PRICE_UNAVAILABLE", 503)
                item = instruments()[symbol]
                quote = Quote.model_validate(recorded["quote_json"])
                market = ExecutionMarket(item, quote, item.tick_size or Decimal(1).scaleb(int(quote.last.as_tuple().exponent)),
                                         item.lot or Decimal(1))
            self._force_exit(db, user, wallet, row, market, now, "account_delete")
            wallet = locked_wallet(db, user)

    def manage_margin(self, user: UUID, marks: dict[str, ExecutionMarket], now: datetime) -> list[dict[str, Any]]:
        local = now.astimezone(IST)
        with connect() as db:
            set_account_scope(db, user)
            wallet = locked_wallet(db, user)
            rows = db.execute("""
                SELECT p.*,t.opened_at FROM public.positions p JOIN public.trades t ON t.id=p.trade_id
                 WHERE p.user_id=%s AND p.wallet_id=%s AND p.product IN ('intraday','forex')
                """, (user, wallet["id"])).fetchall()
            blocked = sum(row["margin_paise"] for row in rows)
            pnl = sum(paise((marks[row["symbol"]].quote.last - row["average_price"]) * row["quantity"]
                            / marks[row["symbol"]].item.quote_per_units)
                      for row in rows if row["symbol"] in marks)
            complete = all(row["symbol"] in marks for row in rows)
            stop = bool(blocked and complete and -pnl * 100 >= blocked * rules()["risk"]["stop_out_pct"])
            if blocked and complete and -pnl * 100 >= blocked * rules()["risk"]["margin_warn_pct"]:
                exists = db.execute("""
                    SELECT 1 FROM public.notifications WHERE user_id=%s AND type='margin_warning'
                     AND created_at >= date_trunc('day',now() AT TIME ZONE 'Asia/Kolkata') AT TIME ZONE 'Asia/Kolkata'
                    """, (user,)).fetchone()
                if exists is None:
                    notify(db, user, "margin_warning", margin_paise=blocked, unrealized_paise=pnl)
            results = []
            for row in rows:
                market = marks.get(row["symbol"])
                closing_time = rules()["square_off_ist"]["forex" if row["product"] == "forex" else "equity_intraday"]
                overdue = local.date() > row["opened_at"].astimezone(IST).date()
                if market and (stop or overdue or local.time() >= time.fromisoformat(closing_time)):
                    results.append(self._force_exit(db, user, wallet, row, market, now,
                                                    "stop_out" if stop else "square_off"))
                    wallet = locked_wallet(db, user)
            return results

    def evaluate(self, user: UUID, order_id: UUID, at: datetime, market: ExecutionMarket | None = None,
                 match: Cost | None = None, tick_key: str = "", *, catch_up: bool = False,
                 activate: bool = False, expire: bool = False) -> dict[str, Any] | None:
        with connect() as db:
            set_account_scope(db, user)
            row = db.execute("SELECT * FROM public.orders WHERE user_id=%s AND id=%s", (user, order_id)).fetchone()
            if row is None or row["status"] != "pending":
                return None
            wallet = locked_wallet(db, user)
            row = find_order(db, user, order_id)
            if row["status"] != "pending" or wallet["id"] != row["wallet_id"]:
                return None
            if expire or at >= row["expires_at"]:
                validity = row["body"]["validity"] or ("GTC" if row["product"] == "crypto" else "DAY")
                updated = (close_order(db, user, order_id, "cancelled", "GTC_EXPIRED") if validity == "GTC"
                           else close_order(db, user, order_id, "expired"))
                notify(db, user, "order_expired", order_id=str(order_id), symbol=row["symbol"], validity=validity)
                usage(db, user, "order_cancelled", order_id)
                return response(updated)
            if market is not None and match is not None:
                return self.fill(db, user, wallet, row, market, match, tick_key, catch_up, True)
            if activate:
                if market is not None:
                    record_tick(db, row["symbol"], tick_key, market.quote)
                db.execute("UPDATE public.orders SET triggered=true,evaluated_at=%s WHERE id=%s AND user_id=%s",
                           (at, order_id, user))
            return None


def live_match(order: OrderInput, market: ExecutionMarket, triggered: bool, *, watcher: bool = False) -> Cost | None:
    if order.type == "market":
        return cost(order, market)
    book = market.quote.ask if order.side == "buy" else market.quote.bid
    stop = order.trigger_price is not None and (book >= order.trigger_price if order.side == "buy"
                                                else book <= order.trigger_price)
    if order.type == "sl_m":
        return cost(order, market) if stop else None
    if order.type == "sl" and not (triggered or stop):
        return None
    limit = order.limit_price
    if limit is not None and (book <= limit if order.side == "buy" else book >= limit):
        return cost(order, market, base=book, market_fill=watcher, spread=False, limit=limit)
    return None
