# Навык: контекст проекта natal-map-bot (обновлено 2026-12-14, вечер)

## Суть проекта
Чат-бот на платформе MAX.ru (мессенджер MAX, API **platform-api2.max.ru**), услуга —
натальная карта и предсказания. Python 3.12, стек: SQLAlchemy async + asyncpg +
PostgreSQL (Docker Compose, сервис db), httpx, kerykeion (астроядро), geopy,
timezonefinder, cairosvg (конвертация карты в PNG), внешние LLM через API (план).

Развёртывание:
- **ПРОД: VPS** (Ubuntu 26.04), каталог `/opt/natal-map-bot`, Docker Compose
  (сервисы `db` и `app`), nginx (обратный прокси) + certbot, домен
  `aiastrobot.ru`, брандмауэр ufw (22/80/443). Секреты (`.env`, `certs/`,
  `certbot/`) живут ТОЛЬКО на сервере — в git не попадают.
- **РАЗРАБОТКА: локальная машина на Linux Mint** (TB250-BTC), копия проекта в
  `~/natal-map-bot`, venv «natal-map-bot». Локальный запуск: `python3 main.py`;
  база поднимается `docker compose up -d` (в compose стоит
  `restart: unless-stopped`). Сертификат/`.env` локально не нужны.
- **Git**: публичный репозиторий `github.com/aigumenov/natal-map-bot`
  (AGPL-3.0 — требование Kerykeion), есть README.md.
- **Цикл разработки**: правки ЛОКАЛЬНО (~/natal-map-bot) → `git commit`/`git push` →
  на сервере `git pull` → `docker compose up -d --build app` → проверка
  `curl -s https://aiastrobot.ru/healthz` (200 OK). На сервере код руками
  НЕ править — только через git.

## Текущий функционал (что уже в меню)
1. 🎆 Натальная карта (текстовый отчёт).
2. 🗺 Натальная карта (изображение: SVG + PNG).
3. ⏱ Прогноз на сейчас (снимок неба на текущий/произвольный момент).
4. 💞 Синастрия (совместимость двух людей, текстом).
5. 🔮 Персональный прогноз (транзиты к личной карте, на «сейчас» или дату).

## Структура проекта
- `main.py` — обработчик апдейтов, все клавиатуры, тексты, работа с базой,
  отправка файлов (`upload_file_to_max`, `send_file_to_max`), FSM-флоу:
  генерация карты (`process_svg_input`, шаги date → time → city),
  синастрия (`process_synastry_input`, 8 шагов: name1 → date1 → time1 →
  city1 → name2 → date2 → time2 → city2), персональный прогноз
  (`process_transit_input`, 4 шага: date → time → city → moment).
- `adapters/max/polling.py` — MaxPollingClient: long polling (updates?timeout=30,
  update_types=message_created,bot_started,message_callback), метод send_message
  (вызывает raise_for_status — падение отправки = исключение), answer_callback.
- `core/db/engine.py` — SessionFactory, `_engine` (async engine).
- `core/db/models/__init__.py` — модели Base, User, Consent, Chart, Calculation,
  Usage, Payment, StatsEvent. ВАЖНО: классы объявлены сверху вниз; новый класс
  дописывать В КОНЕЦ файла (ошибка NameError: Base not defined — уже была).
- `core/stats.py` — обезличенная статистика (track, daily_report, daily_hash).
- `scripts/natal_report.py` — валидация ввода (дата/время/город), геокодирование,
  текстовый отчёт kerykeion; тест без бота: `python3 -m scripts.natal_report`.
- `scripts/current_time_report.py` — прогноз на сейчас / на произвольный момент:
  СНИМОК неба сам по себе (планеты и их аспекты МЕЖДУ СОБОЙ, без личной карты).
  Консольный режим + функции для бота (parse_moment, build_current_time_report,
  generate_report_text, extract_geo).
