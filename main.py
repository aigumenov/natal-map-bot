import asyncio
import logging
import os
import time
from pathlib import Path
import httpx
from sqlalchemy import select
from adapters.max.polling import MaxPollingClient
from core.db.engine import SessionFactory
from core.db.models import Consent, User
from core.limits import quota_status, register_generation
from core.stats import track, daily_report
from scripts.natal_report import (
    parse_birth_date, parse_birth_time, parse_city,
    geocode_city, build_natal_report,
)
from scripts.svg import generate_natal_chart_svg
from scripts.svg_to_png import convert_svg_to_png
from scripts.current_time_report import parse_moment, generate_report_text
from scripts.synastry_report import parse_name, build_synastry_report
from scripts.transit_report import build_transit_report
from scripts.daily_forecast_all import available_signs, forecast_for_sign


logging.basicConfig(level=logging.INFO)
log = logging.getLogger("main")

CONSENT_VERSION = "1.0"

# ⚠️ ЗАМЕНИТЕ на реальные URL размещённых страниц
POLICY_URL = "https://aiastrobot.ru/policy"
PD_URL = "https://aiastrobot.ru/personal-data"

MAX_API_BASE = "https://platform-api2.max.ru"

_states: dict[int, dict] = {}   # чекбоксы согласия: {"pd": bool, "policy": bool, "ads": bool}
_flow: dict[int, dict] = {}     # пошаговый ввод данных рождения (FSM)


# ---------- каталог астрологических функций (пополняется одной строкой) ----------

ASTRO_FUNCTIONS = [
    ("natal", "🎆 Натальная карта"),
    ("natal_svg", "🗺 Натальная карта (изображение)"),
    ("daily", "⏱ Прогноз на сегодня"),
    ("sinastria", "💞 Синастрия"),
    ("transit", "🔮 Персональный прогноз"),
]


# ---------- клавиатуры ----------

HOME_ROW = [[{"type": "callback", "text": "🏠 В начало", "payload": "menu:home"}]]


def with_home(attachments: list | None) -> list:
    """Добавляет кнопку «В начало» к любой клавиатуре (или создаёт свою)."""
    if attachments:
        rows = attachments[0]["payload"]["buttons"]
        already = any(btn.get("payload") == "menu:home"
                      for row in rows for btn in row)
        if not already:
            rows = rows + HOME_ROW
    else:
        rows = HOME_ROW
    return [{"type": "inline_keyboard", "payload": {"buttons": rows}}]


async def reply(client: MaxPollingClient, user_id, text: str,
                attachments: list | None = None) -> None:
    """Единая точка отправки: каждый ответ бота получает кнопку «В начало»."""
    await client.send_message(user_id=user_id,
                              text=text,
                              attachments=with_home(attachments))


def consent_choice_keyboard() -> list:
    return [{
        "type": "inline_keyboard",
        "payload": {"buttons": [
            [{"type": "callback", "text": "💾 Храним информацию", "payload": "consent:store"}],
            [{"type": "callback", "text": "🕶 Остаемся анонимными", "payload": "consent:anon"}],
        ]},
    }]


def consent_screen_text() -> str:
    return ("Прежде чем продолжить, отметьте два обязательных пункта.\n\n"
            "Нажмите на пункт, чтобы поставить ✅ или снять ⬜ отметку.\n\n"
            "Ссылки на документы — кнопки ниже.")


def consent_keyboard_buttons(st: dict) -> list:
    def mark(v: bool) -> str:
        return "✅" if v else "⬜"
    return [
        [{"type": "callback",
          "text": f"{mark(st.get('pd', False))} Согласие на обработку персональных данных",
          "payload": "consent:toggle:pd"}],
        [{"type": "callback",
          "text": f"{mark(st.get('policy', False))} Политика обработки персональных данных",
          "payload": "consent:toggle:policy"}],
        [{"type": "callback",
          "text": f"{mark(st.get('ads', False))} Согласие на рекламные и информационные сообщения",
          "payload": "consent:toggle:ads"}],
        [{"type": "link", "text": "📄 Политика обработки ПДн", "url": POLICY_URL},
         {"type": "link", "text": "📑 Согласие на обработку ПДн", "url": PD_URL}],
        [{"type": "callback", "text": "Далее ▶️", "payload": "consent:next"}],
    ]


def consent_keyboard(st: dict) -> list:
    return [{"type": "inline_keyboard", "payload": {"buttons": consent_keyboard_buttons(st)}}]


# ---------- главное меню после выбора режима ----------

def functions_menu_text() -> str:
    return ("Я умею выполнять астрологические расчёты 🪐\n\n"
            "Сами расчёты — технические: положения планет, аспекты, стихии. "
            "Чтобы понять, что они значат именно для вас, рекомендуем платный "
            "разбор: искусственный интеллект объяснит результаты простым языком.\n\n"
            "Выберите раздел:")


def mode_menu_keyboard(registered: bool = True) -> list:
    buttons = [
        [{"type": "callback", "text": "🔮 Прогнозы", "payload": "func_menu:free"}],
        [{"type": "callback", "text": "🤝 Сотрудничество", "payload": "func_menu:paid"}],
        [{"type": "callback", "text": "ℹ️ О боте", "payload": "menu:help"}],
    ]
    if registered:
        buttons.append([{"type": "callback", "text": "🗑 Удалить мои данные",
                         "payload": "menu:delete"}])
    return [{"type": "inline_keyboard", "payload": {"buttons": buttons}}]


# ---------- меню астрологических функций (общее для free и paid) ----------

def astro_menu_text(mode: str) -> str:
    return ("🔮 Прогнозы\n\n"
            "Внутри: натальная карта текстом и изображением, прогноз на сегодня, "
            "синастрия и персональный прогноз.\n\n"
            "Бесплатная генерация каждой функции — раз в сутки.\n\n"
            "Выберите функцию:")


