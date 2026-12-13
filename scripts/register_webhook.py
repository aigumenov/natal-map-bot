import asyncio
import os

import httpx

from core.config import settings

BASE = settings.max_api_base
SECRET = os.getenv("MAX_WEBHOOK_SECRET", "")
WEBHOOK_URL = os.getenv("WEBHOOK_URL", "https://aiastrobot.ru/webhook/max")


async def main() -> None:
    async with httpx.AsyncClient(
        verify="/etc/ssl/certs/ca-certificates.crt", timeout=30,
    ) as c:
        r = await c.post(
            f"{BASE}/subscriptions",
            headers={"Authorization": settings.max_bot_token},
            json={
                "url": WEBHOOK_URL,
                "update_types": ["message_created", "message_callback", "bot_started"],
                "secret": SECRET,
            },
        )
        r.raise_for_status()
        print("подписка создана:", r.json())


if __name__ == "__main__":
    asyncio.run(main())
