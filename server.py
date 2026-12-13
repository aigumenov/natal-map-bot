import hmac
import logging
import os
from collections import deque

from fastapi import FastAPI, HTTPException, Request, BackgroundTasks
from fastapi.responses import JSONResponse

from main import handle_update                    # вся ваша логика остаётся в main.py
from adapters.max.polling import MaxPollingClient # клиент переиспользуем: send_message,
                                                  # answer_callback, _client для аплоадов

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("webhook")

SECRET = os.getenv("MAX_WEBHOOK_SECRET", "")

app = FastAPI()
client = MaxPollingClient()   # run() НЕ вызываем — только отправка ответов


# Ретраи MAX: одно и то же событие может прийти повторно,
# поэтому дедупликация по (тип, timestamp, mid/callback_id)
_seen: set = set()
_seen_order: deque = deque(maxlen=4096)


def _is_duplicate(update: dict) -> bool:
    msg = update.get("message") or {}
    mid = (msg.get("body") or {}).get("mid") if isinstance(msg, dict) else None
    cb_id = (update.get("callback") or {}).get("callback_id")
    key = (update.get("update_type"), update.get("timestamp"), mid, cb_id)
    if key in _seen:
        return True
    _seen.add(key)
    _seen_order.append(key)
    while len(_seen_order) > 4096:
        _seen.discard(_seen_order.popleft())
    return False


async def _safe_handle(update: dict) -> None:
    try:
        await handle_update(update, client)
    except Exception:
        log.exception("ошибка обработки update")


@app.post("/webhook/max")
async def webhook_max(request: Request, background: BackgroundTasks):
    got = request.headers.get("X-Max-Bot-Api-Secret", "")
    if not SECRET or not (got and hmac.compare_digest(got, SECRET)):
        raise HTTPException(status_code=403, detail="bad secret")

    try:
        update = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="bad json")

    if not isinstance(update, dict) or "update_type" not in update:
        raise HTTPException(status_code=400, detail="not an Update")

    if _is_duplicate(update):
        return JSONResponse({"ok": True, "duplicate": True})

    # Тяжёлое (геокодер, kerykeion, PNG) — в фоне: отвечаем 200 за секунды,
    # иначе MAX начнёт ретраить, а пользователь получит дубли ответов
    background.add_task(_safe_handle, update)
    return JSONResponse({"ok": True})


@app.post("/webhook/vk")
async def webhook_vk(request: Request):
    # заглушка под будущий канал ВК — наполним при подключении
    return JSONResponse({"ok": True})


@app.get("/healthz")
async def healthz():
    return {"ok": True}
