"""Синастрия: совместимость двух субъектов (kerykeion, DualChartDataModel).

Консольный режим + функции для интеграции в бота:
  parse_name(text)                -> имя или None
  build_synastry_report(...)      -> (summary, report_text) — для main.py
  generate_report_text(chart_data)-> русифицированный полный отчёт kerykeion

Данные субъектов: имя (обязательно), дата ДД.ММ.ГГГГ, время ЧЧ:ММ
(«не знаю» -> 12:00 с пометкой), город (геокодирование из natal_report).

Прямой запуск:  python3 scripts/synastry_report.py
Как модуль:     python3 -m scripts.synastry_report
"""

from __future__ import annotations

import asyncio
import io
import re
import sys
from contextlib import redirect_stdout
from pathlib import Path

# bootstrap: прямой запуск без -m добавляет корень проекта в sys.path
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from kerykeion import (
    AstrologicalSubjectFactory,
    ChartDataFactory,
    ReportGenerator,
)

from scripts.natal_report import (
    geocode_city,
    parse_birth_date,
    parse_birth_time,
    parse_city,
)
from scripts.ru_labels import ru, russify_text, sign_emoji, sign_prepositional

# ---------- вспомогательные: поля geo могут быть dict или объектом ----------

def _geo_field(geo, key, *aliases):
    for k in (key, *aliases):
        if isinstance(geo, dict):
            val = geo.get(k)
        else:
            val = getattr(geo, k, None)
        if val not in (None, ""):
            return val
    return None


def _subject(name: str, birth: dict, city: str, geo):
    """AstrologicalSubject по собранным данным рождения."""
    tz = _geo_field(geo, "tz_str", "tz", "timezone")
    lat = _geo_field(geo, "lat", "latitude")
    lng = _geo_field(geo, "lng", "lon", "lng", "longitude")
    nation = _geo_field(geo, "nation", "country_code", "cc") or "RU"
    return AstrologicalSubjectFactory.from_birth_data(
        name=name,
        year=birth["year"],
        month=birth["month"],
        day=birth["day"],
        hour=birth.get("hour", 12),
        minute=birth.get("minute", 0),
        city=city,
        nation=nation,
        lat=lat,
        lng=lng,
        tz_str=tz,
        online=False,
        suppress_geonames_warning=True,
    )


# ---------- совместимость: аспекты между картами ----------

HARMONIOUS = {"sextile", "trine"}
TENSE = {"square", "opposition"}
KEY_COUPLES = {
    frozenset(("Sun", "Moon")),
    frozenset(("Sun", "Sun")),
    frozenset(("Moon", "Moon")),
    frozenset(("Venus", "Mars")),
    frozenset(("Sun", "Ascendant")),
    frozenset(("Moon", "Ascendant")),
    frozenset(("Venus", "Venus")),
    frozenset(("Mars", "Mars")),
}


def _aspect_fields(a) -> tuple[str, str, str, float | None]:
    """(планета1, планета2, аспект, орбис) из модели аспекта любой версии."""
    p1 = getattr(a, "p1_name", None) or getattr(a, "planet_1", None) or ""
    p2 = getattr(a, "p2_name", None) or getattr(a, "planet_2", None) or ""
    asp = getattr(a, "name", None) or getattr(a, "aspect", None) or ""
    orbit = getattr(a, "orbit", None)
    try:
        orbit = float(orbit)
    except (TypeError, ValueError):
        orbit = None
    return p1, p2, asp, orbit


def _ru_planet(term: str) -> str:
    if not term:
        return ""
    out = ru(term)
    return out if out != term else term


def _ru_aspect(term: str) -> str:
    if not term:
        return ""
    for variant in (term, term.capitalize(), term.lower(), term.title()):
        out = ru(variant)
        if out != variant:
            return out
    return term


def _plural_aspects(n: int) -> str:
    """1 аспект / 2 аспекта / 5 аспектов."""
    if n % 100 in (11, 12, 13, 14):
        return f"{n} аспектов"
    if n % 10 == 1:
        return f"{n} аспект"
    if n % 10 in (2, 3, 4):
        return f"{n} аспекта"
    return f"{n} аспектов"

def _aspect_line(a, name1: str, name2: str) -> str:
    p1, p2, asp, orbit = _aspect_fields(a)
    orbit_txt = f" — орбис {orbit:.1f}°" if orbit is not None else ""
    return f"• {_ru_planet(p1)} ({name1}) {_ru_aspect(asp)} {_ru_planet(p2)} ({name2}){orbit_txt}"