def astro_menu_keyboard(mode: str) -> list:
    buttons = [[{"type": "callback", "text": title,
                 "payload": f"func:{fid}:{mode}"}] for fid, title in ASTRO_FUNCTIONS]
    return [{"type": "inline_keyboard", "payload": {"buttons": buttons}}]


# ---------- прогноз на сегодня: выбор знака ----------

def daily_signs_text() -> str:
    return ("⏱ Прогноз на сегодня\n\n"
            "Общий прогноз для всех знаков зодиака. Выберите свой знак:")


def daily_signs_keyboard() -> list:
    buttons = [[{"type": "callback", "text": title,
                 "payload": f"daily_sign:{key}"}]
               for key, title in available_signs()]
    return [{"type": "inline_keyboard", "payload": {"buttons": buttons}}]


async def ai_analysis_stub(fid: str) -> str:
    return ("🤖 Разбор от ИИ (пока заглушка).\n\n"
            "Здесь появится понятное объяснение расчёта, подготовленное "
            "моделью по API.")


def cooperation_text() -> str:
    return ("🤝 Сотрудничество\n\n"
            "Бот может отдавать прогнозы на ежедневной основе — например, "
            "для вашего канала или сообщества.\n\n"
            "За переходы пользователей и покупки платных услуг предусмотрены "
            "партнёрские выплаты.\n\n"
            "Формат подойдёт блогерам и сообществам с большим количеством "
            "подписчиков. Подробности подключения — скоро.")


def about_text() -> str:
    return ("ℹ️ О боте\n\n"
            "Сервис выполняет астрологические расчёты на базе библиотеки "
            "Kerykeion: натальные карты, синастрия, транзиты и прогнозы.\n\n"
            "Сами расчёты — технические; интерпретация результатов через "
            "искусственный интеллект — в развитии.\n\n"
            "Проект распространяется по лицензии AGPL-3.0.")


def about_keyboard() -> list:
    return [{
        "type": "inline_keyboard",
        "payload": {"buttons": [
            [{"type": "link", "text": "⚖️ Лицензия AGPL-3.0",
              "url": "https://github.com/aigumenov/natal-map-bot/blob/main/LICENSE"}],
            [{"type": "link", "text": "📚 Библиотека Kerykeion",
              "url": "https://www.kerykeion.net/"}],
        ]},
    }]


def limit_text(fid: str, q: dict) -> str:
    title = dict(ASTRO_FUNCTIONS).get(fid, "Эта функция")
    return (f"{title}: бесплатная генерация доступна раз в сутки.\n\n"
            "Эта генерация уже была сегодня — лимит обновится завтра.\n\n"
            "💰 Хотите чаще? Подробный разбор будет доступен как платная "
            "услуга — оплата подключается (ЮKassa).")


def upsell_text(source: str, credits_left: int) -> str:
    if source == "credit":
        return (f"💰 Генерация выполнена по платному тарифу. "
                f"Осталось платных генераций: {credits_left}.")
    return ("💡 Хотите подробный разбор этого расчёта? Подробный разбор от ИИ — "
            "платная услуга. Оплата подключается (ЮKassa) — следите за новостями.")


# ---------- FSM: приём данных рождения для натальной карты ----------

NATAL_STEPS = {
    "date": ("🎆 Натальная карта — шаг 1/3.\n\n"
             "Напишите дату рождения в формате ДД.ММ.ГГГГ, например 25.11.1986.\n"
             "«Отмена» — выйти из построения карты."),
    "time": ("Шаг 2/3: время рождения в формате ЧЧ:ММ, например 06:10.\n\n"
             "Если время не знаете — напишите «не знаю» "
             "(расчёт пойдёт на 12:00, асцендент и дома могут быть неточными)."),
    "city": ("Шаг 3/3: напишите город рождения, например Ростов-на-Дону."),
}


def start_natal_flow(user_id, mode: str = "free") -> None:
    _flow[user_id] = {"fid": "natal", "mode": mode, "step": "date", "birth": {}}


async def process_natal_input(client: MaxPollingClient, user_id, full_name: str,
                              text: str, flow: dict) -> None:
    low = text.strip().lower()
    if low in ("отмена", "/отмена", "cancel"):
        _flow.pop(user_id, None)
        await send_home(client, user_id, full_name)
        return

    step = flow["step"]
    b = flow["birth"]

    if step == "date":
        parsed = parse_birth_date(text)
        if isinstance(parsed, str):  # текст ошибки
            await reply(client, user_id, parsed)
            return
        b.update(year=parsed[0], month=parsed[1], day=parsed[2])
        flow["step"] = "time"
        await reply(client, user_id, NATAL_STEPS["time"])

    elif step == "time":
        parsed = parse_birth_time(text)
        if isinstance(parsed, str):
            await reply(client, user_id, parsed)
            return
        b.update(hour=parsed[0], minute=parsed[1], unknown_time=parsed[2])
        flow["step"] = "city"
        await reply(client, user_id, NATAL_STEPS["city"])

    elif step == "city":
        city = parse_city(text)
        if city is None:
            await reply(client, user_id,
                        "Напишите название города 🏙 буквами, например Ростов-на-Дону.")
            return
        await reply(client, user_id, "Ищу город и строю карту… ⏳")
        try:
            geo = await geocode_city(city)
        except RuntimeError:
            log.exception("нет timezonefinder")
            await reply(client, user_id,
                        "Не хватает пакета для определения часового пояса. "
                        "Установите его: pip install timezonefinder")
            return
        if geo is None:
            await reply(client, user_id,
                        f"Город «{city}» не нашла 🏙 Проверьте название "
                        "(можно с областью, например «Таганрог, Россия»).")
            return
        try:
            summary, report_text = await build_natal_report(full_name, b, city, geo)
        except Exception:
            log.exception("kerykeion: не удалось построить карту")
            await reply(client, user_id,
                        "Не удалось построить карту по этим данным 🛠 "
                        "Проверьте дату и город, напишите «Отмена» и попробуйте заново.")
            return
        _flow.pop(user_id, None)
        await reply(client, user_id, summary)
        if len(report_text) <= 3500:
            await reply(client, user_id, f"📄 Полный отчёт:\n\n{report_text}")
        else:
            await reply(client, user_id,
                        f"📄 Полный отчёт (обрезан):\n\n{report_text[:3300]}…")
        await track("free_func", user_id)
        source, credits_left = await register_generation(user_id, "natal")
        await reply(client, user_id, upsell_text(source, credits_left))


