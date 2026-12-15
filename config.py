import os


def _db_url(u: str) -> str:
    if u.startswith("postgres://"):
        u = "postgresql+asyncpg://" + u[len("postgres://"):]
    elif u.startswith("postgresql://"):
        u = "postgresql+asyncpg://" + u[len("postgresql://"):]
    u = u.replace("sslmode=", "ssl=")
    if u.startswith("postgresql+asyncpg://"):
        if "prepared_statement_cache_size=" not in u:
            u += ("&" if "?" in u else "?") + "prepared_statement_cache_size=0"
    u = u.replace("&channel_binding=require", "").replace("channel_binding=require&", "")
    return u


BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x}
DATABASE_URL = _db_url(os.getenv("DATABASE_URL") or "sqlite+aiosqlite:///shop.db")
BASE_URL = (os.getenv("RENDER_EXTERNAL_URL") or os.getenv("BASE_URL") or "").rstrip("/")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "shop-bot-secret-change-me")
BACKUP_CHAT_ID = int(os.getenv("BACKUP_CHAT_ID") or 0)
PORT = int(os.getenv("PORT", "8080"))
SHOP_NAME = os.getenv("SHOP_NAME", "Мой магазин")
CURRENCY = "₽"
TZ_OFFSET = int(os.getenv("TZ_OFFSET", "3"))  # часовой пояс для времени в чатах (3 = Москва)
