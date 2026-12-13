#!/usr/bin/env python3
"""Прогноз на сейчас / на произвольный момент неба.

Два способа работы:
- консоль: python3 scripts/current_time_report.py — все данные запрашиваются
  текстовым вводом с проверкой формата;
- бот: parse_moment() и build_current_time_report() без input() —
  их вызывает main.py в пошаговом диалоге.

Русификация: отчёт ReportGenerator переводится функцией russify_text()
из scripts/ru_labels.py.
"""

from __future__ import annotations

import sys
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from geopy.exc import GeocoderServiceError, GeocoderTimedOut
from geopy.geocoders import Nominatim

from kerykeion import AstrologicalSubjectFactory, ChartDataFactory, ReportGenerator

from scripts.ru_labels import russify_text


# ---------- константы ----------
GEO_USER_AGENT = "natal-map-bot/0.1"
DEFAULT_CITY = "Ростов-на-Дону"      # только для консоли (Enter)
DEFAULT_NATION = "RU"
DEFAULT_TZ = "Europe/Moscow"
DEFAULT_LAT, DEFAULT_LNG = 47.224849, 39.718760   # дефолт generate_report_text
YEAR_MIN, YEAR_MAX = 1800, 2400      # рабочий охват эфемерид

MOMENT_HINT = (
    "Формат момента: ДД.ММ.ГГГГ ЧЧ:ММ — например «21.03.2026 14:35».\n"
    "Или напишите «сейчас» для текущего момента."
)
COORDS_HINT = (
    "Формат координат: ШИРОТА ДОЛГОТА через пробел — например «47.224849 39.718760».\n"
    "Широта: от -90 до 90 (положительная — север), долгота: от -180 до 180\n"
    "(положительная — восток). Дробь отделяйте точкой, не запятой."
)
TZ_HINT = (
    "Формат часового пояса: «Регион/Город» из базы IANA — например\n"
    "«Europe/Moscow», «Asia/Yekaterinburg», «Europe/London»."
)

YES = ("", "да", "д", "y", "yes")


# ---------- разбор момента времени ----------
def _parse_moment_strict(raw: str) -> dict:
    """«ДД.ММ.ГГГГ ЧЧ:ММ» -> dict(year, month, day, hour, minute). ValueError при ошибке."""
    parts = raw.replace(",", " ").split()
    if len(parts) != 2:
        raise ValueError(
            f"Ожидались дата и время через пробел — два элемента, "
            f"а получено {len(parts)}."
        )
    date_s, time_s = parts
    try:
        d = datetime.strptime(date_s, "%d.%m.%Y")
    except ValueError:
        raise ValueError(
            f"Не разобрал дату «{date_s}». Нужен формат ДД.ММ.ГГГГ "
            "(например 21.03.2026); проверьте, что день и месяц существуют — "
            "31.02 такой даты нет."
        ) from None
    try:
        t = datetime.strptime(time_s, "%H:%M")
    except ValueError:
        raise ValueError(
            f"Не разобрал время «{time_s}». Нужен формат ЧЧ:ММ "
            "(часы 00–23, минуты 00–59, например 14:35)."
        ) from None
    if not (YEAR_MIN <= d.year <= YEAR_MAX):
        raise ValueError(
            f"Год {d.year} вне рабочего диапазона эфемерид {YEAR_MIN}–{YEAR_MAX}."
        )
    return {"year": d.year, "month": d.month, "day": d.day,
            "hour": t.hour, "minute": t.minute}


def parse_moment(raw: str) -> dict | None | str:
    """Для бота: dict — момент, None — «сейчас», str — подробный текст ошибки."""
    s = (raw or "").strip()
    if s.lower() in ("сейчас", "now", ""):
        return None
    try:
        return _parse_moment_strict(s)
    except ValueError as err:
        return f"⚠ {err}\n\n{MOMENT_HINT}"


# ---------- разбор координат и пояса (консоль) ----------
def parse_coords(raw: str) -> tuple[float, float]:
    """«ШИРОТА ДОЛГОТА» -> (lat, lng). ValueError при ошибке."""
    parts = raw.replace(",", " ").split()
    if len(parts) != 2:
        raise ValueError(f"Ожидались два числа через пробел, получено {len(parts)}.")
    try:
        lat, lng = float(parts[0]), float(parts[1])
    except ValueError:
        raise ValueError(
            f"«{parts[0]} {parts[1]}» не похожи на числа. "
            "Дробь отделяйте точкой: 47.224849, а не 47,224849."
        ) from None
    if not (-90 <= lat <= 90):
        raise ValueError(f"Широта {lat} вне диапазона -90…90.")
    if not (-180 <= lng <= 180):
        raise ValueError(f"Долгота {lng} вне диапазона -180…180.")
    return lat, lng


def parse_tz(raw: str) -> str:
    try:
        ZoneInfo(raw)
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"Часовой пояс «{raw}» не найден в базе IANA.") from None
    return raw


# ---------- помощь бот-флоу: ключи из geo-словаря natal_report ----------
def extract_geo(geo: dict) -> tuple[float, float, str]:
    """Достаёт (lat, lng, tz) из словаря геокодирования geocode_city."""
    lat = geo.get("lat", geo.get("latitude"))
    lng = geo.get("lng", geo.get("lon", geo.get("longitude")))
    tz = geo.get("tz") or geo.get("timezone") or geo.get("tz_str")
    if lat is None or lng is None or not tz:
        raise ValueError(
            f"неожиданный формат geo-словаря: {list(geo.keys())}"
        )
    return float(lat), float(lng), str(tz)


