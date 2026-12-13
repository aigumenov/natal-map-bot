import asyncio
import logging
import pathlib

import httpx

from core.config import settings

log = logging.getLogger("max.polling")

CA_BUNDLE = pathlib.Path("/etc/ssl/certs/ca-certificates.crt")

UPDATE_TYPES = ["message_created", "bot_started", "message_callback"]


class MaxPollingClient:
    def __init__(self) -> None:
        self._client = httpx.AsyncClient(
            base_url=settings.max_api_base,
            headers={"Authorization": settings.max_bot_token},
            timeout=httpx.Timeout(60, read=60),
            verify=str(CA_BUNDLE),
        )
        self._marker: int | None = None

    async def run(self, on_update) -> None:
        """Бесконечный цикл: забираем обновления и отдаём их обработчику."""
        while True:
            try:
                params: dict = {"timeout": 30, "update_types": ",".join(UPDATE_TYPES)}
                if self._marker is not None:
                    params["marker"] = self._marker
                resp = await self._client.get("/updates", params=params)
                resp.raise_for_status()
                data = resp.json()
                self._marker = data.get("marker")
                for update in data.get("updates", []):
                    try:
                        await on_update(update)
                    except Exception:
                        log.exception("ошибка обработки апдейта")
            except httpx.HTTPStatusError as exc:
                log.error("MAX API error %s: %s", exc.response.status_code, exc.response.text)
                await asyncio.sleep(5)
            except httpx.HTTPError as exc:
                log.warning("network error: %s", exc)
                await asyncio.sleep(5)

    async def send_message(self, chat_id: int | None = None, user_id: int | None = None,
                           text: str = "", attachments: list | None = None) -> None:
        params: dict = {}
        if chat_id is not None:
            params["chat_id"] = chat_id
        elif user_id is not None:
            params["user_id"] = user_id
        else:
            log.warning("send_message: нет ни chat_id, ни user_id — некуда отправлять")
            return
        body: dict = {"text": text[:4000]}
        if attachments:
            body["attachments"] = attachments
        resp = await self._client.post("/messages", params=params, json=body)
        resp.raise_for_status()

    async def answer_callback(self, callback_id: str,
                              notification: str | None = None,
                              message: dict | None = None) -> None:
        body: dict = {}
        if notification:
            body["notification"] = notification
        if message:
            body["message"] = message
        resp = await self._client.post(
            "/answers",
            params={"callback_id": callback_id},
            json=body,
        )
        resp.raise_for_status()
