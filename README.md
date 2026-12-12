# Бот-магазин (aiogram 3)

Каталог с вложенными категориями, корзина, оформление (наличные / QR / карта, встреча),
чат клиент ↔ продавец внутри бота, админка прямо в Telegram, рассылка, статистика, бэкап в закрытый канал.

## Что понадобится
1. Токен бота от @BotFather.
2. Ваш Telegram ID (бот @userinfobot) — и ID других админов.
3. Бесплатная база Postgres: https://neon.tech (скопируйте Connection string). Без неё товары пропадут при перезапуске Render!
4. (по желанию) закрытый канал для бэкапов: создайте канал, добавьте бота админом, ID канала вида -100123... (узнать через @userinfobot, переслав пост из канала).

## Деплой на Render
1. Залейте папку в приватный репозиторий GitHub (файл .env НЕ коммитить).
2. Render → New → Blueprint (или Web Service) → выберите репозиторий. Регион Frankfurt, тариф Free.
   Build: `pip install -r requirements.txt`, Start: `python main.py`, Health check: `/health`.
3. В Environment Variables добавьте: BOT_TOKEN, ADMIN_IDS (через запятую), DATABASE_URL, BACKUP_CHAT_ID, SHOP_NAME.
4. UptimeRobot → New monitor → HTTP(s) → URL `https://<ваш-сервис>.onrender.com/health`, интервал 5 минут.

## Как пользоваться
Админ пишет боту `/admin`: товары, категории, заказы, рассылка, статистика, тексты (приветствие, условия, реквизиты QR/карты), бэкап.
Сообщения клиентов из чата приходят админу; чтобы ответить — сделайте **reply** на сообщение бота.

## Локальный запуск
`pip install -r requirements.txt`, задайте переменные из .env.example, `python main.py` (без RENDER_EXTERNAL_URL работает через polling, база — SQLite).
