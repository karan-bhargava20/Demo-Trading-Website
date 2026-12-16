"""Realized results and a weekly review of the user's journal tags."""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from app.accounts import connect, set_account_scope
from app.authentication import SignedInUser
from app.market_feeds import FeedUnavailable
from app.markets import IST
from app.pricing import CoalescingCache
from app.support import limiter
from app.trading_rules import rounded_paise

router = APIRouter(prefix="/api")


@dataclass(frozen=True)
class Outcome:
    closed_at: datetime
    realized_paise: int
    tags: tuple[str, ...] | None
    risk_overridden: bool = False


class Analytics(BaseModel):
    outcomes: int
    wins: int
    losses: int
    net_paise: int
    win_rate_pct: float | None
    average_win_paise: int | None
    average_loss_paise: int | None
    expectancy_paise: int | None
    max_drawdown_paise: int
    current_rule_streak: int
    longest_rule_streak: int
    weekly_mistakes: dict[str, int]


def summarize(outcomes: list[Outcome], now: datetime) -> Analytics:
    week_start = now.astimezone(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    week_start -= timedelta(days=week_start.weekday())
    tags: Counter[str] = Counter()
    total = peak = drawdown = current = longest = 0
    wins: list[int] = []
    losses: list[int] = []
    for result in outcomes:
        amount = result.realized_paise
        total += amount
        peak = max(peak, total)
        drawdown = max(drawdown, peak - total)
        if amount > 0:
            wins.append(amount)
        elif amount < 0:
            losses.append(-amount)
        if result.tags is not None:
            current = 0 if result.tags or result.risk_overridden else current + 1
            longest = max(longest, current)
            if week_start <= result.closed_at <= now:
                tags.update(result.tags)
    count = len(outcomes)
    return Analytics(outcomes=count, wins=len(wins), losses=len(losses), net_paise=total,
                     win_rate_pct=round(100 * len(wins) / count, 2) if count else None,
                     average_win_paise=rounded_paise(Decimal(sum(wins)) / len(wins)) if wins else None,
                     average_loss_paise=rounded_paise(Decimal(sum(losses)) / len(losses)) if losses else None,
                     expectancy_paise=rounded_paise(Decimal(total) / count) if count else None,
                     max_drawdown_paise=drawdown, current_rule_streak=current, longest_rule_streak=longest,
                     weekly_mistakes=dict(sorted(tags.items(), key=lambda pair: (-pair[1], pair[0]))))


def read_results(user_id: UUID, include_replay: bool) -> Analytics:
    with connect() as db:
        set_account_scope(db, user_id)
        rows = db.execute("""
            SELECT id,closed_at,realized_paise,tags,risk_overridden FROM public.live_learning_results WHERE user_id=%(user)s
            UNION ALL
            SELECT id,filled_at,realized_paise,NULL,false FROM public.replay_fills
            WHERE %(replay)s AND user_id=%(user)s AND realized_paise IS NOT NULL
            ORDER BY closed_at,id
        """, {"user": user_id, "replay": include_replay}).fetchall()
    return summarize([Outcome(row["closed_at"], row["realized_paise"],
                              tuple(row["tags"]) if row["tags"] is not None else None,
                              row["risk_overridden"]) for row in rows], datetime.now(IST))


cache: CoalescingCache[tuple[UUID, bool], Analytics] = CoalescingCache()


@router.get("/analytics")
@limiter.limit("20/minute")
async def analytics(request: Request, user_id: SignedInUser, include_replay: bool = False) -> Analytics:
    async def load() -> Analytics:
        return await run_in_threadpool(read_results, user_id, include_replay)

    try:
        return await cache.get((user_id, include_replay), 20, load)
    except FeedUnavailable as exc:
        raise HTTPException(503, "ANALYTICS_BUSY") from exc


class LearningEvent(BaseModel):
    model_config = ConfigDict(extra="forbid")
    feature: Literal["journal", "analytics", "replay", "advanced_chart", "weekly_review"]


@router.post("/usage/learning", status_code=204)
@limiter.limit("30/minute")
def track_learning(request: Request, user_id: SignedInUser, body: LearningEvent) -> None:
    with connect() as db:
        set_account_scope(db, user_id)
        db.execute("INSERT INTO public.usage_events (user_id,feature_key,event) VALUES (%s,%s,'opened')",
                   (user_id, body.feature))
