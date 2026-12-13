"""Расчёт натальной карты: валидация ввода, геокодирование, отчёт kerykeion.

Вызывается из main.py. Можно проверить отдельно, без бота:
    python3 scripts/natal_report.py

Русификация: термины берутся из scripts/ru_labels.py, полный отчёт
ReportGenerator переводится функцией russify_text().
"""
from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import io
import re
import sys
from pathlib import Path

if __package__ in (None, ""):
    # файл запущен напрямую (python3 scripts/natal_report.py) —
    # добавляем корень проекта в путь поиска, чтобы import scripts.* работал
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


from scripts.ru_labels import (  # noqa: F401 — SIGN_RU для старых импортов
    SIGN_RU, ru, sign_emoji, russify_text,
)



# ---------- валидация ввода (возвращают данные или готовый текст ошибки) ----------

def parse_birth_date(text: str) -> tuple[int, int, int] | str:
    m = re.match(r"^(\d{1,2})\.(\d{1,2})\.(\d{4})$", text.strip())
    if not m:
        return "Не понял дату 📅 Напишите в формате ДД.ММ.ГГГГ, например 25.11.1986."
    try:
        d = dt.date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    except ValueError:
        return "Такой даты не существует 📅 Проверьте день и месяц, например 25.11.1986."
    if d > dt.date.today():
        return "Эта дата ещё не наступила 📅 Укажите дату рождения."
    if d.year < 1900:
        return "Пока поддерживаются даты с 1900 года 📅"
    return d.year, d.month, d.day


def parse_birth_time(text: str) -> tuple[int, int, bool] | str:
    """Возвращает (час, минута, время_неизвестно) или текст ошибки."""
    low = text.strip().lower()
    if low in ("не знаю", "неизвестно", "-", "нет"):
        return 12, 0, True
    m = re.match(r"^([01]?\d|2[0-3])[:.]([0-5]\d)$", text.strip())
    if not m:
        return ("Не понял время ⏰ Напишите в формате ЧЧ:ММ, например 06:10, "
                "или «не знаю».")
    return int(m.group(1)), int(m.group(2)), False


def parse_city(text: str) -> str | None:
    city = text.strip()
    if len(city) < 2 or not re.search(r"[а-яёa-z]", city, flags=re.IGNORECASE):
        return None
    return city


# ---------- геокодирование ----------

async def geocode_city(city: str) -> dict | None:
    """Геокодирование города: lat, lng, часовой пояс, страна."""
    from geopy.geocoders import Nominatim

    def _geo():
        geolocator = Nominatim(user_agent="natal-map-bot/1.0")
        return geolocator.geocode(city, language="ru", timeout=10)

    loc = await asyncio.to_thread(_geo)
    if loc is None:
        return None

    country_code = (loc.raw.get("address") or {}).get("country_code", "RU").upper()

    try:
        from timezonefinder import TimezoneFinder
    except ImportError:
        raise RuntimeError("timezonefinder не установлен: pip install timezonefinder")

    def _tz():
        return TimezoneFinder().timezone_at(lng=loc.longitude, lat=loc.latitude)

    tz = await asyncio.to_thread(_tz)
    return {"lat": loc.latitude, "lng": loc.longitude,
            "tz": tz or "Europe/Moscow", "country": country_code,
            "address": loc.address}


# ---------- расчёт ----------

def _point_text(point) -> str | None:
    """Достаёт знак и градус из точки kerykeion (совместимо с dict и моделью)."""
    if point is None:
        return None
    if isinstance(point, dict):
        sign, pos = point.get("sign"), point.get("position")
    else:
        sign, pos = getattr(point, "sign", None), getattr(point, "position", None)
    if sign is None:
        return None
    try:
        pos = float(pos)
    except (TypeError, ValueError):
        pos = None
    deg = f", {pos:.0f}°" if pos is not None else ""
    return f"{sign_emoji(str(sign))} {ru(str(sign))}{deg}"


def build_natal_report_sync(full_name: str, birth: dict,
                            city_name: str, geo: dict) -> tuple[str, str]:
    """Синхронный расчёт (запускать через asyncio.to_thread).

    Возвращает (краткая сводка, полный отчёт).
    """
    from kerykeion import AstrologicalSubjectFactory, ChartDataFactory, ReportGenerator

    subject = AstrologicalSubjectFactory.from_birth_data(
        name=(full_name or "Пользователь")[:40],
        year=birth["year"], month=birth["month"], day=birth["day"],
        hour=birth["hour"], minute=birth["minute"],
        city=city_name, nation=geo["country"],
        lat=geo["lat"], lng=geo["lng"], tz_str=geo["tz"],
        online=False, suppress_geonames_warning=True,
    )
    chart_data = ChartDataFactory.create_natal_chart_data(subject)

    sun = _point_text(subject.sun) or "—"
    moon = _point_text(subject.moon) or "—"
    asc = _point_text(subject.first_house)

    birth_line = (f"{birth['day']:02d}.{birth['month']:02d}.{birth['year']}, "
                  f"{birth['hour']:02d}:{birth['minute']:02d} ({geo['tz']})")
    lines = [
        "🪐 Натальная карта",
        f"Дата: {birth_line}",
        f"Место: {city_name} ({geo['lat']:.2f}, {geo['lng']:.2f})",
        "",
        f"☀️ Солнце — {sun}",
        f"🌙 Луна — {moon}",
    ]
    if asc:
        lines.append(f"⬆️ Асцендент — {asc}")
    if birth.get("unknown_time"):
        lines += ["", "⚠️ Время рождения принято как 12:00 — асцендент и дома "
                  "могут быть неточными."]

    # полный отчёт (ReportGenerator печатает в stdout — перехватываем)
    # и переводим его на русский через единый словарь ru_labels
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        ReportGenerator(chart_data).print_report()
    report_text = russify_text(buf.getvalue().strip())

    return "\n".join(lines), report_text


async def build_natal_report(full_name: str, birth: dict,
                             city_name: str, geo: dict) -> tuple[str, str]:
    return await asyncio.to_thread(
        build_natal_report_sync, full_name, birth, city_name, geo)


if __name__ == "__main__":
    # проверка модуля без бота — данные из примера
    geo = {"lat": 46.747258, "lng": 41.104302, "tz": "Europe/Moscow", "country": "RU"}
    summary, report = build_natal_report_sync(
        "Andrew Igumenov",
        {"year": 1986, "month": 11, "day": 25, "hour": 6, "minute": 10},
        "Rostov-on-Don", geo)
    print(summary)
    print("---")
    print(report)
