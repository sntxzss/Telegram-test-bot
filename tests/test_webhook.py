import asyncio
from datetime import UTC, datetime

from aiohttp.test_utils import TestClient, TestServer

from app.main import build_webhook_app, webhook_secret
from tests.conftest import CLIENT_ID


def _update(text: str) -> dict:
    return {
        "update_id": 1,
        "message": {
            "message_id": 1,
            "date": int(datetime.now(UTC).timestamp()),
            "chat": {"id": CLIENT_ID, "type": "private"},
            "from": {"id": CLIENT_ID, "is_bot": False, "first_name": "Іван"},
            "text": text,
            "entities": [{"type": "bot_command", "offset": 0, "length": len(text)}],
        },
    }


async def test_webhook_accepts_only_telegram_secret(bot, dp, settings, tg):
    app, path = build_webhook_app(bot, dp, settings)
    async with TestClient(TestServer(app)) as http:
        assert await (await http.get("/")).text() == "OK"

        bad = await http.post(path, json=_update("/start"), headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"})
        assert bad.status == 401
        assert not tg.sent()

        ok = await http.post(
            path, json=_update("/start"), headers={"X-Telegram-Bot-Api-Secret-Token": webhook_secret(settings)}
        )
        assert ok.status == 200
        for _ in range(50):  # the update is processed in the background
            if tg.sent(CLIENT_ID):
                break
            await asyncio.sleep(0.05)
        assert any("Вітаємо" in t for t in tg.sent(CLIENT_ID))
    assert settings.bot_token.get_secret_value() not in path
