"""Единая точка русификации астрологических терминов (проект natal-map-bot).

Любой текстовый генератор импортирует отсюда:
- ru("Sag") / ru("Sagittarius") -> "Стрелец" — слово из словаря или как было;
- sign_ru("Sag") -> ("Стрелец", "♐") — название знака и эмодзи;
- sign_prepositional("Taurus") -> "Тельце" — для конструкции «в Тельце»;
- russify_text(text) — перевод английского отчёта kerykeion (ReportGenerator)
  в русский + пересборка ASCII-таблиц: рамки рисуются заново по фактическим
  длинам русских клеток, поэтому таблицы не разъезжаются.

Если слова нет в словаре — оно остаётся как есть, ничего не падает.
Новый термин добавляется одной строкой в нужный словарь ниже.
"""

import re
import unicodedata

# ---------- планеты и точки карты ----------
PLANETS_RU = {
    "Sun": "Солнце", "Moon": "Луна", "Mercury": "Меркурий",
    "Venus": "Венера", "Mars": "Марс", "Jupiter": "Юпитер",
    "Saturn": "Сатурн", "Uranus": "Уран", "Neptune": "Нептун",
    "Pluto": "Плутон", "Chiron": "Хирон",
    "North Node": "Северный узел", "South Node": "Южный узел",
    "Mean Node": "Средний узел", "True Node": "Истинный узел",
    "Mean Lilith": "Средняя Лилит", "Lilith": "Лилит",
    "Part of Fortune": "Парс Фортуны", "Fortune": "Фортуна",
    "Ascendant": "Асцендент", "Medium Coeli": "Середина неба",
    "Descendant": "Десцендент", "Imum Coeli": "Основание неба",
    # варианты с подчёркиваниями (список активных точек);
    # пословная замена их не берёт (подчёркивание — «буква слова»),
    # поэтому они же продублированы во фразах ниже
    "True_North_Lunar_Node": "Северный узел",
    "Medium_Coeli": "Середина неба",
    "Mean_Lilith": "Средняя Лилит",
}

# ---------- знаки: (название, эмодзи, предложный падеж) ----------
# kerykeion пишет и полные имена (Sagittarius), и сокращения (Sag)
_SIGNS_FULL = {
    "Aries": ("Овен", "♈", "Овне"),
    "Taurus": ("Телец", "♉", "Тельце"),
    "Gemini": ("Близнецы", "♊", "Близнецах"),
    "Cancer": ("Рак", "♋", "Раке"),
    "Leo": ("Лев", "♌", "Льве"),
    "Virgo": ("Дева", "♍", "Деве"),
    "Libra": ("Весы", "♎", "Весах"),
    "Scorpio": ("Скорпион", "♏", "Скорпионе"),
    "Sagittarius": ("Стрелец", "♐", "Стрельце"),
    "Capricorn": ("Козерог", "♑", "Козероге"),
    "Aquarius": ("Водолей", "♒", "Водолее"),
    "Pisces": ("Рыбы", "♓", "Рыбах"),
}
SIGNS_RU = {}
for _full, _t in _SIGNS_FULL.items():
    SIGNS_RU[_full] = _t
    SIGNS_RU[_full[:3]] = _t   # Ari, Tau, Gem, Can, Leo, Vir, Lib, Sco, Sag, Cap, Aqu, Pis

# ---------- аспекты (регистр обоих: таблица настроек пишет со строчной) ----------
ASPECTS_RU = {
    "Conjunction": "Соединение", "conjunction": "Соединение",
    "Opposition": "Оппозиция", "opposition": "Оппозиция",
    "Trine": "Трин", "trine": "Трин",
    "Square": "Квадрат", "square": "Квадрат",
    "Sextile": "Секстиль", "sextile": "Секстиль",
    "Quincunx": "Квиконс", "Inconjunct": "Инконъюнкция",
    "SemiSextile": "Полусекстиль", "Semisquare": "Полуквадрат",
    "Sesquiquadrate": "Полутораквадрат",
    "Quintile": "Квинтиль", "Biquintile": "Биквинтиль",
}

# ---------- дома: порядковые слова (First House -> 1-й Дом) ----------
ORDINALS_RU = {
    "First": "1-й", "Second": "2-й", "Third": "3-й", "Fourth": "4-й",
    "Fifth": "5-й", "Sixth": "6-й", "Seventh": "7-й", "Eighth": "8-й",
    "Ninth": "9-й", "Tenth": "10-й", "Eleventh": "11-й", "Twelfth": "12-й",
}

# ---------- дни недели ----------
WEEKDAYS_RU = {
    "Monday": "Понедельник", "Tuesday": "Вторник", "Wednesday": "Среда",
    "Thursday": "Четверг", "Friday": "Пятница", "Saturday": "Суббота",
    "Sunday": "Воскресенье",
}

