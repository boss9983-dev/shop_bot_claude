import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application
from aiohttp import web

import admin
import user
from common import make_backup
from config import BACKUP_CHAT_ID, BASE_URL, BOT_TOKEN, PORT, WEBHOOK_SECRET
from db import init_db

logging.basicConfig(level=logging.INFO)


async def backup_loop(bot: Bot):
    while True:
        await asyncio.sleep(24 * 3600)
        if not BACKUP_CHAT_ID:
            continue
        try:
            await bot.send_document(BACKUP_CHAT_ID, await make_backup(), caption="💾 Авто-бэкап")
        except Exception:
            logging.exception("backup failed")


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
    dp = Dispatcher(storage=MemoryStorage())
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