- `scripts/synastry_report.py` — синастрия двух людей: консольный режим
  (имя → дата → время → город для КАЖДОГО, «не знаю» = 12:00) + функции для бота
  (parse_name — валидация имени, build_synastry_report(name1, birth1, city1,
  geo1, name2, birth2, city2, geo2) → (summary, report_text), расчёт через
  asyncio.to_thread). Сводка: Солнце/Луна обоих, счёт совместимости kerykeion
  (метод Чиро Дискеполо, поле relationship_score у create_synastry_chart_data;
  в старых версиях поля может не быть — сводка тогда строится только по
  аспектам), ключевые пары (Sun–Moon, Venus–Mars, Sun–Asc), счёт гармоничных
  vs напряжённых аспектов. Полный отчёт — ReportGenerator по DualChartDataModel
  через russify_text(). Geo-поля читаются «мягко» через псевдонимы
  (_geo_field: tz_str/tz/timezone, lat/latitude, lng/lon/longitude) — не
  зависит от точных ключей geocode_city.
- `scripts/transit_report.py` — ПЕРСОНАЛЬНЫЙ прогноз: транзиты текущего неба
  (или произвольного момента) к ЛИЧНОЙ карте. Функция build_transit_report(
  full_name, birth, city, geo, when=None) → (сводка, полный отчёт); when=None —
  сейчас, dict(year,month,day,hour,minute) — произвольный момент (разбирает
  parse_moment из current_time_report). Сводка: транзиты к Солнцу, Луне и
  асценденту с глифами (☌ △ ✶ □ ☍), орбом, подсчётом гармоничных/напряжённых;
  при «не знаю» во времени асцендент исключается с пометкой. Полный отчёт —
  ReportGenerator по двойной карте (create_transit_chart_data) через
  russify_text(). Консольный режим: `python3 scripts/transit_report.py`.
- `scripts/svg.py` — генерация натальной карты в SVG (kerykeion ChartDrawer),
  сохранение в `scripts/svg_output/`.
- `scripts/svg_to_png.py` — конвертация SVG → PNG (и JPG про запас).
- `scripts/ru_labels.py` — ЕДИНАЯ точка русификации: словари терминов,
  `russify_text()` для английских отчётов kerykeion, выравнивание таблиц.
- Правки прямых запусков скриптов: файлы в scripts/ запускаются и напрямую
  (`python3 scripts/…`), и как модуль (`python3 -m scripts.…`); в шапке
  модулей, импортирующих `scripts.*`, стоит bootstrap: при прямом запуске
  корень проекта добавляется в sys.path.

## Три вида «прогнозов» — не путать (важно для новых модулей)
| Модуль | Что сравнивается | Суть |
|---|---|---|
| current_time_report | текущее небо само по себе | снимок: планеты и аспекты между собой (в меню слово «прогноз» скорее маркетинговое) |
| transit_report | личная карта + текущее небо | персональный прогноз: «транзитный Сатурн к моему Солнцу» |
| transits_time_range (пример kerykeion) | личная карта + серия снимков за период | поиск точных моментов попаданий транзитов (для платного прогноза на неделю) |

Sun-sign формат «прогноз для каждого знака» (план по daily horoscope) — это
транзиты к ШАБЛОННОМУ Солнцу знака (середина знака, 12:00): один
from_current_time() × 12 шаблонов, create_transit_chart_data на каждый,
аспекты где вторая сторона — Sun. Нужен кэш результата на день
(daily_YYYY-MM-DD.json) и запасной «нейтральный» текст на дни без сильных
аспектов.

## Нюансы kerykeion (двойные карты и версии)
- Ориентация аспектов p1/p2 в двойных картах (синастрия, транзиты) ЗАВИСИТ
  ОТ ВЕРСИИ kerykeion. Правильно: отбирать аспекты от КЛЮЧЕВЫХ ТОЧЕК
  (a.p1_name in {...} or a.p2_name in {...}), а не «от левой карты».
- В сводках пара выводится без различения «транзитный Сатурн к Солнцу» vs
  «транзитное Солнце к Сатурну» — для ключевых точек это практически всегда
  одно и то же; полный отчёт ориентацию показывает верно.
- relationship_score (счёт синастрии) — может отсутствовать в старых
  версиях: код не должен падать, сводка строится без «⭐ Совместимость».
- API v6 заметно отличается от v5 (TransitsTimeRangeFactory,
  EphemerisDataFactory — новинки v6). Перед копированием примеров проверять
  версию: `pip show kerykeion`.

