import datetime as dt
import html
import json

from aiogram import Bot
from aiogram.types import (BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, ReplyKeyboardMarkup)
from aiogram.exceptions import TelegramBadRequest
from sqlalchemy import delete, select

from config import BACKUP_CHAT_ID, CURRENCY, TZ_OFFSET
from db import Notify, Order, OrderItem, Product, Session, dump_all, get_text

STATUS = {
    "new": "🆕 Новый",
    "accepted": "👍 Принят",
    "paid": "💰 Оплачен",
    "done": "✅ Выполнен",
    "canceled": "❌ Отменён",
}
PAY = {"cash": "💵 Наличные при встрече", "qr": "📱 QR-код", "card": "💳 Перевод на карту"}


def esc(t) -> str:
    return html.escape(str(t if t is not None else ""))


def ikb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows]
    )


def main_kb(admin: bool = False) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text="🛍 Каталог"), KeyboardButton(text="🛒 Корзина")],
        [KeyboardButton(text="📦 Мои заказы"), KeyboardButton(text="ℹ️ О магазине")],
        [KeyboardButton(text="💬 Связь с продавцом")],
    ]
    if admin:
        rows.append([KeyboardButton(text="💬 Чаты"), KeyboardButton(text="🔧 Админка")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def cancel_kb(text: str = "❌ Отменить оформление") -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=text)]], resize_keyboard=True)


async def edit_or_send(msg, text: str, kb=None) -> None:
    try:
        await msg.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:
        try:
            await msg.delete()
        except Exception:
            pass
        await msg.answer(text, reply_markup=kb)


def status_kb(oid: int, uid: int | None = None) -> InlineKeyboardMarkup:
    rows = [
        [("👍 Принят", f"st:{oid}:accepted"), ("💰 Оплачен", f"st:{oid}:paid")],
        [("✅ Выполнен", f"st:{oid}:done"), ("❌ Отменить", f"st:{oid}:canceled")],
    ]
    if uid:
        rows.append([("💬 Чат с клиентом", f"ch:open:{uid}")])
    return ikb(*rows)


async def order_card(oid: int):
    async with Session() as s:
        o = await s.get(Order, oid)
        items = (await s.scalars(select(OrderItem).where(OrderItem.order_id == oid))).all()
    if not o:
        return None
    who = f"{esc(o.name)}" + (f" (@{esc(o.username)})" if o.username else "")
    lines = [
        f"🧾 <b>Заказ #{o.id}</b> — {STATUS.get(o.status, o.status)}",
        f"👤 {who}",
        f"📞 {esc(o.phone)}",
        f"💳 {PAY.get(o.payment, o.payment)}",
        f"📍 {esc(o.place)}",
    ]
    if o.comment and o.comment != "-":
        lines.append(f"💬 {esc(o.comment)}")
    lines.append("")
    for it in items:
        v = f" ({esc(it.variant)})" if it.variant else ""
        lines.append(f"• {esc(it.title)}{v} × {it.qty} = {it.price * it.qty} {CURRENCY}")
    lines.append(f"\n<b>Итого: {o.total} {CURRENCY}</b>")
    return "\n".join(lines)


async def notify_subscribers(bot: Bot, product_ids) -> None:
    for pid in product_ids:
        async with Session() as s:
            p = await s.get(Product, pid)
            if not p or p.stock <= 0 or p.hidden:
                continue
            subs = (await s.scalars(select(Notify).where(Notify.product_id == pid))).all()
            await s.execute(delete(Notify).where(Notify.product_id == pid))
            await s.commit()
        for n in subs:
            try:
                await bot.send_message(
                    n.user_id, f"🔔 «{esc(p.title)}» снова в наличии!",
                    reply_markup=ikb([("Открыть товар", f"prod:{pid}")]),
                )
            except Exception:
                pass


async def make_backup() -> BufferedInputFile:
    data = await dump_all()
    raw = json.dumps(data, ensure_ascii=False, indent=2, default=str).encode()
    name = f"backup_{dt.datetime.now().strftime('%Y-%m-%d_%H%M')}.json"
    return BufferedInputFile(raw, filename=name)


# ---------- чаты ----------
# админ -> id клиента, чей чат у него сейчас открыт (чтобы показывать сообщения «вживую»)
OPEN: dict[int, int] = {}

KIND_LABEL = {
    "photo": "📷 Фото", "video": "🎥 Видео", "document": "📎 Файл", "voice": "🎤 Голосовое",
    "audio": "🎵 Аудио", "video_note": "⚪ Видеосообщение", "animation": "GIF",
    "sticker": "Стикер", "other": "📎 Вложение",
}
CAPTION_KINDS = {"photo", "video", "document", "voice", "audio", "animation"}


def fmt_time(t: dt.datetime) -> str:
    return (t + dt.timedelta(hours=TZ_OFFSET)).strftime("%d.%m %H:%M")


def extract(m):
    """(вид, текст, file_id) из сообщения любого типа."""
    text = m.text or m.caption or ""
    if m.photo:
        return "photo", text, m.photo[-1].file_id
    for kind in ("video", "document", "voice", "audio", "video_note", "animation", "sticker"):
        obj = getattr(m, kind, None)
        if obj:
            return kind, text, obj.file_id
    if m.text:
        return "text", text, None
    return "other", text, None


async def send_kind(bot: Bot, chat_id: int, kind: str, file_id: str, caption: str | None = None,
                    reply_markup=None):
    kw = {}
    if caption and kind in CAPTION_KINDS:
        kw["caption"] = caption
    if reply_markup:
        kw["reply_markup"] = reply_markup
    return await getattr(bot, f"send_{kind}")(chat_id, file_id, **kw)


async def deliver(bot: Bot, to: int, label: str, kind: str, text: str, file_id, kb=None):
    """Отправить сообщение собеседнику с подписью (label — HTML)."""
    if kind == "text":
        return await bot.send_message(to, f"{label}\n{esc(text)}", reply_markup=kb)
    if kind in CAPTION_KINDS and file_id:
        cap = f"{label}\n{esc(text)}" if text else label
        return await send_kind(bot, to, kind, file_id, cap, kb)
    if file_id:
        await bot.send_message(to, label)
        return await send_kind(bot, to, kind, file_id, None, kb)
    return await bot.send_message(to, f"{label}\n(это вложение не поддерживается)", reply_markup=kb)


async def backup_chat_id() -> int:
    v = (await get_text("backup_chat")).strip()
    return int(v) if v.lstrip("-").isdigit() else BACKUP_CHAT_ID
