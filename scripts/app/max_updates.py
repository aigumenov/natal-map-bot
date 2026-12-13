import logging

from app import max_client

log = logging.getLogger("max_updates")

# ВАЖНО: сверьте названия полей (update_type, message.id и т.п.)
# с актуальным разделом webhook-обновлений в документации MAX —
# ниже типовая схема, от которой отталкиваемся.
async def dispatch_update(update: dict):
    try:
        update_type = update.get("update_type")
        payload = update.get("payload", {})

        if update_type == "message_created":
            message = payload.get("message", {})
            chat_id = (message.get("recipient") or {}).get("chat_id")
            text = (message.get("body") or {}).get("text", "")
            if chat_id is None:
                return
            await _handle_message(chat_id, text)

        elif update_type == "message_callback":
            # Нажатие кнопки меню: payload содержит callback_id и кнопку
            chat_id = (payload.get("message") or {}).get("recipient", {}).get("chat_id")
            button = payload.get("button") or {}
            if chat_id is None:
                return
            await _handle_callback(chat_id, button)

        else:
            log.info("неподдерживаемый тип обновления: %s", update_type)
    except Exception:
        # Логируем с трейсбеком: ретраи MAX не спасут, если падает логика
        log.exception("ошибка обработки update")

# ВАШ КОД: ниже — мост к существующей логике из main.py.
# Схема «меню → зарегистрирован? → согласие на ПДн → выбор функции»
# переносится сюда как есть; вместо цикла polling — один вызов.
async def _handle_message(chat_id: int, text: str):
    reply = await route_text_message(text)   # ваш роутер: приветствие, меню, команды
    if reply:
        await max_client.send_message(chat_id, reply)

async def _handle_callback(chat_id: int, button: dict):
    reply = await route_callback(button)     # ваш обработчик нажатий меню
    if reply:
        await max_client.send_message(chat_id, reply)
