# Навык: контекст проекта natal-map-bot (обновлено 2026-12-13)

## Суть проекта
Чат-бот на платформе MAX.ru (мессенджер MAX, API platform-api2.max.ru), услуга —
натальная карта и предсказания. Python 3.12, стек: SQLAlchemy async + asyncpg +
PostgreSQL (Docker Compose, сервис db), httpx, kerykeion (астроядро), geopy,
timezonefinder, cairosvg (конвертация карты в PNG), внешние LLM через API (план).
Проект: ~/natal-map-bot на машине TB250-BTC, venv «natal-map-bot».
Запуск: `python3 main.py`; база поднимается `docker compose up -d`
(в compose стоит `restart: unless-stopped`).

## Структура проекта
- `main.py` — обработчик апдейтов, все клавиатуры, тексты, работа с базой,
  отправка файлов (`upload_file_to_max`, `send_file_to_max`), FSM-флоу
  генерации карты (`process_svg_input`, шаги date → time → city).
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
- `scripts/current_time_report.py` — прогноз на сейчас / на произвольный момент;
  консольный режим с проверкой ввода + функции для бота (parse_moment,
  build_current_time_report, generate_report_text).
- `scripts/svg.py` — генерация натальной карты в SVG (kerykeion ChartDrawer),
  сохранение в `scripts/svg_output/`.
- `scripts/svg_to_png.py` — конвертация SVG → PNG (и JPG про запас).
- `scripts/ru_labels.py` — ЕДИНАЯ точка русификации: словари терминов,
  `russify_text()` для английских отчётов kerykeion, выравнивание таблиц.
- Правки прямых запусков скриптов: файлы в scripts/ запускаются и напрямую
  (`python3 scripts/…`), и как модуль (`python3 -m scripts.…`); в шапке
  модулей, импортирующих `scripts.*`, стоит bootstrap: при прямом запуске
  корень проекта добавляется в sys.path.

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
  линии карты). Зависимости: `pip install cairosvg` + `sudo apt install libcairo2`.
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
  поведение, не баг).
- Вложенные HTTP-запросы загрузки идут через `client._client` (там настроен
  CA-сертификат и Authorization); если _client нет — создаётся свой httpx
  с системным CA.

## Русификация отчётов через ru_labels.py
Модуль: `scripts/ru_labels.py` — единая точка перевода. ПРАВИЛО ПРОЕКТА:
любые правки перевода вносятся ТОЛЬКО сюда, в словари модуля; тексты
генераторов (natal_report.py, current_time_report.py) словари не дублируют.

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

Не переводится намеренно: Placidus, часовые пояса (Europe/Moscow),
коды стран (RU); город в демо-запуске печатается латиницей, в боте geocode
возвращает русский адрес (language="ru").

## Схема БД (ключевое)
- users: platform='max', messenger_user_id (строка!), display_name,
  marketing_consent, unsubscribed, anon_mode (bool, добавлена ALTER TABLE).
- consents: user_id FK→users (CASCADE), consent_type='pd_consent',
  doc_version=CONSENT_VERSION='1.0'.
- usage: ПЕРСОНАЛЬНЫЕ лимиты (не для статистики).
- stats_events: ОБЕЗЛИЧЕННАЯ статистика — event (bot_started | consent |
  chart_generated | paid), day_hash (sha256(salt+user_id+дата)[:16] — уникальный
  пользователь внутри суток без хранения id), amount (только paid), created_at.
  Принцип: track() вызывать ПОСЛЕ успешной отправки/генерации.
- FK с ondelete=CASCADE — удаление пользователя стирает все его строки.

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

## Меню функций и FSM
- Каталог ASTRO_FUNCTIONS в main.py — пополняется одной строкой:
  сейчас natal, natal_svg, current_time; синастрия закомментирована на будущее.
- Меню делится на «🆓 Бесплатные функции» и «💰 Платные функции» (payload
  func:<fid>:free|paid); платные — расчёт + ИИ-разбор (пока ai_analysis_stub).
- FSM генерации карты: `_flow[user_id] = {fid, mode, step, birth}`;
  шаги date (ДД.ММ.ГГГГ) → time (ЧЧ:ММ или «не знаю» → 12:00 + пометка
  unknown_time) → city (geopy + timezonefinder). Ввод «отмена» в любом шаге —
  выход в главное меню.
- Сводка карты: Солнце, Луна, Асцендент с эмодзи знаков и градусами —
  через ru_labels (ru, sign_emoji); ниже — полный отчёт russify_text().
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

## Заглушки перед продакшеном
- POLICY_URL и PD_URL в main.py — заменить на реальные размещённые страницы
  (политика ПДн, текст согласия) — без этого согласие неполноценно.
- /stats пока без проверки «админ».

## Инфраструктурные грабли (уже решены, помнить)
- При перезагрузке машины PostgreSQL не поднимается → ConnectionRefusedError
  127.0.0.1:5432: лечится docker compose up -d; restart: unless-stopped добавлен.
- При ручной правке main.py следить: отступы (IndentationError), дубли веток
  elif message_callback, заглушки "..." вместо текстов (был RecursionError),
  дубли импортов (from scripts.svg import ... встречался дважды).
- Прямой запуск скриптов из scripts/ без -m падает с ModuleNotFoundError:
  No module named 'scripts' — решено bootstrap-блоком sys.path в шапке модулей.
- cairosvg не понимает var(--…): kerykeion modern-тема генерирует SVG с
  CSS-переменными;ValueError 'could not convert string to float: var(...)'
  или 'invalid literal for int() with base 16: ar' — значит vars не вычищены
  (лечение: remove_css_variables=True в svg.py + чистка в svg_to_png.py).

## Дорожная карта
1. ✅ Приём данных рождения: ДД.ММ.ГГГГ → время → город (geopy) — сделано;
   track("chart_generated") врезан после отправки PNG.
2. ✅ Ядро расчёта kerykeion: натальная карта (текст + SVG + PNG) — сделано;
   русификация отчётов через ru_labels.py — сделано. Далее: синастрия
   (XML-разбор по астрологическим гипотезам, LLM через API, стоимость
   токенов — Yandex API).
3. Платные услуги: врезка track("paid", user_id, amount=...) после успешной
   оплаты и выдачи; лимиты бесплатных/анонимов через usage.
4. Миграции Alembic вместо create_all; публикация на GitHub; развёртывание
   в Яндекс Облаке.
5. Ограничения отказавшимися: unsubscribed не получает рассылки; маркетинг
   только при marketing_consent=True.