# ---------- FSM: натальная карта (изображение SVG) ----------

SVG_STEPS = {
    "date": ("🗺 Натальная карта (изображение) — шаг 1/3.\n\n"
             "Напишите дату рождения в формате ДД.ММ.ГГГГ, например 25.11.1986.\n"
             "«Отмена» — выйти из построения карты."),
    "time": ("Шаг 2/3: время рождения в формате ЧЧ:ММ, например 06:10.\n\n"
             "Если время не знаете — напишите «не знаю» "
             "(карта будет посчитана на 12:00, асцендент и дома могут быть неточными)."),
    "city": ("Шаг 3/3: напишите город рождения, например Ростов-на-Дону.\n"
             "«Отмена» — выйти из построения карты."),
}


def start_svg_flow(user_id, mode: str = "free") -> None:
    _flow[user_id] = {"fid": "natal_svg", "mode": mode, "step": "date", "birth": {}}


# ---------- отправка файлов в MAX ----------

def _bot_token(client: MaxPollingClient) -> str | None:
    """Токен бота: тот же settings, что использует polling.py."""
    try:
        from adapters.max import polling
        token = getattr(getattr(polling, "settings", None),
                        "max_bot_token", None)
        if isinstance(token, str) and token.strip():
            return token.strip()
    except Exception:
        log.exception("не удалось достать токен из adapters.max.polling")

    # запасной путь — переменные окружения
    return os.getenv("MAX_BOT_TOKEN") or os.getenv("BOT_TOKEN")

async def upload_file_to_max(client: MaxPollingClient, path: Path,
                             media_type: str = "file") -> str | None:
    """POST /uploads → заливаем файл → токен вложения из ответа загрузки.

    Первый ответ содержит только url загрузки; token приходит в ответе
    на саму заливку файла. Для картинок токен лежит в photos.0.token.
    Использую httpx-клиент polling'а (client._client): у него настроен
    verify=CA_BUNDLE и заголовок Authorization.
    """
    token = _bot_token(client)
    if not token:
        log.error("Не нашла токен бота — файл не отправить")
        return None

    http = getattr(client, "_client", None)
    own = http is None
    if own:
        ca = Path("/etc/ssl/certs/ca-certificates.crt")
        log.warning("у клиента нет _client — создаю свой httpx-клиент с системным CA")
        http = httpx.AsyncClient(timeout=90,
                                 verify=str(ca) if ca.exists() else True)
    try:
        r = await http.post(f"{MAX_API_BASE}/uploads",
                            params={"type": media_type},
                            headers={"Authorization": token})
        r.raise_for_status()
        upload_url = r.json().get("url")
        if not upload_url:
            log.error("POST /uploads не вернул url: %s", r.text[:300])
            return None
        with open(path, "rb") as f:
            up = await http.post(upload_url,
                                 headers={"Authorization": token},
                                 files={"data": (path.name, f, "image/svg+xml")})
            up.raise_for_status()
        info = up.json()
        upload_token = info.get("token")
        if not upload_token and media_type == "image":
            # для картинок MAX возвращает {'photos': {'0': {'token': ...}}}
            photos = info.get("photos") or {}
            first = next(iter(photos.values()), None) if photos else None
            upload_token = (first or {}).get("token")
        if not upload_token:
            log.error("ответ загрузки без token: %s", str(info)[:300])
            return None
        return upload_token
    except Exception:
        log.exception("не удалось загрузить файл в MAX")
        return None
    finally:
        if own:
            await http.aclose()


def _attachment_for(media_type: str, token: str, filename: str) -> dict:
    if media_type == "image":
        return {"type": "image", "payload": {"token": token}}
    return {"type": "file", "payload": {"token": token}, "filename": filename}


async def send_file_to_max(client: MaxPollingClient, user_id, path: Path,
                           media_type: str = "file", note: str = "") -> bool:
    """Загружает файл в MAX и отправляет пользователю вложением."""
    upload_token = await upload_file_to_max(client, path, media_type=media_type)
    if upload_token is None:
        return False
    file_att = _attachment_for(media_type, upload_token, path.name)
    text = f"Ваш файл: {path.name}\n\n{note}".strip()
    for attempt in (1, 2):
        try:
            await client.send_message(user_id=user_id,
                                      text=text,
                                      attachments=[file_att] + with_home(None))
            return True
        except Exception:
            log.exception("не удалось отправить файл (попытка %s)", attempt)
            await asyncio.sleep(2)
    return False