def _compatibility_summary(chart_data, name1: str, name2: str,
                           birth1: dict, birth2: dict) -> str:
    """Краткая сводка совместимости: светила, счёт, ключевые аспекты."""
    lines: list[str] = [f"💞 Синастрия: {name1} + {name2}", ""]

    def luminary_line(subj, label) -> str:
        try:
            sun_sign = subj.sun.sign
            moon_sign = subj.moon.sign
            sun_deg = subj.sun.position
            moon_deg = subj.moon.position
        except Exception:
            return f"☀️ {label}: светила недоступны"
        return (f"☀️ {label}: Солнце в {sign_prepositional(sun_sign)} "
                f"{sign_emoji(sun_sign)} ({sun_deg:.1f}°), "
                f"Луна в {sign_prepositional(moon_sign)} "
                f"{sign_emoji(moon_sign)} ({moon_deg:.1f}°)")

    try:
        first = chart_data.first_subject
        second = chart_data.second_subject
    except AttributeError:
        first = second = None
    if first is not None:
        lines.append(luminary_line(first, name1))
        lines.append(luminary_line(second, name2))
        lines.append("")

    # официальный счёт kerykeion (метод Чиро Дискеполо), если модель его отдаёт
    score_model = getattr(chart_data, "relationship_score", None)
    if score_model is not None:
        try:
            value = int(score_model.score_value)
        except (TypeError, ValueError):
            value = None
        if value is not None:
            lines.append(f"⭐ Совместимость: {value} — {_score_wording(value)}")
            try:
                if bool(score_model.is_destiny_sign):
                    lines.append("🗽 Знак судьбы: солнца в одной стихии/качестве — "
                                 "связь «кармическая» по этой методике.")
            except Exception:
                pass
            lines.append("")

    # разбор аспектов: гармония vs напряжение
    aspects = getattr(chart_data, "aspects", None) or []
    harmonious: list = []
    tense: list = []
    for a in aspects:
        asp = (_aspect_fields(a)[2] or "").lower()
        pair = frozenset((_aspect_fields(a)[0], _aspect_fields(a)[1]))
        if asp in HARMONIOUS:
            harmonious.append(a)
        elif asp in TENSE:
            tense.append(a)
        if pair in KEY_COUPLES and asp:
            if asp in TENSE:
                tense.append(a)
            elif asp not in HARMONIOUS:
                harmonious.append(a)

    def _orbit_of(a):
        return _aspect_fields(a)[3] if _aspect_fields(a)[3] is not None else 999.0

    def _dedup(items: list) -> list:
        seen, out = set(), []
        for a in items:
            key = tuple(_aspect_fields(a)[:3])
            if key not in seen:
                seen.add(key)
                out.append(a)
        return out

    harmonious = _dedup(harmonious)
    tense = _dedup(tense)

    if harmonious:
        harmonious.sort(key=_orbit_of)
        lines.append(f"🌿 Сильные стороны ({len(harmonious)} гармоничных аспектов):")
        for a in harmonious[:6]:
            lines.append(_aspect_line(a, name1, name2))
        lines.append("")
    if tense:
        tense.sort(key=_orbit_of)
        lines.append(f"⚡ Напряжённые зоны ({len(tense)} аспектов) — зоны роста, не приговор:")
        for a in tense[:4]:
            lines.append(_aspect_line(a, name1, name2))
        lines.append("")
    if not harmonious and not tense:
        lines.append("Выраженных аспектов между картами не нашлось — "
                     "связь строится скорее на других факторах.")

    if birth1.get("unknown_time") or birth2.get("unknown_time"):
        lines.append("⏱ Время рождения одного из субъектов не указано — расчёт на 12:00, "
                     "асцендент и дома могут быть неточными.")
    return "\n".join(lines).rstrip()


def _score_wording(value: int) -> str:
    """Качественная оценка по таблице методики (0-35+)."""
    if value < 5:
        return "минимальная связь"
    if value < 10:
        return "средняя связь"
    if value < 15:
        return "значимая связь"
    if value < 20:
        return "очень значимая связь"
    if value < 30:
        return "исключительная связь"
    return "редкая исключительная связь"


# ---------- полный отчёт ----------

def generate_report_text(chart_data) -> str:
    """Русифицированный полный отчёт ReportGenerator по DualChartDataModel."""
    gen = ReportGenerator(chart_data)
    try:
        text = gen.generate_report()
    except TypeError:  # старые версии: только print_report()
        buf = io.StringIO()
        with redirect_stdout(buf):
            gen.print_report()
        text = buf.getvalue()
    except Exception:
        buf = io.StringIO()
        with redirect_stdout(buf):
            gen.print_report()
        text = buf.getvalue()
    return russify_text(text.rstrip())


# ---------- ядро: расчёт синастрии (синхронно) ----------

def compute_synastry(name1: str, birth1: dict, city1: str, geo1,
                     name2: str, birth2: dict, city2: str, geo2) -> tuple[str, str]:
    """Считает синастрию и возвращает (краткую сводку, полный отчёт)."""
    first = _subject(name1, birth1, city1, geo1)
    second = _subject(name2, birth2, city2, geo2)
    chart_data = ChartDataFactory.create_synastry_chart_data(first, second)
    summary = _compatibility_summary(chart_data, name1, name2, birth1, birth2)
    report_text = generate_report_text(chart_data)
    return summary, report_text