# ---------- прочие слова и метки отчёта ----------
MISC_RU = {
    # одиночные слова
    "Field": "Поле", "Value": "Значение", "Name": "Имя",
    "Date": "Дата", "Time": "Время", "City": "Город", "Nation": "Страна",
    "Latitude": "Широта", "Longitude": "Долгота", "Timezone": "Часовой пояс",
    "Day": "День", "Setting": "Настройка",
    "Diurnality": "Освещённость", "Nocturnal": "Ночной", "Diurnal": "Дневной",
    "Zodiac": "Зодиак", "System": "система", "Tropical": "Тропический",
    "Perspective": "Перспектива", "Apparent": "видимый", "Geocentric": "геоцентрический",
    "Julian": "Юлианский", "Settings": "Настройки",
    "Active": "Активные", "Points": "точки", "Count": "кол-во", "Point": "точка",
    "Sign": "Знак", "Position": "Положение", "Absolute": "Абсолютное",
    "Speed": "Скорость", "Motion": "Движение", "Movement": "Движение",
    "Decl": "Скл", "Ret": "Ретро",
    "Average": "средняя", "Slow": "медленная", "Fast": "быстрая",
    "Stationary": "стационарен",
    "Element": "Стихия", "Fire": "Огонь", "Earth": "Земля",
    "Air": "Воздух", "Water": "Вода", "Total": "Итого", "Percentage": "Доля",
    "Quality": "Качество", "Cardinal": "Кардинальные",
    "Fixed": "Фиксированные", "Mutable": "Мутабельные",
    "Angularities": "Угловые точки", "Angle": "Угол", "Distance": "Орб",
    "Separating": "Расходящийся", "Applying": "Сходящийся",
    "Lunar": "Лунная", "Phase": "фаза", "Information": "информация",
    "Aspect": "Аспект", "Aspects": "Аспекты", "Orb": "Орб",
    "House": "Дом", "Houses": "Дома",
    "Natal": "Натальная", "Celestial": "небесные", "Report": "Отчёт",
    "Birth": "Рождения", "Data": "данные",
    "in": "в", "of": "из",
    "Transit": "транзит",
    # многословные фразы — обрабатываются до слов, по длине (длинные первыми)
    "Natal Chart Report": "Натальная карта",
    "Natal Celestial Points": "Планеты и точки",
    "Natal Houses (Placidus)": "Дома (Плацидус)",
    "Natal Houses": "Дома",
    "Birth Data": "Данные рождения",
    "Houses System": "Система домов",
    "Zodiac Type": "Тип зодиака",
    "Perspective Type": "Тип перспективы",
    "Apparent Geocentric": "видимый геоцентрический",
    "Julian Day": "Юлианский день",
    "Active Points Count": "Активных точек",
    "Active Celestial Points": "Активные точки",
    "Active Point": "Точка",
    "Day of Week": "День недели",
    "ISO Local Datetime": "Локальное время ISO",
    "Date & Time": "Дата и время",
    "Time Zone": "Часовой пояс",
    "Point of Interest": "Точка внимания",
    "Element Distribution": "Распределение стихий",
    "Quality Distribution": "Распределение качеств",
    "Lunar Phase Information": "Информация о лунной фазе",
    "Lunar Phase": "Лунная фаза",
    "Phase Name": "Название фазы",
    "Sun-Moon Angle": "Угол Солнце-Луна",
    "Lunation Day": "День лунации",
    "True North Lunar Node": "Северный узел",
    "Medium Coeli": "Середина неба",
    "Imum Coeli": "Основание неба",
    "New Moon": "Новолуние", "Full Moon": "Полнолуние",
    "First Quarter": "Первая четверть", "Last Quarter": "Последняя четверть",
    "Waxing Crescent": "Растущий серп", "Waning Crescent": "Убывающий серп",
    "Waxing Gibbous": "Прибывающая Луна", "Waning Gibbous": "Убывающая Луна",
    "N/A": "—",
    "Decl.": "Скл.",
    "Ret.": "Ретро",
}

_PHRASES = {k: v for k, v in MISC_RU.items()
            if " " in k or "&" in k or "-" in k or "/" in k or "." in k}
_WORDS = {k.lower(): v for k, v in MISC_RU.items() if k not in _PHRASES}

# сводный словарь для пословной замены и ru():
# планеты, аспекты, дома, знаки, дни недели, прочие слова
_LOOKUP = {k.lower(): v for d in (PLANETS_RU, ASPECTS_RU, ORDINALS_RU, WEEKDAYS_RU)
           for k, v in d.items()}
_LOOKUP.update(_WORDS)
for _s, (_n, _e, _p) in SIGNS_RU.items():
    _LOOKUP[_s.lower()] = _n

# фразы заменяются по убыванию длины: «Last Quarter» раньше «Quarter»
_PHRASES_SORTED = sorted(_PHRASES.items(), key=lambda kv: len(kv[0]), reverse=True)

