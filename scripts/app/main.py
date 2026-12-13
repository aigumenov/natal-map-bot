import os, hmac

from fastapi import FastAPI, Request, HTTPException, BackgroundTasks
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.max_updates import dispatch_update

MAX_WEBHOOK_SECRET = os.environ["MAX_WEBHOOK_SECRET"]
VK_CONFIRM_TOKEN = os.environ.get("VK_CONFIRM_TOKEN", "")

app = FastAPI()

def _secret_ok(header_value: str, expected: str) -> bool:
    return bool(header_value) and hmac.compare_digest(header_value, expected)

@app.post("/webhook/max")
async def webhook_max(request: Request, background: BackgroundTasks):
    # Проверка secret-заголовка: не совпало — отклоняем
    if not _secret_ok(request.headers.get("X-Max-Bot-Api-Secret", ""), MAX_WEBHOOK_SECRET):
        raise HTTPException(status_code=403, detail="bad secret")

    update = await request.json()
    # Тяжёлое (рендер карты, LLM) — в фоновую задачу,
    # чтобы вернуть 200 за секунды и не собрать ретраи от MAX
    background.add_task(dispatch_update, update)
    return JSONResponse({"ok": True})

@app.post("/webhook/vk")
async def webhook_vk(request: Request, background: BackgroundTasks):
    body = await request.json()
    # VK-подтверждение сервера: первый запрос после подключения
    if body.get("type") == "confirmation":
        return JSONResponse(VK_CONFIRM_TOKEN)
    if not _secret_ok(request.headers.get("X-VK-Secret", ""), os.environ["VK_SECRET"]):
        raise HTTPException(status_code=403)
    background.add_task(dispatch_vk_update, body)  # заглушка, наполним при подключении ВК
    return JSONResponse({"ok": True})

# Статика заглушки: /policy и /consent закрывают POLICY_URL и PD_URL
app.mount("/", StaticFiles(directory="static", html=True), name="static")