## Генерация карты: SVG + PNG параллельно
- `scripts/svg.py`, `generate_natal_chart_svg(full_name, birth, city, geo,
  user_id)` → путь к SVG. Каскад ChartDrawer: сначала с `language="RU"` и
  метками (show_motion_state, show_out_of_bounds, show_aspect_movement),
  при TypeError/ValueError откат на меньший набор — совместимость с версиями
  kerykeion. Тема modern использует CSS-переменные var(--kerykeion-…, fallback);
  при появлении параметра `remove_css_variables` у generate_svg_string —
  писать SVG с ним (стили инлайнятся, cairosvg их переваривает).
- `scripts/svg_to_png.py`, `convert_svg_to_png(svg_path, out_path=None,
  scale=2.0, background="#ffffff")`: перед конвертацией SVG-текст чистится
  от var(--имя, fallback) — итеративно, включая ВЛОЖЕННЫЕ vars
  (regex `var\(\s*(--[A-Za-z0-9_-]+)\s*(?:,\s*((?:[^()]|\([^()]*\))*?)\s*)?\)`,
  цикл до 20 проходов); пустые opacity → 1, пустые цвета → #000000.
  scale=2 — 2-кратное разрешение; фон белый (прозрачность в мессенджерах
  выглядит чёрной). `convert_svg_to_jpg` — через Pillow, резерв (JPEG мылит
  линии карты). Зависимости: cairosvg ставится в Docker-образ
  (requirements.txt + libcairo2 в слое apt).
- Порядок выдачи пользователю (process_svg_input, шаг «city»):
  1) SVG — `send_file_to_max(media_type="file")` с пометкой «векторный формат»
     и предупреждением про 12:00, если время неизвестно;
  2) PNG — вторым сообщением, `media_type="image"` (приходит как обычное фото);
  3) `track("chart_generated")` — после УСПЕШНОЙ отправки PNG.
- Имя файла карты: `<Имя_Фамилия>_ГГГГММДД_ЧЧММСС.svg/.png` — stem
  `{_safe_name(full_name)}_{ts}` (user_id в имени НЕ используется).
  `_safe_name` сохраняет кириллицу, прочие символы → «_».

## Отправка файлов в MAX (нюансы API, уже учтены в main.py)
- `POST /uploads?type=file|image` возвращает только url загрузки; токен
  вложения приходит в ответе на ЗАЛИВКУ файла на этот url.
- Для файлов токен — на верхнем уровне JSON; для картинок — в `photos.0.token`
  (иначе ошибка «ответ загрузки без token»).
- Attachment: file → `{"type":"file","payload":{"token":...},"filename":...}`;
  image → `{"type":"image","payload":{"token":...}}`.
- `send_file_to_max` делает 2 попытки отправки с паузой 2 с: аплоад может
  вернуть 400 на первый POST /messages и пройти на ретрае (нормальное
  поведение, не баг). HTTP 403 при отправке файла — тоже встречался
  (API MAX капризничает на вложениях; лечится ретраем).
- Вложенные HTTP-запросы загрузки идут через `client._client` (там настроен
  CA-сертификат и Authorization); если _client нет — создаётся свой httpx
  с системным CA.
- Домен API: **platform-api2.max.ru**. В старых местах кода проверить, что
  не остался прежний домен.

## Русификация отчётов через ru_labels.py
Модуль: `scripts/ru_labels.py` — единая точка перевода. ПРАВИЛО ПРОЕКТА:
любые правки перевода вносятся ТОЛЬКО сюда, в словари модуля; тексты
генераторов (natal_report.py, current_time_report.py, synastry_report.py,
transit_report.py) словари не дублируют.

Публичные функции:
- `ru(term)` — русское имя термина или сам термин (принимает полные имена
  «Sagittarius» и сокращения «Sag»);
