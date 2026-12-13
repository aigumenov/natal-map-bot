# Навык: контекст проекта natal-map-bot (обновлено 2026-12-12)

## Суть проекта
Чат-бот на платформе MAX.ru (мессенджер MAX, API platform-api2.max.ru), услуга —
натальная карта и предсказания. Python 3.12, стек: SQLAlchemy async + asyncpg +
PostgreSQL (Docker Compose, сервис db), httpx, kerykeion (астроядро, впереди),
geopy, внешние LLM через API (план). Проект: ~/natal-map-bot на машине TB250-BTC,
venv «natal-map-bot». Запуск: `python3 main.py`; база поднимается
`docker compose up -d` (в compose стоит `restart: unless-stopped`).

## Структура проекта
- `main.py` — обработчик апдейтов, все клавиатуры, тексты, работа с базой.
- `adapters/max/polling.py` — MaxPollingClient: long polling (updates?timeout=30,
  update_types=message_created,bot_started,message_callback), метод send_message
  (вызывает raise_for_status — падение отправки = исключение), answer_callback.
- `core/db/engine.py` — SessionFactory, `_engine` (async engine).
- `core/db/models/__init__.py` — модели Base, User, Consent, Chart, Calculation,
  Usage, Payment, StatsEvent. ВАЖНО: классы объявлены сверху вниз; новый класс
  дописывать В КОНЕЦ файла (ошибка NameError: Base not defined — уже была).
- `core/stats.py` — обезличенная статистика (track, daily_report, daily_hash).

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
  DISTINCT). track(): bot_started (после send_home в обеих ветках запуска),
  consent (после save_consent+приветствия), chart_generated и paid (зарезервированы,
  врезки появятся с модулями генерации).
- stats.py глотает свои ошибки с логом — статистика не роняет бота.

## Формат кнопок MAX
{"type":"inline_keyboard","payload":{"buttons":[[{"type":"callback","text":...,
"payload":...}], [{"type":"link","text":...,"url":...}]]}} — внутренний список =
ряд кнопок. Payload-соглашение: menu:*, consent:*, delete:*.

## Заглушки перед продакшеном
- POLICY_URL и PD_URL в main.py — заменить на реальные размещённые страницы
  (политика ПДн, текст согласия) — без этого согласие неполноценно.
- /stats пока без проверки «админ».

## Инфраструктурные грабли (уже решены, помнить)
- При перезагрузке машины PostgreSQL не поднимается → ConnectionRefusedError
  127.0.0.1:5432: лечится docker compose up -d; restart: unless-stopped добавлен.
- При ручной правке main.py следить: отступы (IndentationError), дубли веток
  elif message_callback, заглушки "..." вместо текстов (был RecursionError).

## Дорожная карта — следующие шаги
1. Приём данных рождения: ДД.ММ.ГГГГ → время → город (geopy) — врезка
   track("chart_generated") после успешной генерации и отправки карты.
2. Ядро расчёта kerykeion: натальная карта, далее синастрия (XML-разбор
   по астрологическим гипотезам, LLM через API, стоимость токенов — Yandex API).
3. Платные услуги: врезка track("paid", user_id, amount=...) после успешной
   оплаты и выдачи; лимиты бесплатных/анонимов через usage.
4. Миграции Alembic вместо create_all; публикация на GitHub; развёртывание
   в Яндекс Облаке.
5. Ограничения отказавшимися: unsubscribed не получает рассылки; маркетинг
   только при marketing_consent=True.
