#!/usr/bin/env python3
"""Персональный прогноз: транзиты текущего неба к натальной карте.

Два способа работы:
- консоль: python3 scripts/transit_report.py — данные запрашиваются
  текстовым вводом с проверкой формата;
- бот: build_transit_report() без input() — её вызывает main.py
  в пошаговом диалоге (дата, время, город рождения и момент прогноза).

Расчёт: двойная карта kerykeion (ChartDataFactory.create_transit_chart_data):
слева — натальные планеты, справа — транзитные, аспекты между ними и есть
персональный прогноз. Краткая сводка собирается по транзитам к Солнцу,
Луне и асценденту; полный отчёт ReportGenerator русифицируется через
scripts/ru_labels.py (правило проекта: переводы — только в ru_labels).
"""

from __future__ import annotations

import asyncio
import sys
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kerykeion import AstrologicalSubjectFactory, ChartDataFactory, ReportGenerator

from scripts.current_time_report import MOMENT_HINT, extract_geo, parse_moment
from scripts.natal_report import (
    geocode_city, parse_birth_date, parse_birth_time, parse_city,
)
from scripts.ru_labels import ru, russify_text


# ---------- константы ----------

TRANSIT_PLANETS = {
    "Sun", "Moon", "Mercury", "Venus", "Mars", "Jupiter", "Saturn",
    "Uranus", "Neptune", "Pluto", "True_North_Lunar_Node",
}
KEY_POINTS = {"Sun", "Moon", "Ascendant", "Asc"}   # синоним Asc — на старых версиях
HARMONIOUS = {"trine", "sextile"}
TENSE = {"square", "opposition"}
ASPECT_RANK = {"conjunction": 0, "trine": 1, "sextile": 2,
               "opposition": 3, "square": 4, "quincunx": 5, "semisextile": 6}
POINT_RANK = {"Sun": 0, "Moon": 1, "Ascendant": 2, "Asc": 2}
GLYPHS = {
    "conjunction": "☌", "trine": "△", "sextile": "✶",
    "square": "□", "opposition": "☍", "quincunx": "⚻", "semisextile": "⚺",
}


# ---------- сборка субъектов и отчёта (синхронное ядро) ----------

def _build_transit_report_sync(
    full_name: str,
    birth: dict,
    city: str,
    geo: dict,
    when: dict | None = None,
) -> tuple[str, str]:
    """(сводка, полный отчёт). birth: dict(year, month, day, hour, minute,
    unknown_time) — как его собирает main.py; when: None — текущий момент,
    dict(year, month, day, hour, minute) — произвольный момент прогноза.

    Положение местоположения при «сейчас» берём из города рождения:
    на межкартовые аспекты оно не влияет, а пустых перестроек избегаем.
    """
    lat, lng, tz_str = extract_geo(geo)
    nation = str(geo.get("nation") or "RU")
    unknown_time = bool(birth.get("unknown_time"))
    hour = 12 if unknown_time else int(birth.get("hour", 12))
    minute = 0 if unknown_time else int(birth.get("minute", 0))

    natal = AstrologicalSubjectFactory.from_birth_data(
        name=full_name, year=birth["year"], month=birth["month"],
        day=birth["day"], hour=hour, minute=minute,
        city=city, nation=nation, lng=lng, lat=lat, tz_str=tz_str,
        online=False,
    )
    if when is None:
        transit = AstrologicalSubjectFactory.from_current_time(
            city=city, nation=nation, lng=lng, lat=lat, tz_str=tz_str,
            online=False,
        )
        when_label = datetime.now().strftime("%d.%m.%Y %H:%M")
    else:
        transit = AstrologicalSubjectFactory.from_birth_data(
            name="Транзит", year=when["year"], month=when["month"],
            day=when["day"], hour=when["hour"], minute=when["minute"],
            city=city, nation=nation, lng=lng, lat=lat, tz_str=tz_str,
            online=False,
        )
        when_label = (f"{when['day']:02d}.{when['month']:02d}."
                      f"{when['year']} {when['hour']:02d}:{when['minute']:02d}")

    chart = ChartDataFactory.create_transit_chart_data(natal, transit)
    summary = _build_summary(full_name, city, when_label, chart, unknown_time)

    report = ReportGenerator(chart)
    buf = StringIO()
    with redirect_stdout(buf):
        report.print_report(include_aspects=True)
    return summary, russify_text(buf.getvalue().rstrip())


async def build_transit_report(
    full_name: str, birth: dict, city: str, geo: dict,
    when: dict | None = None,
) -> tuple[str, str]:
    """Асинхронная обёртка для бота: расчёт в отдельном потоке,
    не блокирует цикл событий."""
    return await asyncio.to_thread(
        _build_transit_report_sync, full_name, birth, city, geo, when,
    )