- `sign_ru(term)` → (название, эмодзи); `sign_emoji(term)`;
- `sign_prepositional(term)` — предложный падеж («Тельце») для «в Тельце»;
- `russify_text(text)` — перевод английского отчёта ReportGenerator:
  1) «in <Знак>» → правильный падеж; 2) многословные фразы целиком
  («Sun-Moon Angle», «Last Quarter», длина по убыванию); 3) пословная замена
  по общему словарю `_LOOKUP` (граница слова `[A-Za-z_]+` — берёт имена
  с подчёркиваниями: True_North_Lunar_Node); 4) `realign_tables()` —
  пересборка ASCII-таблиц: рамки перерисовываются по фактическим длинам
  русских клеток (ширина считается как в tabulate: эмодзи и знаки зодиака —
  2 колонки, unicodedata.east_asian_width W/F; заголовок таблицы «+Название--+»
  вписывается в первую колонку).

Словари (пополняются одной строкой): PLANETS_RU, SIGNS_RU (имя, эмодзи,
падеж; ключи — полные и короткие), ASPECTS_RU (в двух регистрах: в таблице
настроек аспекты со строчной), ORDINALS_RU (First…Twelfth → 1-й…12-й),
WEEKDAYS_RU, MISC_RU (метки отчёта, стихии, лунные фазы, «N/A» → «—»).

Подключение нового генератора — два шага:
```python
from scripts.ru_labels import russify_text
# ...
return russify_text(buf.getvalue().rstrip())
```

Термин не перевёлся — не править текст в генераторе: добавить строку в
соответствующий словарь ru_labels.py, все генераторы подхватят сразу.
Для двойных карт (синастрия, транзиты): если в отчёте встречается английское
«Transit» — добавить в MISC_RU строку `"Transit": "транзит"`.

Не переводится намеренно: Placidus, часовые пояса (Europe/Moscow),
коды стран (RU); город в демо-запуске печатается латиницей, в боте geocode
возвращает русский адрес (language="ru").

## Схема БД (ключевое)
- users: platform='max', messenger_user_id (строка!), display_name,
  marketing_consent, unsubscribed, anon_mode (bool, добавлена ALTER TABLE).
- consents: user_id FK→users (CASCADE), consent_type='pd_consent',
  doc_version=CONSENT_VERSION='1.0'; поле согласия хранится в consents
  (consent_given_at и связанные правки связей users/consents уже сделаны).
- usage: ПЕРСОНАЛЬНЫЕ лимиты (не для статистики).
- stats_events: ОБЕЗЛИЧЕННАЯ статистика — event (bot_started | consent |
  chart_generated | paid), day_hash (sha256(salt+user_id+дата)[:16] — уникальный
  пользователь внутри суток без хранения id), amount (только paid), created_at.
  Принцип: track() вызывать ПОСЛЕ успешной отправки/генерации.
- FK с ondelete=CASCADE — удаление пользователя стирает все его строки.
- Подключение в контейнере — через переменные окружения .env (хост — сервисное
  имя `db` из compose, НЕ 127.0.0.1).

## Логика режимов пользователя (устоявшаяся)
1. Новый запуск бота (bot_started ИЛИ текст «Старт») → `set_anon_mode(user_id,
   False)` и `send_home()`: так системная кнопка «Остановить бота» не может
   заморозить анонимный режим — любой запуск начинается с выбора режима.
2. send_home() — единая точка «В начало» и запуска, три ветки:
   - anon_mode и не unsubscribed → анонимное меню (БЕЗ пункта «Удалить мои данные»);
   - есть согласие (consents, pd_consent, ver 1.0) и не отписан → меню
     зарегистрированного (с «🗑 Удалить мои данные»), текст menu_text() («Чем
     займёмся?» — БЕЗ «Вы зарегистрированы»; эта фраза только при consent:next);
   - иначе → intro_text + экран выбора «💾 Храним информацию» / «🕶 Остаемся
     анонимными» (consent:store / consent:anon).
3. Согласие (consent:store): чекбоксы из эмодзи (✅ отмечено / ⬜ снято —
   юникодные ☐/☑ в клиенте MAX НЕ ОТОБРАЖАЮТСЯ): pd, policy — обязательны;
   ads — опционально. Toggle заменяет сообщение на месте через
   answer_callback(message=...), fallback — новое сообщение. «Далее» (consent:next)
   → save_consent() (создаёт/обновляет user, снимает unsubscribed и anon_mode,
   пишет Consent при отсутствии) → greeting_text + меню + track("consent").
