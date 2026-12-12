import datetime as dt
import html
import json

from aiogram import Bot
from aiogram.types import (BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
                           KeyboardButton, ReplyKeyboardMarkup)
from aiogram.exceptions import TelegramBadRequest
from sqlalchemy import delete, select

from config import CURRENCY
from db import Notify, Order, OrderItem, Product, Session, dump_all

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


def main_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🛍 Каталог"), KeyboardButton(text="🛒 Корзина")],
            [KeyboardButton(text="📦 Мои заказы"), KeyboardButton(text="ℹ️ О магазине")],
            [KeyboardButton(text="💬 Связь с продавцом")],
        ],
        resize_keyboard=True,
    )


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


def status_kb(oid: int) -> InlineKeyboardMarkup:
    return ikb(
        [("👍 Принят", f"st:{oid}:accepted"), ("💰 Оплачен", f"st:{oid}:paid")],
        [("✅ Выполнен", f"st:{oid}:done"), ("❌ Отменить", f"st:{oid}:canceled")],
    )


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
