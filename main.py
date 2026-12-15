import asyncio
import logging
import time

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import ErrorEvent
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiohttp import web

import admin
import user
from common import backup_chat_id, esc, make_backup
from config import ADMIN_IDS, BASE_URL, BOT_TOKEN, PORT, WEBHOOK_SECRET
from db import init_db
from storage import DbStorage

logging.basicConfig(level=logging.INFO)


async def backup_loop(bot: Bot):
    while True:
        await asyncio.sleep(24 * 3600)
        try:
            cid = await backup_chat_id()
            if not cid:
                continue
            await bot.send_document(cid, await make_backup(), caption="💾 Авто-бэкап")
        except Exception:
            logging.exception("backup failed")


_last_err: dict[str, float] = {}


async def on_error(event: ErrorEvent, bot: Bot):
    """Любая ошибка в обработчике: пишем в лог и коротко сообщаем админам (не чаще раза в минуту)."""
    e = event.exception
    logging.error("Update error: %r", e, exc_info=e)
    key = f"{type(e).__name__}:{str(e)[:80]}"
    if time.time() - _last_err.get(key, 0) < 60:
        return True
    _last_err[key] = time.time()
    for aid in ADMIN_IDS:
        try:
            await bot.send_message(aid, f"⚠️ Ошибка бота: <code>{esc(type(e).__name__)}: {esc(str(e))[:300]}</code>")
        except Exception:
            pass
    return True


async def on_startup(bot: Bot, dispatcher: Dispatcher):
    await init_db()
    if BASE_URL:
        await bot.set_webhook(
            f"{BASE_URL}/webhook",
            secret_token=WEBHOOK_SECRET,
            allowed_updates=dispatcher.resolve_used_update_types(),
        )
    else:
        await bot.delete_webhook()
    asyncio.create_task(backup_loop(bot))


def build():
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=DbStorage())
    dp.errors.register(on_error)
    dp.include_router(admin.router)
    dp.include_router(user.router)
    dp.startup.register(on_startup)
    return bot, dp


def main():
    bot, dp = build()
    if BASE_URL:
        app = web.Application()
        app.router.add_get("/health", lambda r: web.Response(text="ok"))
        SimpleRequestHandler(dp, bot, secret_token=WEBHOOK_SECRET).register(app, path="/webhook")
        setup_application(app, dp, bot=bot)
        web.run_app(app, host="0.0.0.0", port=PORT)
    else:
        asyncio.run(dp.start_polling(bot))


if __name__ == "__main__":
    main()