async def process_svg_input(client: MaxPollingClient, user_id, full_name: str,
                            text: str, flow: dict) -> None:
    low = text.strip().lower()
    if low in ("отмена", "/отмена", "cancel"):
        _flow.pop(user_id, None)
        await send_home(client, user_id, full_name)
        return

    step = flow["step"]
    b = flow["birth"]

    if step == "date":
        parsed = parse_birth_date(text)
        if isinstance(parsed, str):  # текст ошибки
            await reply(client, user_id, parsed)
            return
        b.update(year=parsed[0], month=parsed[1], day=parsed[2])
        flow["step"] = "time"
        await reply(client, user_id, SVG_STEPS["time"])

    elif step == "time":
        parsed = parse_birth_time(text)
        if isinstance(parsed, str):
            await reply(client, user_id, parsed)
            return
        b.update(hour=parsed[0], minute=parsed[1], unknown_time=parsed[2])
        flow["step"] = "city"
        await reply(client, user_id, SVG_STEPS["city"])

    elif step == "city":
        city = parse_city(text)
        if city is None:
            await reply(client, user_id,
                        "Напишите название города 🏙 буквами, например Ростов-на-Дону.")
            return
        await reply(client, user_id, "Ищу город и рисую карту… ⏳")
        try:
            geo = await geocode_city(city)
        except RuntimeError:
            log.exception("нет timezonefinder")
            await reply(client, user_id,
                        "Не хватает пакета для определения часового пояса. "
                        "Установите его: pip install timezonefinder")
            return
        if geo is None:
            await reply(client, user_id,
                        f"Город «{city}» не нашла 🏙 Проверьте название "
                        "(можно с областью, например «Таганрог, Россия»).")
            return
        try:
            svg_path = await asyncio.to_thread(
                generate_natal_chart_svg, full_name, b, city, geo, user_id)
        except Exception:
            log.exception("svg: не удалось нарисовать карту")
            await reply(client, user_id,
                        "Не удалось нарисовать карту по этим данным 🛠 "
                        "Проверьте дату и город, напишите «Отмена» и попробуйте заново.")
            return
        _flow.pop(user_id, None)
        note = ("Время не указано — карта посчитана на 12:00, "
                "асцендент и дома могут быть неточными."
                if b.get("unknown_time") else "")

        sent = await send_file_to_max(client, user_id, svg_path,
                                      media_type="file",
                                      note=f"{note} (векторный формат)".strip())
        if not sent:
            await reply(client, user_id,
                        "Карта построена, но файл не удалось отправить 🛠 "
                        "Попробуйте ещё раз позже.")
            return

        # второе сообщение — PNG для просмотра на любом устройстве
        try:
            png_path = await asyncio.to_thread(convert_svg_to_png, svg_path)
        except Exception:
            log.exception("svg_to_png: не удалось конвертировать карту")
            await reply(client, user_id,
                        "PNG-версию сделать не удалось 🛠 SVG уже у вас — "
                        "откройте его в браузере.")
            return
        if await send_file_to_max(client, user_id, png_path,
                                  media_type="image",
                                  note=" PNG — открывается как обычное фото"):
            await track("chart_generated", user_id)
            source, credits_left = await register_generation(user_id, "natal_svg")
            await reply(client, user_id, upsell_text(source, credits_left))


# ---------- FSM: прогноз на сейчас ----------

CT_STEPS = {
    "moment": ("⏱ Прогноз на сейчас — шаг 1/2.\n\n"
               "Для какого момента показать небо?\n"
               "Напишите «сейчас» — или дату и время в формате ДД.ММ.ГГГГ ЧЧ:ММ, "
               "например 21.03.2026 14:35.\n"
               "«Отмена» — выйти из расчёта."),
    "city": ("Шаг 2/2: напишите город, для которого считать, "
             "например Ростов-на-Дону.\n«Отмена» — выйти из расчёта."),
}


def start_current_time_flow(user_id, mode: str = "free") -> None:
    _flow[user_id] = {"fid": "current_time", "mode": mode,
                      "step": "moment", "when": None}


def _geo_keys(geo: dict) -> tuple[float, float, str]:
    """Достаёт (lat, lng, tz) из словаря geocode_city."""
    lat = geo.get("lat", geo.get("latitude"))
    lng = geo.get("lng", geo.get("lon", geo.get("longitude")))
    tz = geo.get("tz") or geo.get("timezone") or geo.get("tz_str")
    if lat is None or lng is None or not tz:
        raise ValueError(f"неожиданный формат geo-словаря: {list(geo.keys())}")
    return float(lat), float(lng), str(tz)


async def process_current_time_input(client: MaxPollingClient, user_id,
                                     full_name: str, text: str, flow: dict) -> None:
    low = text.strip().lower()
    if low in ("отмена", "/отмена", "cancel"):
        _flow.pop(user_id, None)
        await send_home(client, user_id, full_name)
        return

    step = flow["step"]

    if step == "moment":
        if low in ("сейчас", "now"):
            flow["when"] = None
        else:
            try:
                flow["when"] = parse_moment(text)
            except ValueError as err:
                await reply(client, user_id,
                            f"⚠ {err}\n\nФормат: ДД.ММ.ГГГГ ЧЧ:ММ, "
                            "например 21.03.2026 14:35. Или напишите «сейчас».")
                return
        flow["step"] = "city"
        await reply(client, user_id, CT_STEPS["city"])

    elif step == "city":
        city = parse_city(text)
        if city is None:
            await reply(client, user_id,
                        "Напишите название города 🏙 буквами, например Ростов-на-Дону.")
            return
        await reply(client, user_id, "Ищу город и считаю небо… ⏳")
        try:
            geo = await geocode_city(city)
        except RuntimeError:
            log.exception("нет timezonefinder")
            await reply(client, user_id,
                        "Не хватает пакета для определения часового пояса. "
                        "Установите его: pip install timezonefinder")
            return
        if geo is None:
            await reply(client, user_id,
                        f"Город «{city}» не нашла 🏙 Проверьте название "
                        "(можно с областью, например «Таганрог, Россия»).")
            return
        try:
            lat, lng, tz_str = _geo_keys(geo)
            report = await asyncio.to_thread(
                generate_report_text,
                when=flow["when"], city=city,
                lat=lat, lng=lng, tz_str=tz_str,
            )
        except Exception:
            log.exception("current_time_report: не удалось построить отчёт")
            await reply(client, user_id,
                        "Не удалось построить отчёт по этим данным 🛠 "
                        "Напишите «Отмена» и попробуйте заново.")
            return
        _flow.pop(user_id, None)
        if len(report) <= 3500:
            await reply(client, user_id, f"⏱ Прогноз на сейчас:\n\n{report}")
        else:
            await reply(client, user_id,
                        f"⏱ Прогноз на сейчас (обрезан):\n\n{report[:3300]}…")
        await track("free_func", user_id)
        source, credits_left = await register_generation(user_id, "current_time")
        await reply(client, user_id, upsell_text(source, credits_left))