# «in <Знак>» -> «в <Знак в предложном падеже>»
_SIGN_ALT = "|".join(re.escape(s) for s in _SIGNS_FULL)
_IN_SIGN_RE = re.compile(rf"\b[IiNn]+\s+({_SIGN_ALT})\b")

# пословная замена: подчёркивание внутри «слова» — чтобы брать
# True_North_Lunar_Node и Medium_Coeli целиком
_WORD_RE = re.compile(r"\b[A-Za-z_]+\b")


# ---------- пересборка ASCII-таблиц ----------
# kerykeion рисует рамки по длине английских строк; после замены слов на
# русские длины клеток меняются, и таблица разъезжается. Здесь таблицы
# разбираются на клетки и рисуются заново уже по русскому тексту.

def _disp_len(s: str) -> int:
    """Видимая ширина строки в моноширинном терминале (эмодзи — 2 колонки)."""
    w = 0
    for ch in s:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            w += 2
        elif unicodedata.combining(ch):
            w += 0
        else:
            w += 1
    return w


def _is_table_line(s: str) -> bool:
    st = s.strip()
    return len(st) > 2 and st[0] in "+|" and st[-1] in "+|"


def _realign_block(lines: list) -> list:
    rows = []
    for ln in lines:
        s = ln.strip()
        if s.startswith("|") and s.endswith("|"):
            rows.append(("data", [c.strip() for c in s.split("|")[1:-1]]))
        else:
            inner = s[1:-1] if len(s) > 1 else s
            if inner.strip("+-"):
                # заголовок: всё до первого «-» (дальше идут рамки)
                rows.append(("title", [inner.split("-")[0].strip()]))
            else:
                rows.append(("sep", None))
    ncols = max((len(c) for k, c in rows if k == "data"), default=0)
    if ncols == 0:
        return lines
    widths = [0] * ncols
    for k, c in rows:
        if k == "data":
            for i in range(ncols):
                cell = c[i] if i < len(c) else ""
                widths[i] = max(widths[i], _disp_len(cell))
    for k, c in rows:
        if k == "title":   # заголовок таблицы вписываем в первую колонку
            widths[0] = max(widths[0], _disp_len(c[0]) - 1)
    out = []
    for k, c in rows:
        if k == "data":
            cells = list(c) + [""] * (ncols - len(c))
            parts = [" " + cell + " " * (widths[i] - _disp_len(cell)) + " "
                     for i, cell in enumerate(cells)]
            out.append("|" + "|".join(parts) + "|")
        elif k == "sep":
            out.append("+" + "+".join("-" * (w + 2) for w in widths) + "+")
        else:
            title = c[0]
            head = "+" + title + "-" * (widths[0] + 2 - _disp_len(title)) + "+"
            out.append(head + "".join("+" + "-" * (w + 2) for w in widths[1:]))
    return out


def realign_tables(text: str) -> str:
    """Находит ASCII-таблицы (строки на |…| и +…+) и перерисовывает их ровно."""
    out, block = [], []
    def flush():
        if block:
            out.extend(_realign_block(block))
            block.clear()
    for line in text.splitlines():
        if _is_table_line(line):
            block.append(line)
        else:
            flush()
            out.append(line)
    flush()
    return "\n".join(out)


# ---------- публичные функции ----------

def ru(term: str) -> str:
    """Русское имя термина или сам термин, если перевода нет."""
    return _LOOKUP.get(str(term).strip().lower(), term)


def sign_ru(term: str) -> tuple:
    """(название знака, эмодзи); неизвестный знак — как есть с •."""
    return SIGNS_RU.get(term, (term, "•"))


def sign_emoji(term: str) -> str:
    return SIGNS_RU.get(term, (term, "•"))[1]


def sign_prepositional(term: str) -> str:
    """Предложный падеж знака: Taurus -> «Тельце» (для «в Тельце»)."""
    return SIGNS_RU.get(term, (term, "•", term))[2]


def russify_text(text: str) -> str:
    """Перевод английского отчёта kerykeion в русский + ровные таблицы.

    Порядок важен:
    1) «in <Знак>» -> «в <Знак в предложном падеже>»;
    2) многословные фразы (длинные первыми) — «Sun-Moon Angle» целиком;
    3) одиночные слова и имена с подчёркиваниями по общему словарю;
    4) пересборка ASCII-таблиц — рамки выравниваются по русским клеткам.
    """
    text = _IN_SIGN_RE.sub(
        lambda m: f"в {sign_prepositional(m.group(1))}", text)

    for en, ru_s in _PHRASES_SORTED:
        text = re.sub(re.escape(en), ru_s, text, flags=re.IGNORECASE)

    text = _WORD_RE.sub(lambda m: _LOOKUP.get(m.group(0).lower(), m.group(0)), text)
    return realign_tables(text)


# обратная совместимость со старым импортом из natal_report
SIGN_RU = {s: (n, e) for s, (n, e, _p) in SIGNS_RU.items()}
