import sqlalchemy as sa

from datetime import datetime

from sqlalchemy import (
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from sqlalchemy import (
    Boolean, DateTime, ForeignKey, Integer, Numeric, String, Text,
    UniqueConstraint, func,
)
from sqlalchemy.dialects.postgresql import JSONB

import hashlib

class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    messenger_user_id: Mapped[str] = mapped_column(String(128), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(128))
    lang: Mapped[str] = mapped_column(String(8), nullable=False, default="ru")
    plan: Mapped[str] = mapped_column(String(16), nullable=False, default="none")
        # согласия и отписка
    marketing_consent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa.text("false"))
    unsubscribed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa.text("false"))
    anon_mode: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa.text("false"))



    # модерация
    is_blocked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=sa.text("false"))
    blocked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    block_reason: Mapped[str | None] = mapped_column(String(500))

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    __table_args__ = (UniqueConstraint("platform", "messenger_user_id", name="uq_user_platform_id"),)



class Consent(Base):
    __tablename__ = "consents"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    consent_type: Mapped[str] = mapped_column(String(32))  # pd_consent | terms
    doc_version: Mapped[str] = mapped_column(String(16))   # например "v1"
    accepted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("user_id", "consent_type", "doc_version", name="uq_consent"),
    )


class Chart(Base):
    __tablename__ = "charts"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    label: Mapped[str | None] = mapped_column(String(120))

    # персона для Kerykeion
    birth_name: Mapped[str] = mapped_column(String(200), nullable=False)
    birth_year: Mapped[int] = mapped_column(nullable=False)
    birth_month: Mapped[int] = mapped_column(nullable=False)
    birth_day: Mapped[int] = mapped_column(nullable=False)
    birth_hour: Mapped[int] = mapped_column(nullable=False)
    birth_minute: Mapped[int] = mapped_column(nullable=False)

    # место и опции — kwargs из примера kerykeion
    city: Mapped[str] = mapped_column(String(120), nullable=False)
    nation: Mapped[str] = mapped_column(String(2), nullable=False)
    lat: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    lng: Mapped[float] = mapped_column(Numeric(9, 6), nullable=False)
    tz_str: Mapped[str] = mapped_column(String(64), nullable=False)
    online: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    suppress_geonames_warning: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)

    house_system: Mapped[str] = mapped_column(String(32), nullable=False, default="placidus")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Calculation(Base):
    __tablename__ = "calculations"

    id: Mapped[int] = mapped_column(primary_key=True)
    chart_id: Mapped[int] = mapped_column(ForeignKey("charts.id", ondelete="CASCADE"))
    payload: Mapped[dict] = mapped_column(JSONB)              # снапшот вывода kerykeion
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class Usage(Base):
    __tablename__ = "usage"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    feature: Mapped[str] = mapped_column(String(64))          # "chart_calc", "synastry"...
    period: Mapped[str] = mapped_column(String(16))           # "2026-11"
    used_count: Mapped[int] = mapped_column(Integer, default=0)

    __table_args__ = (
        UniqueConstraint("user_id", "feature", "period", name="uq_usage_period"),
    )


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(16))             # monthly | one_time
    feature: Mapped[str | None]                               # для one_time — какой разбор
    amount: Mapped[float] = mapped_column(Numeric(10, 2))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|paid|failed
    paid_until: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

class StatsEvent(Base):
    __tablename__ = "stats_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    event: Mapped[str] = mapped_column(String(32), index=True)      # bot_started | consent | chart_generated | paid
    day_hash: Mapped[str | None] = mapped_column(String(16))        # обезличенный id пользователя на сутки
    amount: Mapped[float | None] = mapped_column(Numeric(10, 2))    # только для paid
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)

class GenerationCredit(Base):
    """Баланс платных генераций пользователя (пока выдаётся вручную, до ЮKassa)."""

    __tablename__ = "generation_credits"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False, unique=True,
    )
    credits: Mapped[int] = mapped_column(Integer, nullable=False, default=0,
                                         server_default=sa.text("0"))
    note: Mapped[str | None] = mapped_column(String(200))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True),
                                                        onupdate=func.now())