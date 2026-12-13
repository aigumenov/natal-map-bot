"""Генерация натальной карты в SVG (kerykeion ChartDrawer).

Бот вызывает generate_natal_chart_svg(...):
- принимает данные рождения (словарь birth из FSM main.py),
- город и geo-словарь от geocode_city,
- создаёт субъект и отрисовывает карту,
- сохраняет SVG в scripts/svg_output/ и возвращает путь к файлу.

SVG пишется с remove_css_variables=True: все стили инлайнятся,
CSS-переменные var(--kerykeion-...) убираются. Так файл корректно
открывается не только в браузере, но и конвертируется в PNG.
"""
import logging
import re
import time
from pathlib import Path

from kerykeion import AstrologicalSubjectFactory, ChartDataFactory, ChartDrawer

log = logging.getLogger("svg")

OUTPUT_DIR = Path(__file__).resolve().parent / "svg_output"

# Дополнительные метки на карте. Каждая молчит, если нечего показывать.
# Если в вашей версии kerykeion их нет — _make_drawer сам их отбросит.
DRAWER_MARKS = {
    "show_motion_state": True,     # стационарные планеты (знак у глифа)
    "show_out_of_bounds": True,    # планеты вне максимального склонения Солнца
    "show_aspect_movement": True,  # расходящиеся аспекты пунктиром
}


def svg_geo_keys(geo: dict) -> tuple[float, float, str]:
    """Достаёт (lat, lng, tz) из geo-словаря, который вернул geocode_city."""
    lat = geo.get("lat", geo.get("latitude"))
    lng = geo.get("lng", geo.get("lon", geo.get("longitude")))
    tz = geo.get("tz") or geo.get("timezone") or geo.get("tz_str")
    if lat is None or lng is None or not tz:
        raise ValueError(f"неожиданный формат geo-словаря: {list(geo.keys())}")
    return float(lat), float(lng), str(tz)


def _safe_name(text: str) -> str:
    return re.sub(r"[^\w\-]+", "_", (text or "")).strip("_")[:40] or "user"


def build_natal_subject(full_name: str, birth: dict, city: str, geo: dict):
    lat, lng, tz_str = svg_geo_keys(geo)
    nation = geo.get("country_code") or geo.get("nation") or "RU"
    unknown = bool(birth.get("unknown_time"))
    return AstrologicalSubjectFactory.from_birth_data(
        name=_safe_name(full_name) or "Клиент",
        year=int(birth["year"]),
        month=int(birth["month"]),
        day=int(birth["day"]),
        hour=12 if unknown else int(birth["hour"]),
        minute=0 if unknown else int(birth["minute"]),
        city=city or "Unknown",
        nation=nation,
        lng=lng,
        lat=lat,
        tz_str=tz_str,
        online=False,
        suppress_geonames_warning=True,
    )


def _make_drawer(chart_data):
    """ChartDrawer с русским языком и метками; на старых версиях — без них."""
    for kwargs in ({"chart_language": "RU", **DRAWER_MARKS},
                   dict(DRAWER_MARKS),
                   {}):
        try:
            return ChartDrawer(chart_data, **kwargs)
        except (TypeError, ValueError):
            continue
    return ChartDrawer(chart_data)


def _clean_svg_string(drawer) -> str:
    """SVG без CSS-переменных: kerykeion сам инлайнит все стили.

    Параметр появился в kerykeion 5.12+; на старых версиях его нет —
    тогда возвращаем обычный SVG, а переменные подчистит svg_to_png.py.
    """
    try:
        return drawer.generate_svg_string(remove_css_variables=True)
    except (TypeError, ValueError):
        return drawer.generate_svg_string()


def generate_natal_chart_svg(full_name: str, birth: dict, city: str,
                             geo: dict, user_id=0) -> Path:
    """Строит натальную карту и сохраняет её в SVG. Возвращает путь к файлу."""
    subject = build_natal_subject(full_name, birth, city, geo)
    chart_data = ChartDataFactory.create_natal_chart_data(subject)
    drawer = _make_drawer(chart_data)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    ts = time.strftime("%Y%m%d_%H%M%S")
    stem = f"{_safe_name(full_name)}_{ts}"
    svg_string = _clean_svg_string(drawer)

    out_path = OUTPUT_DIR / f"{stem}.svg"
    out_path.write_text(svg_string, encoding="utf-8")
    log.info("SVG сохранён: %s (%d КБ)", out_path, out_path.stat().st_size // 1024)
    return out_path


if __name__ == "__main__":
    # быстрый офлайн-тест: python3 scripts/svg.py
    demo_birth = {"year": 1990, "month": 8, "day": 25,
                  "hour": 12, "minute": 0, "unknown_time": False}
    demo_geo = {"lat": 51.5074, "lng": -0.1276, "tz": "Europe/London"}
    print(generate_natal_chart_svg("Demo", demo_birth, "London", demo_geo, user_id=0))
