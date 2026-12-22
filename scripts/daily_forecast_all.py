# -*- coding: utf-8 -*-
"""
daily_forecast_all.py — ежедневный ОБЩИЙ прогноз для 12 знаков (sun-sign формат).

Механика: транзиты текущего неба к шаблонному Солнцу знака (середина знака,
12:00, расчёт по EphemerisDataFactory + TransitsTimeRangeFactory). Один прогон
эфемерид на день × 12 шаблонных карт. Кэш результата на день:
scripts/daily_cache/daily_YYYY-MM-DD.json (в .gitignore).

Уникализация текстов БЕЗ ИИ — четыре слоя:
  1) приоритет планет: правитель знака → Меркурий/Венера/Марс → Солнце/Юпитер/
     Сатурн → высшие планеты → Луна (в самом конце);
  2) трактовки зависят от стихии знака (огонь/земля/воздух/вода);
  3) совет дня по знаку — ротация трёх советов по дню года;
  4) дедупликация по паре «планета-аспект», максимум 2 аспекта на знак,
     не больше одного лунного.

Орбы:
  - пороги допуска зависят от скорости планеты (Луна 3°, Меркурий/Венера/Марс
    4°, Солнце 5°, Юпитер и медленнее 6°);
  - три полки орба с разными формулировками и пометкой в строке:
    до 1° — «⚡ точный аспект», до 3° — «🌫 фон дня», дальше — «🌫 отдалённый фон»;
  - итоговая строка знака: сколько точных аспектов и сколько фона дня.

Публичные функции для бота:
    forecast_for_sign(key)      — текст прогноза одного знака (для меню)
    available_signs()           — [(key, "♈ Овен"), ...] для клавиатуры
    build_channel_post(...)     — компактный пост для канала MAX (CTA из env)

Консольный режим: python3 scripts/daily_forecast_all.py
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

# Прямой запуск без -m: добавляем корень проекта в sys.path (правило проекта)
if __package__ in (None, ""):
    _ROOT = Path(__file__).resolve().parents[1]
    if str(_ROOT) not in sys.path:
        sys.path.insert(0, str(_ROOT))

from kerykeion import (  # noqa: E402
    AstrologicalSubjectFactory,
    EphemerisDataFactory,
    TransitsTimeRangeFactory,
)

from scripts.ru_labels import ru, sign_prepositional, sign_ru  # noqa: E402

# ----------------------------------------------------------------------------
# Константы
# ----------------------------------------------------------------------------

CACHE_DIR = Path(__file__).resolve().parent / "daily_cache"
MSK = timezone(timedelta(hours=3))

HOME_LNG, HOME_LAT, HOME_TZ = 37.62, 55.75, "Europe/Moscow"  # точка наблюдения

# Знаки: ключ, англ. имя, середина знака (месяц, день) для шаблонного Солнца,
# стихия, правитель. Порядок — астрологический, с Овна.
_SIGNS: list[dict] = [
    {"key": "aries",      "name": "Aries",      "mid": (4, 1),  "element": "fire",  "ruler": "Mars"},
    {"key": "taurus",     "name": "Taurus",     "mid": (5, 1),  "element": "earth", "ruler": "Venus"},
    {"key": "gemini",     "name": "Gemini",     "mid": (6, 1),  "element": "air",   "ruler": "Mercury"},
    {"key": "cancer",     "name": "Cancer",     "mid": (7, 1),  "element": "water", "ruler": "Moon"},
    {"key": "leo",        "name": "Leo",        "mid": (8, 1),  "element": "fire",  "ruler": "Sun"},
    {"key": "virgo",      "name": "Virgo",      "mid": (9, 1),  "element": "earth", "ruler": "Mercury"},
    {"key": "libra",      "name": "Libra",      "mid": (10, 1), "element": "air",   "ruler": "Venus"},
    {"key": "scorpio",    "name": "Scorpio",    "mid": (11, 1), "element": "water", "ruler": "Mars"},
    {"key": "sagittarius","name": "Sagittarius","mid": (12, 1), "element": "fire",  "ruler": "Jupiter"},
    {"key": "capricorn",  "name": "Capricorn",  "mid": (1, 1),  "element": "earth", "ruler": "Saturn"},
    {"key": "aquarius",   "name": "Aquarius",   "mid": (2, 1),  "element": "air",   "ruler": "Saturn"},
    {"key": "pisces",     "name": "Pisces",     "mid": (3, 1),  "element": "water", "ruler": "Jupiter"},
]

_ELEMENT_RU = {"fire": "Огонь", "earth": "Земля", "air": "Воздух", "water": "Вода"}

PLANET_EMOJI = {
    "Sun": "☀️", "Moon": "🌙", "Mercury": "💬", "Venus": "💐", "Mars": "🔥",
    "Jupiter": "🍀", "Saturn": "⏳", "Uranus": "🌪", "Neptune": "🌊", "Pluto": "🪐",
}
_PLANETS_WHITELIST = set(PLANET_EMOJI)
_PLANET_FALLBACK_RU = {
    "True_Node": "Лунный узел", "North_Lunar_Node": "Лунный узел",
    "Mean_Node": "Лунный узел", "South_Lunar_Node": "Южный узел",
}

ASPECT_GLYPH = {
    "conjunction": "☌", "sextile": "✶", "trine": "△", "square": "□", "opposition": "☍",
}

# Порог допуска орба по скорости планеты (медиа-практика: быстрое — узко)
ORB_LIMITS = {
    "Moon": 3.0,
    "Mercury": 4.0, "Venus": 4.0, "Mars": 4.0,
    "Sun": 5.0,
    "Jupiter": 6.0, "Saturn": 6.0, "Uranus": 6.0, "Neptune": 6.0, "Pluto": 6.0,
}
DEFAULT_ORB_LIMIT = 4.0

# Три полки орба: формулировки и пометка «точный аспект / фон дня»
TIER_EXACT = 1.0   # до 1° — аспект в точке
TIER_SOFT = 3.0    # до 3° — фон дня; дальше — отдалённый фон (до лимита планеты)
TIER_PHRASE = {
    1: "аспект в точке — работает именно сегодня",
    2: "фон дня — влияние мягкое, без резких событий",
    3: "отдалённый фон — влияние едва уловимое",
}
TIER_MARK = {1: "⚡", 2: "🌫", 3: "🌫"}

# Приоритет планет: 0 — правитель знака, 1 — личные, 2 — социальные/высшие, 3 — Луна
_PRIORITY_FAST = {"Mercury", "Venus", "Mars"}
_PRIORITY_SOCIAL = {"Sun", "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto"}


def _planet_priority(planet: str, sign_key: str) -> int:
    if planet == _SIGN_BY_KEY[sign_key]["ruler"]:
        return 0
    if planet in _PRIORITY_FAST:
        return 1
    if planet in _PRIORITY_SOCIAL:
        return 2
    return 3  # Moon и всё прочее


_SIGN_BY_KEY = {s["key"]: s for s in _SIGNS}
_SIGN_BY_NAME = {s["name"]: s for s in _SIGNS}

# ----------------------------------------------------------------------------
# Словари трактовок: планета → аспект → текст ИЛИ {стихия: текст}
# Правки стиля — сюда (и в SIGN_TIPS ниже).
# ----------------------------------------------------------------------------

INTERPRETATIONS: dict[str, dict[str, object]] = {
    "Sun": {
        "conjunction": "день в вашем ритме — уверенность прибавляется",
        "sextile": "лёгкая поддержка от жизни: дела идут с меньшим трением",
        "trine": "гармоничный день — время для шагов, которые давно откладывали",
        "square": "день проверяет самооценку — не сравнивайте себя с другими",
        "opposition": "кто-то требует внимания — держите баланс между своим и чужим",
    },
    "Moon": {
        "conjunction": {
            "fire": "чувства яркие и быстрые — направьте импульс в дело",
            "earth": "тянёт к теплу и простым радостям — позвольте себе паузу",
            "air": "хочется поговорить и поделиться — звонок другу сейчас к месту",
            "water": "чувствительность обострена — доверяйте чутью",
        },
        "sextile": {
            "fire": "лёгкий эмоциональный подъём — делитесь настроением",
            "earth": "спокойный фон — приятные мелочи радуют",
            "air": "лёгкость в общении — разговоры складываются сами",
            "water": "мягкая волна настроения — день для души",
        },
        "trine": {
            "fire": "внутренний огонь ровный — уверенность в настроении",
            "earth": "ощущение опоры — дела по дому и работе идут гладко",
            "air": "мысли и чувства в ладу — легко договориться",
            "water": "эмоциональная глубина в плюс — понимание без слов",
        },
        "square": {
            "fire": "раздражение вспыхивает быстро — не поджигайте других",
            "earth": "быт и обязательства давят — сделайте паузу",
            "air": "болтовня на нервах — берегите слух и нервы",
            "water": "чувства на взводе — не принимайте решений на эмоциях",
        },
        "opposition": {
            "fire": "чьи-то эмоции задевают — не отвечайте зеркально",
            "earth": "требования к вам растут — учитесь говорить «нет»",
            "air": "спор настроений — выслушайте, но решайте сами",
            "water": "эмоциональные качели — к вечеру качнёт в другую сторону",
        },
    },
    "Mercury": {
        "conjunction": {
            "fire": "слова летят быстрее мыслей — перечитывайте перед отправкой",
            "earth": "день для бумаг, цифр и договорённостей",
            "air": "идеи сыплются одна за другой — записывайте",
            "water": "решения принимайте сердцем — логика сегодня уступает чутью",
        },
        "sextile": {
            "fire": "отличный момент начать переговоры или обучение",
            "earth": "удобный день для писем, отчётов и планирования",
            "air": "легко находите общий язык с кем угодно",
            "water": "доверяйте первому впечатлению о людях",
        },
        "trine": {
            "fire": "ваше слово сегодня весит много — говорите",
            "earth": "документы и расчёты складываются без сопротивления",
            "air": "обмен идеями приносит пользу — не держите их в себе",
            "water": "чуткий разговор способен решить старый вопрос",
        },
        "square": {
            "fire": "не спорьте на эмоциях — выиграет тот, кто молчит",
            "earth": "перепроверяйте цифры — легко ошибиться в мелочи",
            "air": "сплетни и пересуды — не ваш жанр сегодня",
            "water": "слова обидчивы — выбирайте мягкие формулировки",
        },
        "opposition": {
            "fire": "чужое мнение давит — не доказывайте в лоб",
            "earth": "бюрократия застревает — дублируйте важное письменно",
            "air": "информационный шум — фильтруйте источники",
            "water": "недосказанность копится — задавайте вопросы прямо",
        },
    },
    "Venus": {
        "conjunction": {
            "fire": "обаяние на подъёме — люди тянутся к вам",
            "earth": "порадуйте себя чем-то приятным и осязаемым",
            "air": "хороший день для знакомств и лёгкого общения",
            "water": "романтический фон — близким нужно ваше тепло",
        },
        "sextile": {
            "fire": "комплименты и симпатии — взаимность возможна",
            "earth": "небольшое удовольствие по карману и по душе",
            "air": "приятный разговор снимет половину напряжения",
            "water": "нежность в воздухе — проявляйте заботу",
        },
        "trine": {
            "fire": "гармония с людьми — день для встреч и творчества",
            "earth": "красота в порядке: наведите уют — и настроение вырастет",
            "air": "договорённости идут легко — соглашайтесь без опасений",
            "water": "чувства раскрываются — скажите близким о важном",
        },
        "square": {
            "fire": "страсть рвётся в бой — не превращайте её в спор",
            "earth": "хочется потратить — проверьте, нужно ли это вам",
            "air": "ревность к чужому мнению — оставьте её на потом",
            "water": "обиды раздуваются из мелочей — спросите прямо",
        },
        "opposition": {
            "fire": "тяга и сопротивление одновременно — дайте себе время",
            "earth": "баланс между «хочу» и «надо» найдётся к середине дня",
            "air": "чьи-то вкусы навязываются — ваш вкус не хуже",
            "water": "эмоциональные ожидания от других — снизьте градус",
        },
    },
    "Mars": {
        "conjunction": {
            "fire": "энергия бьёт ключом — беритесь за самое смелое",
            "earth": "работа спорится — разгребите накопленное",
            "air": "жажда движения — смените обстановку",
            "water": "энергия идёт вспышками — не форсируйте",
        },
        "sextile": "хороший момент начать то, что требует напора",
        "trine": "сила на вашей стороне — двигайтесь по плану",
        "square": "раздражение ищет выхода — спорт лучше ссоры",
        "opposition": "чужая активность давит — не принимайте вызов на слабо",
    },
    "Jupiter": {
        "conjunction": "расширяются возможности — примите предложение, если оно есть",
        "sextile": "удача прячется в мелочах — замечайте шансы",
        "trine": "рост и удача — день для амбициозных шагов",
        "square": "не обещайте лишнего — аппетиты сегодня больше возможностей",
        "opposition": "чужие планы просят ваших ресурсов — считайте",
    },
    "Saturn": {
        "conjunction": "день ответственности — сделайте то, что откладывали",
        "sextile": "старые навыки выручат — опирайтесь на опыт",
        "trine": "порядок и структура — наведите систему в делах",
        "square": "препятствия учат — не форсируйте там, где надо подождать",
        "opposition": "проверка обязательств — держите слово",
    },
    "Uranus": {
        "conjunction": "свежий ветер перемен — не цепляйтесь за старый план",
        "sextile": "оригинальное решение сработает лучше проверенного",
        "trine": "нестандартный ход приведёт к цели быстрее",
        "square": "сюрпризы выбивают из колеи — оставьте запас времени",
        "opposition": "чьи-то внезапности мешают — гибкость важнее упорства",
    },
    "Neptune": {
        "conjunction": "интуиция сильнее логики — но проверяйте факты",
        "sextile": "вдохновение рядом — день для творчества",
        "trine": "мечта обретает форму — действуйте мягко",
        "square": "туман в деталях — не верьте обещаниям на слово",
        "opposition": "иллюзии просятся в союзники — сверяйтесь с реальностью",
    },
    "Pluto": {
        "conjunction": "глубинные перемены — день для решительных шагов",
        "sextile": "внутренняя сила растёт — вы справитесь с большим",
        "trine": "трансформация идёт легко — отпустите старое",
        "square": "не пытайтесь контролировать всё — сопротивление дорого",
        "opposition": "чьё-то давление оголяет правду — не бойтесь её увидеть",
    },
}

# Запасные трактовки для планет без своего словаря
DEFAULT_BY_ASPECT = {
    "conjunction": "что-то новое входит в вашу жизнь — наблюдайте",
    "sextile": "мягкая поддержка — используйте её для мелких дел",
    "trine": "гладкий фон — дела идут своим чередом",
    "square": "напряжение требует внимания — не теряйте головы",
    "opposition": "противоречие просит разрешения — ищите баланс",
}

# Совет дня по знаку: три совета, ротация по дню года (слой уникальности №3)
SIGN_TIPS: dict[str, list[str]] = {
    "aries": [
        "Начните день с главного дела — энергия пик ещё до обеда.",
        "Не перегибайте в споре: победа в словах не всегда выигрыш.",
        "Спорт или быстрая прогулка вернут вам ясность.",
    ],
    "taurus": [
        "Медленный, но верный шаг сегодня надёжнее рывка.",
        "Порадуйте тело: вкусная еда или тёплый душ снимут напряжение.",
        "Не тратьте на импульсивную покупку то, что планировали отложить.",
    ],
    "gemini": [
        "Разбейте день на короткие отрезки — так успеете больше.",
        "Проверьте сообщения дважды: легко отправить не туда.",
        "Свежая информация придёт из разговора — слушайте внимательно.",
    ],
    "cancer": [
        "Уделите время дому — даже 15 минут порядка изменят настроение.",
        "Не берите чужое на себя: сочувствие — не обязательство.",
        "Вечером тепло и тишина вернут силы.",
    ],
    "leo": [
        "Покажите результат, а не планы — сегодня это убедительнее.",
        "Похвалите кого-то рядом: щедрость вернётся сторицей.",
        "Не пытайтесь быть везде — выберите одну сцену.",
    ],
    "virgo": [
        "Составьте список — ясность сегодня стоит больше скорости.",
        "Доверьте мелочь кому-то: контроль над всем измотает.",
        "Позаботьтесь о себе в мелочах: сон, вода, еда.",
    ],
    "libra": [
        "Примите решение, которое откладывали — сегодня есть опора.",
        "Красивая деталь изменит день: цветы, музыка, аккуратный стол.",
        "Не взвешивайте до бесконечности — половина вариантов равноценна.",
    ],
    "scorpio": [
        "Не копите: скажите важное спокойно и прямо.",
        "Долгая задача станет легче, если начать с самого сложного.",
        "Доверяйте чутью о людях — оно сегодня точнее аргументов.",
    ],
    "sagittarius": [
        "Задайте себе вопрос «зачем?» — ответ упростит день.",
        "Дальняя поездка или планирование путешествия удаются.",
        "Не читайте нотаций — сегодня это никому не нужно.",
    ],
    "capricorn": [
        "Работа выручит: делайте по списку, шаг за шагом.",
        "Просите о помощи без оправданий — это нормально.",
        "Оцените бюджет на месяц — цифры сегодня честные.",
    ],
    "aquarius": [
        "Нестандартный подход сработает лучше проверенного.",
        "Побудьте среди людей, но не в центре внимания.",
        "Идея, пришедшая утром, стоит записи — не потеряйте её.",
    ],
    "pisces": [
        "Доверяйте снам и первым впечатлениям.",
        "Творчество важнее продуктивности — разрешите себе помечтать.",
        "Оградите день от лишних обязательств — выберите одно главное.",
    ],
}

# Запасной «тихий» текст для дней без сильных аспектов (детерминированный)
NEUTRAL_TEXTS = [
    "Спокойный фон: день подходит для рутины и мелких дел без авантюр.",
    "Небо не подкидывает резких поворотов — хорошая пауза между событиями.",
    "Транзиты деликатны: прислушайтесь к себе, а не к суете вокруг.",
    "День без ярких акцентов — используйте его для отдыха и порядка в делах.",
]

# ПРИМЕЧАНИЕ: по правилу проекта словари дат переводятся в ru_labels.MISC_RU;
# здесь оставлены как временные (внутренние), тексты зависят от них напрямую.
WEEKDAYS_RU = ["понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье"]
MONTHS_GEN = ["января", "февраля", "марта", "апреля", "мая", "июня",
              "июля", "августа", "сентября", "октября", "ноября", "декабря"]

# ----------------------------------------------------------------------------
# Вспомогательные функции
# ----------------------------------------------------------------------------


def _abs_pos(obj, key: str) -> float | None:
    """Достаёт abs_pos у планеты или стороны аспекта, не завися от версии API."""
    val = getattr(obj, key, None)
    if val is None and isinstance(obj, dict):
        val = obj.get(key)
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _planet_name_ru(planet: str) -> str:
    translated = ru(planet)
    if translated != planet:
        return translated
    return _PLANET_FALLBACK_RU.get(planet, planet)


def _orb_tier(orbit: float) -> int:
    if orbit <= TIER_EXACT:
        return 1
    if orbit <= TIER_SOFT:
        return 2
    return 3


def _orb_str(orbit: float) -> str:
    return f"{orbit:.1f}".replace(".", ",")


def _interp(planet: str, aspect: str, element: str) -> str:
    by_aspect = INTERPRETATIONS.get(planet) or {}
    val = by_aspect.get(aspect)
    if val is None:
        val = DEFAULT_BY_ASPECT.get(aspect, "день без ярких акцентов")
    if isinstance(val, dict):
        return val.get(element) or next(iter(val.values()))
    return str(val)


def _moon_phase(elongation: float) -> tuple[str, bool]:
    """(имя фазы, растущая?) по элонгации Луна−Солнце в градусах."""
    e = elongation % 360.0
    if e < 22.5 or e >= 337.5:
        return "новолуние", True
    if e < 67.5:
        return "молодая Луна", True
    if e < 112.5:
        return "первая четверть", True
    if e < 157.5:
        return "прибывающая Луна", True
    if e < 202.5:
        return "полнолуние", False
    if e < 247.5:
        return "рассыпающаяся Луна", False
    if e < 292.5:
        return "последняя четверть", False
    return "старая Луна", False


def _lunar_day(elongation: float) -> int:
    """Номер лунного дня: каждые 12° элонгации Луны от Солнца — новый день."""
    return int((elongation % 360.0) // 12) + 1


def _phase_text(phase: str, waxing: bool) -> str:
    if phase in ("новолуние", "полнолуние", "первая четверть", "последняя четверть"):
        return phase
    return "растущая Луна" if waxing else "убывающая Луна"


def _header_text(data: dict) -> str:
    d = data.get("date") or data.get("day")
    if isinstance(d, str):
        d = date.fromisoformat(d)
    moon_line = data.get("moon_line")
    if not moon_line and data.get("moon"):
        m = data["moon"]
        moon_line = f"🌙 Луна в {m['sign_ru']}, {m['phase_text']}"
        if m.get("lunar_day_text"):
            moon_line += f", {m['lunar_day_text']}"
    header = (
        f"🌅 Общий прогноз на {WEEKDAYS_RU[d.weekday()]}, {d.day} {MONTHS_GEN[d.month - 1]}\n"
        f"{moon_line}"
    )
    return header


def _cta_text() -> str:
    url = os.environ.get("DAILY_CTA_URL", "").strip()
    if not url:
        return ""
    return f"✨ Личный разбор: {url}"


# ----------------------------------------------------------------------------
# Ядро: сборка прогноза на день
# ----------------------------------------------------------------------------


def _template_subject(sign: dict):
    mid_month, mid_day = sign["mid"]
    return AstrologicalSubjectFactory.from_birth_data(
        name=f"Template {sign['name']}",
        year=2024,  # любой год: важна только долгота Солнца в знаке
        month=mid_month,
        day=mid_day,
        hour=12,
        minute=0,
        lng=HOME_LNG,
        lat=HOME_LAT,
        tz_str=HOME_TZ,
        city="Москва",
        nation="RU",
        online=False,
    )


def _collect_aspects(natal, data_points, sun_lon: float) -> list[dict]:
    """Собирает аспекты транзитов к шаблонному Солнцу, дедуп по (планета, аспект)."""
    best: dict[tuple[str, str], dict] = {}
    for moment in _safe_transits(natal, data_points):
        for a in (getattr(moment, "aspects", None) or []):
            p1_name = getattr(a, "p1_name", None)
            p2_name = getattr(a, "p2_name", None)
            p1_lon = _abs_pos(a, "p1_abs_pos")
            p2_lon = _abs_pos(a, "p2_abs_pos")
            aspect = getattr(a, "aspect", None)
            orbit = getattr(a, "orbit", None)
            if aspect not in ASPECT_GLYPH or orbit is None:
                continue

            # Ориентация по абсолютной долготе: чья сторона совпадает с
            # шаблонным Солнцем — та натальная (каприз версий kerykeion учтён)
            natal_idx = None
            for idx, (name, lon) in enumerate(((p1_name, p1_lon), (p2_name, p2_lon)), start=1):
                if name == "Sun" and (lon is None or abs(lon - sun_lon) < 0.75):
                    natal_idx = idx
                    break
            if natal_idx is None:
                continue  # аспект не к Солнцу шаблона
            transit_name = p2_name if natal_idx == 1 else p1_name
            if transit_name == "Sun":
                transit_name = "Sun"  # транзитное Солнце к Солнцу знака
            if transit_name not in _PLANETS_WHITELIST:
                continue

            orbit = float(orbit)
            limit = ORB_LIMITS.get(transit_name, DEFAULT_ORB_LIMIT)
            if orbit > limit:
                continue  # отсечение по орбу (порог по скорости планеты)

            key = (transit_name, aspect)
            if key not in best or orbit < best[key]["orbit"]:
                best[key] = {"planet": transit_name, "aspect": aspect, "orbit": orbit}
    return list(best.values())


def _safe_transits(natal, data_points):
    """Прогон TransitsTimeRangeFactory; ошибки отдельных прогонов не роняют день."""
    try:
        factory = TransitsTimeRangeFactory(natal, data_points)
        moments = factory.get_transit_moments()
        return getattr(moments, "transits", []) or []
    except Exception as exc:  # noqa: BLE001 — дневной прогноз не должен падать
        print(f"[daily_forecast_all] Предупреждение: транзиты не собраны: {exc}")
        return []


def _ephemeris_points(day: date) -> list:
    start = datetime(day.year, day.month, day.day, tzinfo=MSK)
    end = start + timedelta(hours=24)
    kwargs = dict(step_type="hours", step=4, lat=HOME_LAT, lng=HOME_LNG, tz_str=HOME_TZ)
    try:
        factory = EphemerisDataFactory(start, end, **kwargs)
        return factory.get_ephemeris_data_as_astrological_subjects()
    except Exception:
        # запасной путь: UTC-полночь, если версия фабрики не приняла кастомную зону
        start_utc = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
        factory = EphemerisDataFactory(start_utc, start_utc + timedelta(hours=24), **kwargs)
        return factory.get_ephemeris_data_as_astrological_subjects()


def _sign_block(sign: dict, aspects: list[dict], day: date) -> dict:
    """Собирает блок одного знака: линии канала, полный текст, итог."""
    name_ru, emoji = sign_ru(sign["name"])[:2]
    element = sign["element"]

    selected: list[dict] = []
    moon_used = 0
    for a in sorted(aspects, key=lambda x: (_planet_priority(x["planet"], sign["key"]), x["orbit"])):
        if a["planet"] == "Moon" and moon_used >= 1:
            continue
        selected.append(a)
        if a["planet"] == "Moon":
            moon_used += 1
        if len(selected) >= 2:
            break

    tier_counts = {1: 0, 2: 0, 3: 0}
    lines: list[str] = []
    for a in selected:
        tier = _orb_tier(a["orbit"])
        tier_counts[tier] += 1
        interp = _interp(a["planet"], a["aspect"], element)
        ruler_note = "Ваш покровитель активен: " if a["planet"] == sign["ruler"] else ""
        line = (
            f"• {TIER_MARK[tier]} {PLANET_EMOJI[a['planet']]} {_planet_name_ru(a['planet'])} "
            f"{ASPECT_GLYPH[a['aspect']]} ваше Солнце (орб {_orb_str(a['orbit'])}°) — "
            f"{ruler_note}{interp}; {TIER_PHRASE[tier]}"
        )
        lines.append(line)

    if selected:
        summary = (
            f"Итог: {tier_counts[1]} точн. аспект(ов), "
            f"{tier_counts[2] + tier_counts[3]} фон дня."
        )
        text = "\n".join(lines) + f"\n{summary}"
    else:
        idx = (day.toordinal() + _SIGNS.index(next(
            s for s in _SIGNS if s["key"] == sign["key"]))) % len(NEUTRAL_TEXTS)
        neutral = NEUTRAL_TEXTS[idx]
        text = f"• {neutral}\nИтог: без точных аспектов — фон спокойный."
        lines = [f"• {neutral}"]

    tip = SIGN_TIPS[sign["key"]][day.timetuple().tm_yday % len(SIGN_TIPS[sign["key"]])]
    full_text = f"{emoji} {name_ru} ({_ELEMENT_RU[element]})\n{text}\n💡 Совет дня: {tip}"

    return {
        "key": sign["key"],
        "name_ru": name_ru,
        "emoji": emoji,
        "text": full_text,
        "lines": lines,
        "neutral": NEUTRAL_TEXTS[0],
        "tier_counts": tier_counts,
    }


def build_daily_forecast(day: date | None = None, force: bool = False) -> dict:
    """Собирает (или берёт из кэша) прогноз на день по всем 12 знакам."""
    day = day or datetime.now(MSK).date()
    cache_file = CACHE_DIR / f"daily_{day.isoformat()}.json"
    if not force and cache_file.exists():
        try:
            cached = json.loads(cache_file.read_text(encoding="utf-8"))
            signs = cached.get("signs")
            moon = cached.get("moon") or {}
            # старый или неполный кэш (нет лунного дня / нет всех знаков) — пересчёт
            if (isinstance(signs, dict) and len(signs) >= 12
                    and all(isinstance(v, dict) and v.get("text") for v in signs.values())
                    and moon.get("lunar_day") is not None):
                return cached
        except (OSError, ValueError):
            pass  # битый кэш — пересчитываем

    data_points = _ephemeris_points(day)
    moon_sign_en, phase, waxing = "Aries", "новолуние", True
    _elong: float | None = None
    if data_points:
        first = data_points[0]
        moon_sign_en = getattr(getattr(first, "moon", None), "sign", None) or "Aries"
        sun_lon0 = _abs_pos(first, "sun_abs_pos") or _abs_pos(getattr(first, "sun", None), "abs_pos")
        moon_lon = _abs_pos(getattr(first, "moon", None), "abs_pos")
        if sun_lon0 is not None and moon_lon is not None:
            _elong = (moon_lon - sun_lon0) % 360.0
            phase, waxing = _moon_phase(_elong)
    lunar_day = _lunar_day(_elong) if _elong is not None else None
    _info = sign_ru(moon_sign_en)
    if isinstance(_info, dict):
        moon_sign_ru, moon_emoji = _info.get("ru", ""), _info.get("emoji", "")
    elif isinstance(_info, (tuple, list)):
        moon_sign_ru, moon_emoji = _info[0], (_info[1] if len(_info) > 1 else "")
    else:
        moon_sign_ru, moon_emoji = str(_info), ""

    moon = {
        "sign_en": moon_sign_en,
        "sign_ru": moon_sign_ru,
        "emoji": moon_emoji,
        "phase": phase,
        "waxing": waxing,
        "phase_text": _phase_text(phase, waxing),
        "lunar_day": lunar_day,
        "lunar_day_text": (f"{lunar_day}-й лунный день" if lunar_day else ""),
    }

    signs: dict[str, dict] = {}
    for sign in _SIGNS:
        natal = _template_subject(sign)
        sun_lon = _abs_pos(getattr(natal, "sun", None), "abs_pos")
        if sun_lon is None:
            sun_lon = getattr(natal, "sun", {}).get("abs_pos", 0.0) if isinstance(natal.sun, dict) else 0.0
        aspects = _collect_aspects(natal, data_points, sun_lon)
        signs[sign["key"]] = _sign_block(sign, aspects, day)

    moon_line = f"🌙 Луна в {moon_sign_ru}, {moon['phase_text']}"
    if moon["lunar_day_text"]:
        moon_line += f", {moon['lunar_day_text']}"
    data = {
        "date": day,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "moon": moon,
        "moon_line": moon_line,
        "signs": signs,
    }
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        payload = {**data, "date": day.isoformat()}
        cache_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:
        print(f"[daily_forecast_all] Кэш не записан: {exc}")
    return data


def _text_for_sign(data: dict, key: str) -> str:
    if key not in data["signs"]:
        raise KeyError(f"Неизвестный знак: {key}")
    return data["signs"][key]["text"]


def forecast_for_sign(key: str, day: date | None = None) -> str:
    """Текст прогноза одного знака — для пункта меню бота."""
    return _text_for_sign(build_daily_forecast(day), key)


def available_signs() -> list[tuple[str, str]]:
    """[(key, '♈ Овен'), ...] — готовый список для клавиатуры бота."""
    out = []
    for sign in _SIGNS:
        name_ru, emoji = sign_ru(sign["name"])[:2]
        out.append((sign["key"], f"{emoji} {name_ru}"))
    return out


def build_channel_post(limit: int = 3900, day: date | None = None, with_cta: bool = True) -> str:
    """Компактный пост для канала: 2 аспекта на знак → 1, если не влезает в лимит."""
    data = build_daily_forecast(day)
    header = _header_text(data)
    cta = _cta_text() if with_cta else ""

    for per_sign in (2, 1):
        parts = []
        for sign in _SIGNS:
            block = data["signs"][sign["key"]]
            title = f"{block['emoji']} {block['name_ru']}"
            if block["lines"]:
                parts.append(f"{title}\n" + "\n".join(block["lines"][:per_sign]))
            else:
                parts.append(f"{title}\n• {block['neutral']}")
        text = header + "\n\n" + "\n\n".join(parts)
        if cta:
            text += "\n\n" + cta
        if len(text) <= limit:
            return text
    return text[:limit]


def build_forecast_text(data: dict) -> str:
    parts = [_header_text(data)]
    for _name, entry in data["signs"].items():
        if isinstance(entry, str):
            text = entry
        elif isinstance(entry, dict):
            text = entry.get("text", "")
        else:
            text = ""
        if text:
            parts.append(text)
    cta = _cta_text()
    if cta:
        parts.append(cta)
    return "\n\n".join(parts)

def main() -> None:
    data = build_daily_forecast()
    print(build_forecast_text(data))
    print(f"\nЗнаков рассчитано: {len(data['signs'])} из 12; "
          f"кэш: {CACHE_DIR / ('daily_' + str(data['date']) + '.json')}")


if __name__ == "__main__":
    main()