SYNASTRY_STEPS = {
    "name1": ("💞 Синастрия — шаг 1/8.\n\n"
              "Напишите имя первого человека, например Анна.\n"
              "Имя появится в отчёте так, как вы его напишете.\n"
              "«Отмена» — выйти из построения синастрии."),
    "name2": ("Теперь данные второго человека. Шаг 5/8.\n\n"
              "Напишите имя второго человека."),
}

SYNASTRY_FIELDS = {
    "date": "Дата рождения {who} в формате ДД.ММ.ГГГГ, например 25.11.1986.",
    "time": ("Время рождения {who} в формате ЧЧ:ММ, например 06:10.\n\n"
             "Если время не знаете — напишите «не знаю» "
             "(расчёт пойдёт на 12:00, асцендент и дома могут быть неточными)."),
    "city": "Город рождения {who}, например Ростов-на-Дону.\n"
            "«Отмена» — выйти из построения синастрии.",
}


def start_synastry_flow(user_id, mode: str = "free") -> None:
    _flow[user_id] = {"fid": "sinastria", "mode": mode,
                      "step": "name1", "subjects": [{}, {}]}


async def process_synastry_input(client: MaxPollingClient, user_id,
                                 full_name: str, text: str, flow: dict) -> None:
    low = text.strip().lower()
    if low in ("отмена", "/отмена", "cancel"):
        _flow.pop(user_id, None)
        await send_home(client, user_id, full_name)
        return

    step = flow["step"]                       # name1 | date1 | … | city2
    field, idx = step[:-1], int(step[-1]) - 1
    subj = flow["subjects"][idx]

    if field == "name":
        name = parse_name(text)
        if not name:
            await reply(client, user_id,
                        "Напишите имя буквами, например Анна. "
                        "Фамилия и отчество — по желанию.")
            return
        subj["name"] = name
        flow["step"] = f"date{idx + 1}"
        await reply(client, user_id,
                    SYNASTRY_FIELDS["date"].format(who=name))

    elif field == "date":
        parsed = parse_birth_date(text)
        if isinstance(parsed, str):  # текст ошибки
            await reply(client, user_id, parsed)
            return
        subj.update(year=parsed[0], month=parsed[1], day=parsed[2])
        flow["step"] = f"time{idx + 1}"
        await reply(client, user_id,
                    SYNASTRY_FIELDS["time"].format(who=subj["name"]))

    elif field == "time":
        parsed = parse_birth_time(text)
        if isinstance(parsed, str):
            await reply(client, user_id, parsed)
            return
        subj.update(hour=parsed[0], minute=parsed[1], unknown_time=parsed[2])
        flow["step"] = f"city{idx + 1}"
        await reply(client, user_id,
                    SYNASTRY_FIELDS["city"].format(who=subj["name"]))

    elif field == "city":
        city = parse_city(text)
        if city is None:
            await reply(client, user_id,
                        "Напишите название города 🏙 буквами, "
                        "например Ростов-на-Дону.")
            return
        await reply(client, user_id,
                    "Ищу город и считаю совместимость… ⏳"
                    if idx == 1 else "Ищу город… ⏳")
        try:
            geo = await geocode_city(city)
        except RuntimeError:
            log.exception("нет timezonefinder")
            await reply(client, user_id,
                        "Не хватает пакета для определения часового пояса. "
                        "Установите его: pip install timezonefinder")
            return
        if geo is None:
            await reply(client, user_id,
                        f"Город «{city}» не нашла 🏙 Проверьте название "
                        "(можно с областью, например «Таганрог, Россия»).")
            return
        subj["city"], subj["geo"] = city, geo

        if idx == 0:  # данные первого собраны — переходим ко второму
            flow["step"] = "name2"
            await reply(client, user_id, SYNASTRY_STEPS["name2"])
            return

        # финал: оба субъекта собраны — считаем
        s1, s2 = flow["subjects"]
        try:
            summary, report_text = await build_synastry_report(
                s1["name"], s1, s1["city"], s1["geo"],
                s2["name"], s2, s2["city"], s2["geo"])
        except Exception:
            log.exception("synastry: не удалось построить отчёт")
            await reply(client, user_id,
                        "Не удалось построить синастрию по этим данным 🛠 "
                        "Проверьте даты и города, напишите «Отмена» "
                        "и попробуйте заново.")
            return
        _flow.pop(user_id, None)
        await reply(client, user_id, summary)
        if len(report_text) <= 3500:
            await reply(client, user_id, f"📄 Полный отчёт:\n\n{report_text}")
        else:
            await reply(client, user_id,
                        f"📄 Полный отчёт (обрезан):\n\n{report_text[:3300]}…")
        await track("free_func", user_id)
        source, credits_left = await register_generation(user_id, "sinastria")
        await reply(client, user_id, upsell_text(source, credits_left))