# ---------- краткая сводка ----------

def _cross_aspects(chart, points: set | None) -> list[tuple[str, str, str, float]]:
    """Аспекты МЕЖДУ картами, отобранные от натальных точек.

    Возвращает (транзитная планета, аспект в нижнем регистре,
    натальная точка, орб). Стороны (p1/p2) в разных версиях kerykeion
    могут меняться местами, поэтому смотрим обе; Солнце и Луна бывают
    и натальными точками, и транзитными планетами — отсюда же условие
    x != y, чтобы отсечь «Солнце к Солнцу»."""
    rows: list[tuple[str, str, str, float]] = []
    for a in getattr(chart, "aspects", None) or []:
        p1 = getattr(a, "p1_name", "")
        p2 = getattr(a, "p2_name", "")
        asp = (getattr(a, "aspect", "") or "").strip().lower()
        orb = float(getattr(a, "orbit", 0) or 0)
        for point, transit in ((p1, p2), (p2, p1)):
            if point in points and transit in TRANSIT_PLANETS and point != transit:
                rows.append((transit, asp, point, orb))
                break
    return rows


def _build_summary(name: str, city: str, when_label: str,
                   chart, unknown_time: bool) -> str:
    points = set(KEY_POINTS)
    if unknown_time:
        points -= {"Ascendant", "Asc"}  # асцендент на 12:00 — не ваш
    rows = _cross_aspects(chart, points)
    rows.sort(key=lambda r: (POINT_RANK.get(r[2], 9),
                             ASPECT_RANK.get(r[1], 9), r[3]))

    lines = [f"🔮 Персональный прогноз — {name}",
             f"Момент: {when_label} ({city})", ""]

    if not rows:
        lines.append("Значимых транзитов к Солнцу, Луне и асценденту "
                     "сейчас нет — фон дня ровный.")
    else:
        lines.append("Ключевые транзиты дня:")
        for transit, asp, point, orb in rows[:6]:
            orb_s = f"{orb:.1f}".replace(".", ",")
            glyph = GLYPHS.get(asp, "·")
            lines.append(f"• {ru(transit)} {glyph} {ru(point)} — "
                         f"{ru(asp).capitalize()}, орб {orb_s}°")
        harm = sum(1 for r in rows if r[1] in HARMONIOUS)
        tense = sum(1 for r in rows if r[1] in TENSE)
        lines.append("")
        lines.append(f"По ключевым точкам: гармоничных {harm}, напряжённых {tense}.")

    if unknown_time:
        lines.append("")
        lines.append("⚠ Время рождения неизвестно (расчёт на 12:00) — "
                     "транзиты к асценденту не показаны.")
    lines.append("")
    lines.append("Полный отчёт ниже.")
    return "\n".join(lines)


# ---------- консольный ввод (только при запуске файла напрямую) ----------

def main() -> None:
    print("🔮 Персональный прогноз: транзиты неба к натальной карте.\n")

    name = ""
    while not name:
        name = input("Ваше имя: ").strip()

    while True:
        raw = input("Дата рождения (ДД.ММ.ГГГГ): ").strip()
        parsed = parse_birth_date(raw)
        if isinstance(parsed, str):
            print(parsed)
            continue
        y, m, d = parsed
        break

    while True:
        raw = input("Время рождения (ЧЧ:ММ, «не знаю» — пропустить): ").strip()
        parsed = parse_birth_time(raw)
        if isinstance(parsed, str):
            print(parsed)
            continue
        hh, mm, unknown = parsed
        break

    while True:
        raw = input("Город рождения: ").strip()
        city = parse_city(raw)
        if city is None:
            print("Напишите название города буквами, например Ростов-на-Дону.")
            continue
        break

    print("Ищу город… ⏳")
    try:
        geo = asyncio.run(geocode_city(city))
    except RuntimeError:
        print("Не хватает пакета для определения часового пояса. "
              "Установите его: pip install timezonefinder")
        return
    if geo is None:
        print(f"Город «{city}» не найден. Попробуйте с областью, "
              "например «Таганрог, Россия».")
        return

    while True:
        raw = input(f"\nМомент прогноза. {MOMENT_HINT}\n> ").strip()
        when = parse_moment(raw)
        if isinstance(when, str):
            print(when)
            continue
        break

    birth = {"year": y, "month": m, "day": d,
             "hour": 12 if unknown else hh, "minute": 0 if unknown else mm,
             "unknown_time": unknown}
    summary, report_text = asyncio.run(
        build_transit_report(name, birth, city, geo, when),
    )
    print("\n" + summary)
    print("\n" + report_text)


if __name__ == "__main__":
    main()