4. «Стоп»/«отписаться»: unsubscribed=True, anon_mode=False, сброс _states.
5. «🗑 Удалить мои данные» (menu:delete): только для зарегистрированных
   (проверка is_anon/has_consent, иначе send_home); подтверждение delete:yes/no;
   delete:yes → delete_user_data() (каскадное удаление user) → экран выбора
   режима. Статистика stats_events остаётся (обезличена).

## Меню функций и FSM (текущее состояние)
- Каталог ASTRO_FUNCTIONS в main.py — пополняется одной строкой:
  `("natal", "🎆 Натальная карта")`, `("natal_svg", "🗺 Натальная карта
  (изображение)")`, `("current_time", "⏱ Прогноз на сейчас")`,
  `("sinastria", "💞 Синастрия")`, `("transit", "🔮 Персональный прогноз")`.
- Меню делится на «🆓 Бесплатные функции» и «💰 Платные функции» (payload
  func:<fid>:free|paid); платные — расчёт + ИИ-разбор (пока ai_analysis_stub).
- Паттерн FSM общий: `_flow[user_id] = {fid, mode, step, ...}`; ввод «отмена»
  в любом шаге — выход в главное меню (_flow.pop + send_home). Проверка
  доступа НЕ дублируется во флоу: ветка func: уже проверяет
  has_consent/is_anon до старта шагов.
- FSM синастрии: subjects = [{}, {}] — два субъекта; шаги name1/date1/time1/
  city1 → name2/date2/time2/city2 (8 шагов); parse_name валидирует имя
  (не пустое, не цифровое, ≤ 40 символов); на финале build_synastry_report
  → сводка + полный отчёт (обрезка по 3500 символов как в остальных флоу).
- FSM транзитного прогноза: birth = {} + when; шаги date → time → city →
  moment («сейчас»/Enter = None, или «ДД.ММ.ГГГГ ЧЧ:ММ» = dict);
  parse_moment возвращает None | dict | str(текст ошибки).
- Шаблоны ошибок валидации во всех флоу одинаковые: дата — «проверьте, что
  день и месяц существуют», время — «не знаю» → 12:00 + пометка, город —
  «не нашла, можно с областью».
- При правке main.py руками проверять после сохранения:
  `python3 -m py_compile main.py` — ловит сломанный синтаксис (был случай:
  при вставке блока потерялась середина process_svg_input, бот молчал
  на вводе даты — NameError ловился в polling и не поднимался наверх).

## Договорённости по UX (не нарушать)
- Кнопка «🏠 В начало» (payload menu:home) после КАЖДОГО ответа бота — через
  with_home(); в menu_keyboard её ряда нет (дубль = баг, уже исправлялся).
- reply() — единая точка отправки; все send_message идут через неё.
- Меню анонима: menu_keyboard(registered=False) — без «Удалить мои данные».
- _states (чекбоксы согласия) — только в памяти процесса; режим анона и всё
  персональное — только в базе.
- Имя пользователя в отчётах появляется так, как он его написал
  (parse_name сохраняет регистр).

## Статистика
- Команда /stats — daily_report(): «сегодня X начали общение, Y согласились,
  Y построили карту, Z оплат на сумму N руб.» (уникальные по day_hash COUNT
  DISTINCT). track(): bot_started, consent, chart_generated (после отправки
  PNG), paid (после успешной оплаты и выдачи).
- stats.py глотает свои ошибки с логом — статистика не роняет бота.

## Формат кнопок MAX
{"type":"inline_keyboard","payload":{"buttons":[[{"type":"callback","text":...,
"payload":...}], [{"type":"link","text":...,"url":...}]]}} — внутренний список =
ряд кнопок. Payload-соглашение: menu:*, consent:*, delete:*, func:*.

## Инфраструктура и развёртывание (ПРОД — VPS)
- Сервер: Ubuntu 26.04, проект в `/opt/natal-map-bot`.
- Docker Compose: сервисы `db` (PostgreSQL, restart: unless-stopped, volume)
  и `app` (сборка из Dockerfile, зависимости — из requirements.txt в образе).