TRANSIT_STEPS = {
    "date": ("🔮 Персональный прогноз — шаг 1/4.\n\n"
             "Напишите дату рождения в формате ДД.ММ.ГГГГ, например 25.11.1986.\n"
             "«Отмена» — выйти из построения прогноза."),
    "time": ("Шаг 2/4: время рождения в формате ЧЧ:ММ, например 06:10.\n\n"
             "Если время не знаете — напишите «не знаю» (транзиты к асценденту "
             "не будут показаны, остальные расчёты точны)."),
    "city": ("Шаг 3/4: напишите город рождения, например Ростов-на-Дону."),
    "moment": ("Шаг 4/4: на какой момент построить прогноз?\n\n"
               "«сейчас» — текущее небо (Enter тоже подходит),\n"
               "или ДД.ММ.ГГГГ ЧЧ:ММ — например 21.03.2026 14:35."),
}


def start_transit_flow(user_id, mode: str = "free") -> None:
    _flow[user_id] = {"fid": "transit", "mode": mode,
                      "step": "date", "birth": {}, "when": None}


async def process_transit_input(client: MaxPollingClient, user_id,
                                full_name: str, text: str, flow: dict) -> None:
    low = text.strip().lower()
    if low in ("отмена", "/отмена", "cancel"):
        _flow.pop(user_id, None)
        await send_home(client, user_id, full_name)
        return

    step = flow["step"]
    b = flow["birth"]

    if step == "date":
        parsed = parse_birth_date(text)
        if isinstance(parsed, str):  # текст ошибки
            await reply(client, user_id, parsed)
            return
        b.update(year=parsed[0], month=parsed[1], day=parsed[2])
        flow["step"] = "time"
        await reply(client, user_id, TRANSIT_STEPS["time"])

    elif step == "time":
        parsed = parse_birth_time(text)
        if isinstance(parsed, str):
            await reply(client, user_id, parsed)
            return
        b.update(hour=parsed[0], minute=parsed[1], unknown_time=parsed[2])
        flow["step"] = "city"
        await reply(client, user_id, TRANSIT_STEPS["city"])

    elif step == "city":
        city = parse_city(text)
        if city is None:
            await reply(client, user_id,
                        "Напишите название города 🏙 буквами, "
                        "например Ростов-на-Дону.")
            return
        await reply(client, user_id, "Ищу город… ⏳")
        try:
            geo = await geocode_city(city)
        except RuntimeError:
            log.exception("нет timezonefinder")
            await reply(client, user_id,
                        "Не хватает пакета для определения часового пояса. "
                        "Установите его: pip install timezonefinder")
            return
        if geo is None:
            await reply(client, user_id,
                        f"Город «{city}» не нашла 🏙 Проверьте название "
                        "(можно с областью, например «Таганрог, Россия»).")
            return
        b["city"], b["geo"] = city, geo
        flow["step"] = "moment"
        await reply(client, user_id, TRANSIT_STEPS["moment"])

    elif step == "moment":
        when = parse_moment(text)   # None — сейчас, str — ошибка, dict — момент
        if isinstance(when, str):
            await reply(client, user_id, when)
            return
        flow["when"] = when
        await reply(client, user_id, "Строю персональный прогноз… ⏳")
        try:
            summary, report_text = await build_transit_report(
                full_name, b, b["city"], b["geo"], when)
        except Exception:
            log.exception("transit: не удалось построить прогноз")
            await reply(client, user_id,
                        "Не удалось построить прогноз по этим данным 🛠 "
                        "Проверьте дату и город, напишите «Отмена» "
                        "и попробуйте заново.")
            return
        _flow.pop(user_id, None)
        await reply(client, user_id, summary)
        if len(report_text) <= 3500:
            await reply(client, user_id, f"📄 Полный отчёт:\n\n{report_text}")
        else:
            await reply(client, user_id,
                        f"📄 Полный отчёт (обрезан):\n\n{report_text[:3300]}…")
        await track("free_func", user_id)
        source, credits_left = await register_generation(user_id, "transit")
        await reply(client, user_id, upsell_text(source, credits_left))


# ---------- тексты ----------

def greeting_text(full_name: str) -> str:
    return (f"Здравствуйте, {full_name}! 🌙\n\n"
            "Вы зарегистрированы ✅ Выберите действие в меню ниже:")


def menu_text(full_name: str) -> str:
    return f"Здравствуйте, {full_name}! 🌙 Чем займёмся?"


def intro_text(full_name: str) -> str:
    return (f"Здравствуйте, {full_name}! 🌙\n\n"
            "Я бот натальной карты. Для работы я храню ваше имя, идентификатор "
            "в MAX и историю сообщений — чтобы строить натальную карту и "
            "связываться с вами.\n\nВыберите вариант:")


def anon_home_text() -> str:
    return ("Вы в анонимном режиме 🕶\n"
            "Ничего не сохраняется. Выберите действие в меню ниже.\n\n"
            "Чтобы перейти в режим с сохранением данных, нажмите «Начать» "
            "или напишите «Старт» — и выберите «Храним информацию».")


# ---------- работа с базой ----------

CONSENT_TYPE_PD = "pd_consent"


async def _get_user(session, mid: int) -> User | None:
    stmt = select(User).where(User.platform == "max",
                              User.messenger_user_id == str(mid))
    return (await session.execute(stmt)).scalar_one_or_none()


async def has_consent(mid: int) -> bool:
    """Согласие = строка в consents (pd_consent, текущая версия) и не отписан."""
    async with SessionFactory() as session:
        user = await _get_user(session, mid)
        if user is None or user.unsubscribed:
            return False
        stmt = select(Consent).where(
            Consent.user_id == user.id,
            Consent.consent_type == CONSENT_TYPE_PD,
            Consent.doc_version == CONSENT_VERSION,
        )
        return (await session.execute(stmt)).scalar_one_or_none() is not None


