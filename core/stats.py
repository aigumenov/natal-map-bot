import datetime as dt
import hashlib

from sqlalchemy import func, select

from core.db.engine import SessionFactory
from core.db.models import StatsEvent

SALT = "natal-map-bot-v1"  # любая постоянная строка; меняется = старые хэши не связываются


def daily_hash(user_id) -> str | None:
    if user_id is None:
        return None
    today = dt.date.today().isoformat()
    raw = f"{SALT}:{user_id}:{today}".encode()
    return hashlib.sha256(raw).hexdigest()[:16]


async def track(event: str, user_id=None, amount: float | None = None) -> None:
    """Вызывать ПОСЛЕ успешной отправки ответа или успешной генерации."""
    try:
        async with SessionFactory() as session:
            session.add(StatsEvent(event=event,
                                   day_hash=daily_hash(user_id),
                                   amount=amount))
            await session.commit()
    except Exception:
        import logging
        logging.getLogger("stats").exception("не удалось записать событие %s", event)


async def daily_report(day: dt.date | None = None) -> str:
    day = day or dt.date.today()
    start = dt.datetime.combine(day, dt.time.min, tzinfo=dt.timezone.utc)
    end = start + dt.timedelta(days=1)

    async with SessionFactory() as session:
        async def count(event: str) -> tuple[int, int]:
            stmt = select(func.count(StatsEvent.id),
                          func.count(func.distinct(StatsEvent.day_hash))).where(
                StatsEvent.event == event,
                StatsEvent.created_at >= start,
                StatsEvent.created_at < end)
            total, uniq = (await session.execute(stmt)).one()
            return total, uniq

        started_total, started_users = await count("bot_started")
        consent_total, consent_users = await count("consent")
        chart_total, chart_users = await count("chart_generated")

        stmt = select(func.count(StatsEvent.id), func.coalesce(func.sum(StatsEvent.amount), 0)).where(
            StatsEvent.event == "paid",
            StatsEvent.created_at >= start,
            StatsEvent.created_at < end)
        paid_cnt, paid_sum = (await session.execute(stmt)).one()

    return (f"Статистика за {day.isoformat()} (UTC):\n"
            f"• начали общение: {started_users} польз. ({started_total} запусков)\n"
            f"• согласились на регистрацию: {consent_users} польз. ({consent_total} согласий)\n"
            f"• построили натальную карту: {chart_users} польз. ({chart_total} карт)\n"
            f"• платные услуги: {paid_cnt} оплат на сумму {paid_sum} руб.")