async def build_synastry_report(name1: str, birth1: dict, city1: str, geo1,
                                name2: str, birth2: dict, city2: str, geo2) -> tuple[str, str]:
    """Асинхронная обёртка для main.py: расчёт выносится из потока событий."""
    return await asyncio.to_thread(
        compute_synastry, name1, birth1, city1, geo1, name2, birth2, city2, geo2)


# ---------- валидация ввода ----------

_NAME_RE = re.compile(r"^[\w\s'\-.Ѐ-ӿ]+$")


def parse_name(text: str) -> str | None:
    """Имя обязано быть непустым и содержать буквы. None — ошибка."""
    name = re.sub(r"\s+", " ", (text or "").strip()).strip(" -.,")
    if not (1 <= len(name) <= 40):
        return None
    if not _NAME_RE.match(name):
        return None
    if not re.search(r"[A-Za-z\u0400-\u04ff]", name):
        return None
    return name


# ---------- консольный режим ----------

class ConsoleCancelled(Exception):
    pass


def _is_cancel(raw: str) -> bool:
    return raw.strip().lower() in ("отмена", "/отмена", "cancel", "q", "выход")


def _ask(prompt: str, validator, error_text: str):
    while True:
        raw = input(prompt).strip()
        if _is_cancel(raw):
            raise ConsoleCancelled()
        parsed = validator(raw)
        if parsed is None or isinstance(parsed, str):
            print(error_text)
            continue
        return parsed


SINASTRY_SUBJ_STEPS = [
    ("имя", "Имя {n} субъекта (например, Анна): ", "Напишите имя буквами, например «Анна»."),
    ("дата", "Дата рождения субъекта {n} (ДД.ММ.ГГГГ, например 25.11.1986): ",
     "Дата не распознана. Формат ДД.ММ.ГГГГ, например 25.11.1986."),
    ("время", "Время рождения субъекта {n} (ЧЧ:ММ, например 06:10; «не знаю» — 12:00): ",
     "Время не распознано. Формат ЧЧ:ММ или «не знаю»."),
    ("город", "Город рождения субъекта {n} (например, Ростов-на-Дону): ",
     "Город не распознан. Напишите название буквами."),
]


async def _ask_subject(n: int) -> tuple[str, dict, str, object]:
    print(f"--- Субъект {n} ---")
    name = _ask("Имя субъекта %d: " % n, parse_name,
                "Напишите имя буквами, например «Анна».")
    while True:
        try:
            date_raw = input("Дата рождения субъекта %d (ДД.ММ.ГГГГ): " % n).strip()
        except EOFError:
            raise ConsoleCancelled()
        if _is_cancel(date_raw):
            raise ConsoleCancelled()
        parsed = parse_birth_date(date_raw)
        if not isinstance(parsed, str):
            break
        print(parsed)
    year, month, day = parsed
    while True:
        try:
            time_raw = input("Время рождения субъекта %d (ЧЧ:ММ; «не знаю» — 12:00): " % n).strip()
        except EOFError:
            raise ConsoleCancelled()
        if _is_cancel(time_raw):
            raise ConsoleCancelled()
        parsed_t = parse_birth_time(time_raw)
        if not isinstance(parsed_t, str):
            break
        print(parsed_t)
    hour, minute, unknown_time = parsed_t
    birth = {"year": year, "month": month, "day": day,
             "hour": hour, "minute": minute, "unknown_time": unknown_time}
    while True:
        try:
            city_raw = input("Город рождения субъекта %d: " % n).strip()
        except EOFError:
            raise ConsoleCancelled()
        if _is_cancel(city_raw):
            raise ConsoleCancelled()
        city = parse_city(city_raw)
        if city is not None:
            break
        print("Напишите название города буквами, например Ростов-на-Дону.")
    print("Ищу город и считаю синастрию… ⏳")
    try:
        geo = await geocode_city(city)
    except RuntimeError:
        print("Не хватает пакета для определения часового пояса.")
        print("Установите его: pip install timezonefinder")
        raise ConsoleCancelled()
    if geo is None:
        print(f"Город «{city}» не найден. Проверьте название "
              "(можно с областью: «Таганрог, Россия»).")
        raise ConsoleCancelled()
    return name, birth, city, geo


async def run_console() -> None:
    print("💞 Синастрия — совместимость двух субъектов.")
    print("«Отмена» в любой момент — выход.")
    try:
        name1, birth1, city1, geo1 = await _ask_subject(1)
        name2, birth2, city2, geo2 = await _ask_subject(2)
    except ConsoleCancelled:
        print("Отменено.")
        return
    try:
        summary, report_text = await build_synastry_report(
            name1, birth1, city1, geo1, name2, birth2, city2, geo2)
    except Exception as exc:  # noqa: BLE001
        print(f"Не удалось построить синастрию: {exc}")
        print("Проверьте даты и города, попробуйте заново.")
        return
    print()
    print(summary)
    print()
    print("📄 Полный отчёт:")
    print(report_text)


if __name__ == "__main__":
    try:
        asyncio.run(run_console())
    except KeyboardInterrupt:
        print()
        print("Прервано.")
