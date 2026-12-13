import os, httpx

MAX_API = "https://botapi.max.ru"
TOKEN = os.environ["MAX_BOT_TOKEN"]
MAX_LEN = 4000  # лимит сообщения в MAX

async def send_message(chat_id: int, text: str):
    # Длинные отчёты режем на части по 4000 символов
    for chunk_start in range(0, len(text), MAX_LEN):
        chunk = text[chunk_start:chunk_start + MAX_LEN]
        async with httpx.AsyncClient(timeout=30) as client:
            # ВАШ КОД: если в polling.py уже есть рабочая функция отправки —
            # используйте её, чтобы не дублировать ручки API
            await client.post(
                f"{MAX_API}/messages",
                params={"access_token": TOKEN},
                json={"chat_id": chat_id, "text": chunk},
            )