# ---------- расчёт (чистая функция, без диалога) ----------
def build_current_time_report(
    *,
    when: dict | None,
    city: str,
    nation: str = DEFAULT_NATION,
    lat: float,
    lng: float,
    tz_str: str,
) -> str:
    """Текст отчёта по моменту: when=None — текущий момент,
    иначе dict(year, month, day, hour, minute) по местному времени пояса tz_str."""
    if when is None:
        subject = AstrologicalSubjectFactory.from_current_time(
            city=city, nation=nation, lng=lng, lat=lat,
            tz_str=tz_str, online=False,
        )
    else:
        subject = AstrologicalSubjectFactory.from_birth_data(
            "Момент", when["year"], when["month"], when["day"],
            when["hour"], when["minute"],
            city=city, nation=nation, lng=lng, lat=lat,
            tz_str=tz_str, online=False,
        )
    chart = ChartDataFactory.create_chart_data("Natal", first_subject=subject)
    report = ReportGenerator(chart)
    buf = StringIO()
    with redirect_stdout(buf):
        report.print_report(include_aspects=True)
    return russify_text(buf.getvalue().rstrip())


def generate_report_text(**kwargs) -> str:
    """Совместимость со старым вызовом: всё по умолчанию, когда=None (сейчас)."""
    return build_current_time_report(
        when=kwargs.get("when"),
        city=kwargs.get("city", DEFAULT_CITY),
        nation=kwargs.get("nation", DEFAULT_NATION),
        lat=kwargs.get("lat", DEFAULT_LAT),
        lng=kwargs.get("lng", DEFAULT_LNG),
        tz_str=kwargs.get("tz_str", DEFAULT_TZ),
    )


# ---------- консольный ввод (только при запуске файла напрямую) ----------
def ask(prompt: str, parser, *, default=None, hint: str = ""):
    while True:
        raw = input(prompt).strip()
        if not raw and default is not None:
            return default
        if not raw:
            print("Ввод пустой. " + hint)
            continue
        try:
            return parser(raw)
        except ValueError as err:
            print(f"⚠ {err}\n{hint}")


def ask_moment() -> dict | None:
    while True:
        raw = input("\nМомент времени («сейчас»/Enter — текущий, или ДД.ММ.ГГГГ ЧЧ:ММ): ").strip()
        if not raw:
            return None
        try:
            return _parse_moment_strict(raw)
        except ValueError as err:
            print(f"⚠ {err}\n{MOMENT_HINT}")


def ask_manual_coords() -> dict:
    lat, lng = ask("Широта и долгота через пробел: ", parse_coords, hint=COORDS_HINT)
    return {"city": "Местоположение по координатам",
            "nation": DEFAULT_NATION, "lat": lat, "lng": lng}


def ask_location() -> dict:
    raw = input(f"\nГород (Enter — {DEFAULT_CITY}, «к» — координаты вручную): ").strip()
    if raw.lower() in ("к", "c"):
        return ask_manual_coords()
    if not raw:
        raw = DEFAULT_CITY

    geolocator = Nominatim(user_agent=GEO_USER_AGENT)
    while True:
        try:
            loc = geolocator.geocode(f"{raw}, {DEFAULT_NATION}", timeout=10, language="ru")
        except (GeocoderTimedOut, GeocoderServiceError) as err:
            print(f"⚠ Сервис геокодирования недоступен ({err.__class__.__name__}).")
            return ask_manual_coords()

        if loc is None:
            print(f"⚠ Город «{raw}» не найден в OpenStreetMap.")
            raw = input("Город (уточните написание, «к» — вручную): ").strip()
            if raw.lower() in ("к", "c"):
                return ask_manual_coords()
            if not raw:
                raw = DEFAULT_CITY
            continue

        lat, lng = round(loc.latitude, 6), round(loc.longitude, 6)
        print(f"Найдено: {loc.address} (широта {lat}, долгота {lng}).")
        if input("Подходит? (Enter — да, что-то другое — поиск заново): ").strip().lower() in YES:
            return {"city": raw, "nation": DEFAULT_NATION, "lat": lat, "lng": lng}


def ask_tz() -> str:
    return ask(f"\nЧасовой пояс (Enter — {DEFAULT_TZ}): ",
               parse_tz, default=DEFAULT_TZ, hint=TZ_HINT)


def main() -> None:
    print("=" * 60)
    print("ОТЧЁТ ПО МОМЕНТУ НЕБА")
    print("=" * 60)
    while True:
        when = ask_moment()
        loc = ask_location()
        tz_str = ask_tz()

        print("\nСчитаю…")
        try:
            report = build_current_time_report(
                when=when, city=loc["city"], nation=loc["nation"],
                lat=loc["lat"], lng=loc["lng"], tz_str=tz_str,
            )
        except Exception as err:
            print(f"⚠ Расчёт не удался: {err.__class__.__name__}: {err}")
        else:
            moment = "текущий момент" if when is None else (
                f"{when['day']:02d}.{when['month']:02d}.{when['year']} "
                f"{when['hour']:02d}:{when['minute']:02d} ({tz_str})"
            )
            print(f"\nМесто: {loc['city']} ({loc['lat']}, {loc['lng']}), пояс {tz_str}")
            print(f"Момент: {moment}\n")
            print(report)

        if input("\nЕщё расчёт? (Enter — да, что-то другое — выход): ").strip().lower() not in YES:
            break
    print("Готово.")


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError):
        print("\nПрервано.")