- nginx — обратный прокси на aiastrobot.ru, TLS-сертификат через certbot
  (Let's Encrypt). Брандмауэр ufw: 22/80/443.
- Проверка живости: `curl -s https://aiastrobot.ru/healthz` → 200 OK.
- Логи: `docker compose logs -f app` (и `logs db`).
- Что НЕ в репо (живёт только на сервере): `.env`, `certs/`, `certbot/`,
  сгенерированная статика. Навык (этот файл) тоже вне репо — внутренние
  подробности не публикуем.
- Локальная машина (Linux Mint): правки кода в `~/natal-map-bot`, commit/push;
  на сервер выкатывается через git pull. Сертификаты и .env локально не нужны.

## Git и цикл разработки
- Репозиторий: `git@github.com:aigumenov/natal-map-bot.git`, публичный,
  лицензия AGPL-3.0 (LICENSE в корне — требование Kerykeion), README.md
  с описанием проекта и инструкцией запуска через Docker.
- .gitignore (утверждённый, полный): .env, certs/, certbot/, static/,
  __pycache__/, *.pyc, lib/, lib64/, include/, bin/, pyvenv.cfg, venv/,
  .venv/, *.ps, hashlib.
- В репо нет: `.env` (только `.env.example` — список переменных с описанием),
  сертификатов, статики. При добавлении НОВОЙ переменной окружения —
  обновить `.env.example` в репо И вручную серверный `.env`.
- Проверка перед push:
  `git ls-files | grep -E '\.env$|certs/|^lib/|^hashlib'` — вывод пустой.
- ПРАВИЛО: на сервере код руками не править — только через git pull;
  правки напрямую на сервере выпадают из истории и конфликтуют при pull.
- Выкатка версии:
  `cd /opt/natal-map-bot && git pull && docker compose up -d --build app
  && curl -s https://aiastrobot.ru/healthz`.
- История репо: пересоздана начисто (один коммит «Начальная версия прод-бота +
  лицензия AGPL-3.0» + коммит README), `.git` ≈ 1.6 МБ, 46 файлов.
- Грабли git (уже решены, помнить):
  - `rm -rf .git` + `git init` удаляет remote — восстанавливать:
    `git remote add origin git@github.com:aigumenov/natal-map-bot.git`,
    затем `git push --force -u origin main` (без этого на локальном клоне
    тянется старая мусорная история с GitHub).
  - Случайный venv, созданный в КОРНЕ проекта (lib/, lib64/, include/, bin/,
    pyvenv.cfg — 200+ МБ site-packages), раздувал репо до 86–109 МБ; удалён.
    Урок: venv создавать только в отдельной папке.
  - Файл `hashlib` в корне — не код, а скриншот 1920×1040, сконвертированный
    ImageMagick в PostScript (артефакт отладки); удалён, имя занесено
    в .gitignore. Попутно: файл с таким именем в корне мог ломать импорты
    стандартного модуля hashlib.

## Интеграция с каналом MAX (план: утренние бесплатные прогнозы)
- Бот публикует посты в канале штатно: тот же `POST /messages`, но с chat_id
  КАНАЛА (не user_id). Бот должен быть админом канала с правом «Публикация
  постов» — иначе 403 chat.denied.
- chat_id канала приходит событием `bot_added` при добавлении бота в канал —
  сохранить (план: .env → MAX_CHANNEL_CHAT_ID).
- Лимиты: до 4000 символов на пост, не более 2 сообщений/с в один канал —
  для одного утреннего поста в день несущественно.
- Диплинк-переход в бот: `https://max.ru/<ник_бота>?start=<метка>` (или
  inline-кнопка link). Метка приходит в bot_started — учёт переходов из поста.
- ВАЖНО: бот НЕ пишет первым в личку; читатель канала сам должен нажать
  «Начать» после перехода по ссылке. Воронка: пост → кнопка → старт бота →
  меню с платными опциями.
- Список подписчиков канала боту недоступен; рассылка — только тем, кто
  сам стартовал бота и дал marketing_consent=True (unsubscribed=False).
- Подписки канала: GET /subscriptions с токеном бота (запросы проверены).
- Реклама платных услуг в постах — с учётом правил модерации платформы MAX.
- Реализация (план): `scripts/channel_daily.py` — общий прогноз дня (транзиты
  дня без личных данных + опционально картинка карты дня), планировщик —
  cron на хосте или APScheduler в контейнере; в конце поста кнопка
  «Личный разбор →» с меткой start=daily_post.

## Команды быстрой справки (сервер)
- Выкатка: `cd /opt/natal-map-bot && git pull && docker compose up -d --build app`
- Логи: `docker compose logs -f app` (и `docker compose logs db`)
- Healthz: `curl -s https://aiastrobot.ru/healthz`
- Проверка синтаксиса после правок: `python3 -m py_compile main.py`
- Локально (Linux Mint, ~/natal-map-bot): правки → commit → push.

## Заглушки перед продакшеном
- POLICY_URL и PD_URL в main.py — заменить на реальные размещённые страницы
  (политика ПДн, текст согласия) — без этого согласие неполноценно.
- /stats пока без проверки «админ».

## Инфраструктурные грабли (уже решены, помнить)
- PostgreSQL в Docker: после перезагрузки контейнер db может не подняться →
  ConnectionRefusedError; лечится `docker compose up -d`, restart:
  unless-stopped стоит. Диагностика подключения: `docker compose ps`
  (жив ли db) и `docker compose logs db`. В контейнере app хост БД —
  сервисное имя `db` из compose, не 127.0.0.1.
- При ручной правке main.py следить: отступы (IndentationError), дубли веток
  elif message_callback, заглушки "..." вместо текстов (был RecursionError),
  дубли импортов (from scripts.svg import ... встречался дважды).
- Прямой запуск скриптов из scripts/ без -m падает с ModuleNotFoundError:
  No module named 'scripts' — решено bootstrap-блоком sys.path в шапке модулей.
- cairosvg не понимает var(--…): kerykeion modern-тема генерирует SVG с
  CSS-переменными; ValueError 'could not convert string to float: var(...)'
  или 'invalid literal for int() with base 16: ar' — значит vars не вычищены
  (лечение: remove_css_variables=True в svg.py + чистка в svg_to_png.py).

## Дорожная карта
1. ✅ Приём данных рождения: ДД.ММ.ГГГГ → время → город (geopy) — сделано;
   track("chart_generated") врезан после отправки PNG.
2. ✅ Ядро расчёта kerykeion: натальная карта (текст + SVG + PNG) — сделано;
   русификация отчётов через ru_labels.py — сделано.
3. ✅ Синастрия (текстовая): сводка совместимости + полный отчёт — сделано
   (scripts/synastry_report.py + FSM в main.py).
4. ✅ Персональный прогноз (транзиты к личной карте на «сейчас»/дату) —
   сделано (scripts/transit_report.py + FSM в main.py).
5. ✅ Публикация на GitHub (AGPL-3.0, README, чистая история) + прод на VPS
   (Docker Compose, nginx, certbot, aiastrobot.ru) — сделано.
6. Ежедневный прогноз по 12 знакам (daily horoscope): sun-sign транзиты к
   шаблонному Солнцу знака (см. раздел «Три вида прогнозов»), кэш на день,
   пункт меню с клавиатурой 12 знаков (или автоподстановка знака из
   сохранённой даты рождения), строка про Луну (moon phase) как общий фон.
7. Ежедневная рассылка: планировщик (asyncio-задача раз в минуту или
   APScheduler, отправка ~8:00 по МСК); рассылать ТОЛЬКО тем, у кого
   marketing_consent=True и unsubscribed=False; track("daily_sent").
8. Публикация в канал MAX: утренний общий прогноз бесплатно + ссылка на
   платные услуги (см. раздел «Интеграция с каналом MAX»); учёт переходов
   по метке start.
9. Платные услуги: ИИ-разбор расчётов через LLM API (для синастрии готов
   summary как контекст запроса); врезка track("paid", user_id, amount=...)
   после успешной оплаты и выдачи; лимиты бесплатных/анонимов через usage.
   Персональный прогноз на неделю — через TransitsTimeRangeFactory.
10. Переход на webhook-схему `/webhook/max` вместо long polling — пакет
    собирается; nginx уже проксирует домен, потребуется маршрут в конфиге.
11. Миграции Alembic вместо create_all.
12. Ограничения отказавшимися: unsubscribed не получает рассылки; маркетинг
    только при marketing_consent=True.