async def save_consent(mid: int, display_name: str, st: dict) -> None:
    async with SessionFactory() as session:
        user = await _get_user(session, mid)
        if user is None:
            user = User(platform="max", messenger_user_id=str(mid))
            session.add(user)
            await session.flush()  # нужен user.id для Consent
        user.display_name = (display_name or "")[:128] or None
        user.marketing_consent = bool(st.get("ads"))
        user.unsubscribed = False
        user.anon_mode = False
        stmt = select(Consent).where(
            Consent.user_id == user.id,
            Consent.consent_type == CONSENT_TYPE_PD,
            Consent.doc_version == CONSENT_VERSION,
        )
        if (await session.execute(stmt)).scalar_one_or_none() is None:
            session.add(Consent(user_id=user.id,
                                consent_type=CONSENT_TYPE_PD,
                                doc_version=CONSENT_VERSION))
        await session.commit()


async def set_unsubscribed(mid: int, value: bool) -> None:
    async with SessionFactory() as session:
        user = await _get_user(session, mid)
        if user is not None:
            user.unsubscribed = value
            await session.commit()


async def resubscribe_if_known(mid: int) -> None:
    await set_unsubscribed(mid, False)


async def set_anon_mode(mid: int, value: bool, create: bool = False) -> None:
    async with SessionFactory() as session:
        user = await _get_user(session, mid)
        if user is None:
            if not create:
                return
            user = User(platform="max", messenger_user_id=str(mid), anon_mode=value)
            session.add(user)
        else:
            user.anon_mode = value
        await session.commit()


async def is_anon(mid: int) -> bool:
    async with SessionFactory() as session:
        user = await _get_user(session, mid)
        return bool(user and user.anon_mode and not user.unsubscribed)


async def delete_user_data(mid: int) -> None:
    async with SessionFactory() as session:
        user = await _get_user(session, mid)
        if user is not None:
            await session.delete(user)
            await session.commit()


# ---------- единая точка «В начало» ----------

async def send_home(client: MaxPollingClient, user_id, display_name: str) -> None:
    """Экран по текущему режиму пользователя (режим читаем из базы)."""
    user = None
    registered = False
    async with SessionFactory() as session:
        user = await _get_user(session, user_id)
        if user is not None:
            stmt = select(Consent).where(
                Consent.user_id == user.id,
                Consent.consent_type == CONSENT_TYPE_PD,
                Consent.doc_version == CONSENT_VERSION)
            registered = (await session.execute(stmt)).scalar_one_or_none() is not None

    if user is not None and user.anon_mode and not user.unsubscribed:
        await reply(client, user_id, anon_home_text(),
                    attachments=mode_menu_keyboard(registered=False))
    elif registered and not user.unsubscribed:
        await reply(client, user_id, menu_text(display_name or "незнакомец"),
                    attachments=mode_menu_keyboard(registered=True))
    else:
        await reply(client, user_id, intro_text(display_name or "незнакомец"),
                    attachments=consent_choice_keyboard())


# ---------- обработчик ----------

