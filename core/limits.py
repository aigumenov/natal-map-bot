"""Лимиты генераций.

Бесплатно: каждая функция доступна FREE_LIMIT_PER_DAY раз в сутки
(сутки считаем по московскому времени).
Сверх лимита — платные генерации, списываются кредиты из таблицы
generation_credits. Пока оплата (ЮKassa) не подключена, кредиты
выдаются вручную через SQL:

    INSERT INTO generation_credits (user_id, credits)
      SELECT id, 5 FROM users WHERE messenger_user_id = '<id>'
      ON CONFLICT (user_id) DO UPDATE
        SET credits = generation_credits.credits + 5;
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from core.db.engine import SessionFactory
from core.db.models import GenerationCredit, Usage, User

FREE_LIMIT_PER_DAY = 1

_MSK = timezone(timedelta(hours=3))


def _today() -> str:
    """Ключ суток в формате YYYY-MM-DD (по МСК)."""
    return datetime.now(_MSK).strftime("%Y-%m-%d")


def _usage_feature(fid: str) -> str:
    return f"gen:{fid}"


async def _resolve_user(session, mid: int) -> User | None:
    stmt = select(User).where(User.platform == "max",
                              User.messenger_user_id == str(mid))
    return (await session.execute(stmt)).scalar_one_or_none()


async def quota_status(mid: int, fid: str) -> dict:
    """Доступность функции fid для пользователя mid прямо сейчас.

    Возвращает словарь: free_available (bool), credits (int), day (str).
    """
    day = _today()
    async with SessionFactory() as session:
        user = await _resolve_user(session, mid)
        if user is None:  # пользователя ещё нет в базе — лимит не тратится
            return {"free_available": True, "credits": 0, "day": day}

        used = (await session.execute(
            select(Usage).where(
                Usage.user_id == user.id,
                Usage.feature == _usage_feature(fid),
                Usage.period == day,
            )
        )).scalar_one_or_none()

        credits_row = (await session.execute(
            select(GenerationCredit).where(GenerationCredit.user_id == user.id)
        )).scalar_one_or_none()

        return {
            "free_available": (used.used_count if used else 0) < FREE_LIMIT_PER_DAY,
            "credits": credits_row.credits if credits_row else 0,
            "day": day,
        }


async def register_generation(mid: int, fid: str) -> tuple[str, int]:
    """Фиксирует состоявшуюся генерацию: расходует бесплатный лимит или кредит.

    Вызывать ТОЛЬКО после успешной отправки результата пользователю.
    Возвращает (источник списания: "free" | "credit", остаток кредитов).
    """
    day = _today()
    async with SessionFactory() as session:
        user = await _resolve_user(session, mid)
        if user is None:
            return "free", 0

        used = (await session.execute(
            select(Usage).where(
                Usage.user_id == user.id,
                Usage.feature == _usage_feature(fid),
                Usage.period == day,
            )
        )).scalar_one_or_none()

        if used is None:
            session.add(Usage(user_id=user.id,
                              feature=_usage_feature(fid),
                              period=day,
                              used_count=1))
            await session.commit()
            return "free", 0

        if used.used_count < FREE_LIMIT_PER_DAY:
            used.used_count += 1
            await session.commit()
            return "free", 0

        credit = (await session.execute(
            select(GenerationCredit).where(GenerationCredit.user_id == user.id)
        )).scalar_one_or_none()
        if credit is not None and credit.credits > 0:
            credit.credits -= 1
            await session.commit()
            return "credit", credit.credits

        # сюда попасть не должно: квота проверяется на старте флоу
        return "free", 0