async def handle_update(update: dict, client: MaxPollingClient) -> None:
    utype = update.get("update_type")

    if utype == "bot_started":
        sender = update.get("user") or {}
        user_id = sender.get("user_id")
        full_name = " ".join(p for p in ((sender.get("first_name") or "").strip(),
                                         (sender.get("last_name") or "").strip()) if p) or "незнакомец"
        _states.pop(user_id, None)
        _flow.pop(user_id, None)
        await resubscribe_if_known(user_id)
        await set_anon_mode(user_id, False)
        await send_home(client, user_id, full_name)
        await track("bot_started", user_id)

    elif utype == "message_callback":
        cb = update.get("callback") or {}
        payload = cb.get("payload", "")
        callback_id = cb.get("callback_id")
        user = cb.get("user") or {}
        user_id = user.get("user_id")
        display_name = user.get("name") or ""
        if callback_id:
            await client.answer_callback(callback_id, notification="Принято")
        if not user_id:
            log.warning("message_callback: не нашли user_id в апдейте")
            return

        if payload == "consent:store":
            _states[user_id] = {"pd": False, "policy": False, "ads": False}
            await set_anon_mode(user_id, False)
            await reply(client, user_id, consent_screen_text(),
                        attachments=consent_keyboard(_states[user_id]))

        elif payload == "consent:anon":
            await set_anon_mode(user_id, True, create=True)
            _states.pop(user_id, None)
            await reply(client, user_id, anon_home_text(),
                        attachments=mode_menu_keyboard(registered=False))

        elif payload.startswith("consent:toggle:"):
            key = payload.split(":")[2]
            st = _states.setdefault(user_id, {"pd": False, "policy": False, "ads": False})
            st[key] = not st.get(key, False)
            if callback_id:
                try:
                    await client.answer_callback(
                        callback_id,
                        message={"text": consent_screen_text(),
                                 "attachments": consent_keyboard(st)},
                    )
                    return  # сообщение заменено на месте — новое не шлём
                except Exception:
                    log.exception("не удалось заменить сообщение — шлю новое")
            await reply(client, user_id, consent_screen_text(),
                        attachments=consent_keyboard(st))

        elif payload == "consent:next":
            st = _states.get(user_id, {})
            if not (st.get("pd") and st.get("policy")):
                await reply(client, user_id,
                            "Необходимо дать согласие на обработку персональных данных "
                            "и согласиться с Политикой обработки персональных данных.")
            else:
                await save_consent(user_id, display_name, st)
                _states.pop(user_id, None)
                await reply(client, user_id, greeting_text(display_name or "незнакомец"),
                            attachments=mode_menu_keyboard(registered=True))
                await track("consent", user_id)

        elif payload.startswith("func_menu:"):
            mode = payload.split(":")[1]
            if mode == "paid":
                await reply(client, user_id, cooperation_text())
            else:
                await reply(client, user_id, astro_menu_text(mode),
                            attachments=astro_menu_keyboard(mode))

        elif payload.startswith("func:"):
            _, fid, mode = payload.split(":")
            if not (await has_consent(user_id) or await is_anon(user_id)):
                await reply(client, user_id,
                            "Сначала выберите режим: нажмите «Начать» или напишите «Старт»")
                return
            if mode == "free" and fid != "daily":
                q = await quota_status(user_id, fid)
                if not q["free_available"] and q["credits"] <= 0:
                    await reply(client, user_id, limit_text(fid, q))
                    return
            if fid == "natal" and mode == "free":
                start_natal_flow(user_id, "free")
                await reply(client, user_id, NATAL_STEPS["date"])
            elif fid == "natal_svg" and mode == "free":
                start_svg_flow(user_id, "free")
                await reply(client, user_id, SVG_STEPS["date"])
            elif fid == "daily" and mode == "free":
                await reply(client, user_id, daily_signs_text(),
                            attachments=daily_signs_keyboard())
            elif fid == "transit" and mode == "free":
                start_transit_flow(user_id, "free")
                await reply(client, user_id, TRANSIT_STEPS["date"])
            elif fid == "sinastria" and mode == "free":
                start_synastry_flow(user_id, "free")
                await reply(client, user_id, SYNASTRY_STEPS["name1"])
            elif mode == "paid":
                await reply(client, user_id,
                            "🤖 Искусственный интеллект уже разбирает информацию "
                            "и готовит ответ…")
                answer = await ai_analysis_stub(fid)
                await reply(client, user_id, answer)
                await track("paid_func", user_id)
            else:
                await reply(client, user_id,
                            "Эта функция пока в разработке 🛠")
                await track("free_func", user_id)

        elif payload.startswith("daily_sign:"):
            key = payload.split(":")[1]
            if not (await has_consent(user_id) or await is_anon(user_id)):
                await reply(client, user_id,
                            "Сначала выберите режим: нажмите «Начать» или напишите «Старт»")
                return
            await reply(client, user_id, "Собираю прогноз… ⏳")
            try:
                forecast_text = await asyncio.to_thread(forecast_for_sign, key)
            except Exception:
                log.exception("daily_forecast_all: не удалось собрать прогноз")
                await reply(client, user_id,
                            "Не удалось собрать прогноз 🛠 Попробуйте позже.")
                return
            await reply(client, user_id, forecast_text)
            await track("free_func", user_id)
            await reply(client, user_id, upsell_text("free", 0))

        elif payload == "menu:help":
            await reply(client, user_id, about_text(),
                        attachments=about_keyboard())

        elif payload == "menu:home":
            _flow.pop(user_id, None)
            await send_home(client, user_id, display_name)

        elif payload == "menu:delete":
            if await is_anon(user_id) or not await has_consent(user_id):
                await send_home(client, user_id, display_name)
                return
            await reply(client, user_id,
                        "Удалить все мои данные? Будут стёрты безвозвратно: регистрация, "
                        "согласия и построенные карты.",
                        attachments=[{
                            "type": "inline_keyboard",
                            "payload": {"buttons": [
                                [{"type": "callback", "text": "🗑 Да, удалить всё",
                                  "payload": "delete:yes"}],
                                [{"type": "callback", "text": "Отмена",
                                  "payload": "delete:no"}],
                            ]},
                        }])

        elif payload == "delete:yes":
            await delete_user_data(user_id)
            _states.pop(user_id, None)
            await reply(client, user_id,
                        "Все ваши данные удалены ✅ Начнём заново:",
                        attachments=consent_choice_keyboard())

        elif payload == "delete:no":
            await send_home(client, user_id, display_name)

    elif utype == "message_created":
        msg = update["message"]
        sender = msg.get("sender") or {}
        user_id = sender.get("user_id")
        full_name = " ".join(p for p in ((sender.get("first_name") or "").strip(),
                                         (sender.get("last_name") or "").strip()) if p) or "незнакомец"
        text = (msg.get("body") or {}).get("text") or ""
        if not text:
            return

        low = text.strip().lower()
        if low in ("стоп", "stop", "/stop", "отписаться"):
            await set_unsubscribed(user_id, True)
            await set_anon_mode(user_id, False)
            _states.pop(user_id, None)
            _flow.pop(user_id, None)
            await reply(client, user_id,
                        "Вы остановили бота. Чтобы запустить заново и выбрать режим, "
                        "нажмите «Начать» или напишите «Старт».")
            return

        if low in ("start", "/start", "старт"):
            _states.pop(user_id, None)
            _flow.pop(user_id, None)
            await resubscribe_if_known(user_id)
            await set_anon_mode(user_id, False)
            await send_home(client, user_id, full_name)
            await track("bot_started", user_id)
            return

        if low == "/stats":
            await reply(client, user_id, await daily_report())
            return

        # пошаговый ввод данных рождения — раньше эхо-ответа
        flow = _flow.get(user_id)
        if flow:
            if flow.get("fid") == "natal":
                await process_natal_input(client, user_id, full_name, text, flow)
            elif flow.get("fid") == "natal_svg":
                await process_svg_input(client, user_id, full_name, text, flow)
            elif flow.get("fid") == "current_time":
                await process_current_time_input(client, user_id, full_name, text, flow)
            elif flow.get("fid") == "sinastria":
                await process_synastry_input(client, user_id, full_name, text, flow)
            elif flow.get("fid") == "transit":
                await process_transit_input(client, user_id, full_name, text, flow)

            return

        await reply(client, user_id, f"Здравствуйте, {full_name}, Вы написали «{text}»")


async def main() -> None:
    # создаём таблицы, если их ещё нет (для продакшена потом перейдём на миграции)
    from core.db.engine import _engine
    from core.db.models import Base
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    client = MaxPollingClient()
    await client.run(lambda u: handle_update(u, client))


if __name__ == "__main__":
    asyncio.run(main())