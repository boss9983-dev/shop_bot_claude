from aiogram import F, Router
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InputMediaPhoto, KeyboardButton, Message,
                           ReplyKeyboardMarkup)
from sqlalchemy import delete, func, select

from common import (KIND_LABEL, OPEN, PAY, STATUS, cancel_kb, deliver, edit_or_send, esc,
                    extract, ikb, main_kb, notify_subscribers, order_card, status_kb)
from config import ADMIN_IDS, CURRENCY
from db import (CartItem, Category, ChatMsg, Notify, Order, OrderItem, Product, Session, User,
                get_text)

router = Router()
CANCEL = {"❌ Отменить оформление", "⬅️ Выйти из чата"}
CARD_PAGE = 5


class Checkout(StatesGroup):
    name = State()
    phone = State()
    payment = State()
    place = State()
    comment = State()


class Chat(StatesGroup):
    active = State()


def kb_for(uid: int):
    return main_kb(uid in ADMIN_IDS)


async def to_menu(m: Message, state: FSMContext, text: str = "Главное меню 👇"):
    await state.clear()
    OPEN.pop(m.from_user.id, None)
    await m.answer(text, reply_markup=kb_for(m.from_user.id))


# ---------- старт и меню ----------
@router.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    OPEN.pop(m.from_user.id, None)
    u = m.from_user
    async with Session() as s:
        row = await s.get(User, u.id)
        if row:
            row.username, row.name = u.username, u.full_name
        else:
            s.add(User(id=u.id, username=u.username, name=u.full_name))
        await s.commit()
    await m.answer(await get_text("welcome"), reply_markup=kb_for(u.id))


@router.message(Command("id"))
async def my_id(m: Message):
    await m.answer(f"Ваш Telegram ID: <code>{m.from_user.id}</code>")


@router.message(StateFilter("*"), F.text.in_(CANCEL))
async def cancel(m: Message, state: FSMContext):
    await to_menu(m, state)


@router.message(StateFilter("*"), F.text == "🛍 Каталог")
async def catalog(m: Message, state: FSMContext):
    await state.clear()
    await show_cat(m, 0)


@router.message(StateFilter("*"), F.text == "🛒 Корзина")
async def cart_btn(m: Message, state: FSMContext):
    await state.clear()
    await show_cart(m, m.from_user.id)


@router.message(StateFilter("*"), F.text == "📦 Мои заказы")
async def my_orders(m: Message, state: FSMContext):
    await state.clear()
    async with Session() as s:
        orders = (await s.scalars(
            select(Order).where(Order.user_id == m.from_user.id).order_by(Order.id.desc()).limit(10)
        )).all()
    if not orders:
        return await m.answer("У вас пока нет заказов.")
    await m.answer(
        "📦 <b>Ваши заказы:</b>",
        reply_markup=ikb(*[[(f"#{o.id} · {STATUS.get(o.status)} · {o.total} {CURRENCY}", f"order:{o.id}")]
                           for o in orders]),
    )


CANCELLABLE = ("new", "accepted")


@router.callback_query(F.data.startswith("order:"))
async def order_view(c: CallbackQuery):
    oid = int(c.data.split(":")[1])
    text = await order_card(oid)
    async with Session() as s:
        o = await s.get(Order, oid)
    if not o or o.user_id != c.from_user.id:
        return await c.answer("Заказ не найден", show_alert=True)
    kb = ikb([("❌ Отменить заказ", f"ucancel:{oid}")]) if o.status in CANCELLABLE else None
    await c.message.answer(text, reply_markup=kb)
    await c.answer()


@router.callback_query(F.data.startswith("ucancel:"))
async def ucancel(c: CallbackQuery):
    oid = int(c.data.split(":")[1])
    try:
        await c.message.edit_reply_markup(reply_markup=ikb(
            [("✅ Да, отменить", f"ucancelyes:{oid}"), ("↩️ Нет", "noop")]))
    except Exception:
        pass
    await c.answer("Точно отменить заказ?")


@router.callback_query(F.data.startswith("ucancelyes:"))
async def ucancel_yes(c: CallbackQuery):
    oid = int(c.data.split(":")[1])
    restock = set()
    async with Session() as s:
        o = await s.get(Order, oid)
        if not o or o.user_id != c.from_user.id:
            return await c.answer("Заказ не найден", show_alert=True)
        if o.status not in CANCELLABLE:
            return await c.answer("Этот заказ уже нельзя отменить здесь, напишите продавцу", show_alert=True)
        items = (await s.scalars(select(OrderItem).where(OrderItem.order_id == oid))).all()
        for it in items:
            p = await s.get(Product, it.product_id)
            if p:
                p.stock += it.qty
                restock.add(p.id)
        o.status = "canceled"
        s.add(ChatMsg(user_id=o.user_id, sender="system", kind="text", seen=False,
                      text=f"❌ Клиент отменил заказ #{oid}"))
        await s.commit()
    try:
        await c.message.edit_text(await order_card(oid))
    except Exception:
        pass
    await c.answer("Заказ отменён")
    for aid in ADMIN_IDS:
        try:
            await c.bot.send_message(aid, f"❌ Клиент отменил заказ #{oid}",
                                     reply_markup=ikb([("💬 Открыть чат", f"ch:open:{c.from_user.id}")]))
        except Exception:
            pass
    if restock:
        await notify_subscribers(c.bot, restock)


@router.callback_query(F.data == "noop")
async def noop(c: CallbackQuery):
    await c.answer()


@router.message(StateFilter("*"), F.text == "ℹ️ О магазине")
async def about(m: Message, state: FSMContext):
    await state.clear()
    text = f"{await get_text('about')}\n\n{await get_text('contacts')}"
    await m.answer(text, reply_markup=ikb([("📜 Условия", "terms")]))


@router.callback_query(F.data == "terms")
async def terms(c: CallbackQuery):
    await c.message.answer(await get_text("terms"))
    await c.answer()


# ---------- каталог (витрина с карточками) ----------
def card_caption(p: Product) -> str:
    if p.old_price and p.old_price > p.price:
        price = f"<s>{p.old_price}</s> → <b>{p.price} {CURRENCY}</b> 🔥"
    else:
        price = f"<b>{p.price} {CURRENCY}</b>"
    stock = "✅ В наличии" if p.stock > 0 else "❌ Нет в наличии"
    desc = esc(p.description[:90]) + ("…" if len(p.description) > 90 else "")
    return f"<b>{esc(p.title)}</b>\n{desc}\n\n💰 {price}\n{stock}".replace("\n\n\n", "\n\n")


def card_kb(p: Product):
    row = [("👀 Подробнее", f"prod:{p.id}")]
    if p.stock > 0 and not p.variant_list:
        row.append(("🛒 В корзину", f"add:{p.id}:-1"))
    return ikb(row)


SALE = -1


def prod_where(cid: int):
    cond = [Product.hidden.is_(False)]
    if cid == SALE:
        cond += [Product.old_price.is_not(None), Product.old_price > Product.price]
    else:
        cond.append(Product.category_id == cid)
    return cond


async def send_cards(msg: Message, cid: int, offset: int = 0):
    async with Session() as s:
        total = await s.scalar(select(func.count()).select_from(Product).where(*prod_where(cid)))
        prods = (await s.scalars(
            select(Product).where(*prod_where(cid))
            .order_by(Product.stock <= 0, Product.id.desc()).offset(offset).limit(CARD_PAGE)
        )).all()
    for p in prods:
        photos, cap, kb = p.photo_list, card_caption(p), card_kb(p)
        try:
            if photos:
                await msg.answer_photo(photos[0], caption=cap, reply_markup=kb)
            else:
                await msg.answer(cap, reply_markup=kb)
        except Exception:
            await msg.answer(cap, reply_markup=kb)
    shown = offset + len(prods)
    if shown < total:
        await msg.answer(f"Показано {shown} из {total}",
                         reply_markup=ikb([("➡️ Показать ещё", f"more:{cid}:{shown}")]))


async def show_cat(msg: Message, cid: int, edit: bool = False):
    async with Session() as s:
        cat = await s.get(Category, cid) if cid > 0 else None
        subs = (await s.scalars(
            select(Category).where(Category.parent_id == (cid or None)).order_by(Category.name)
        )).all() if cid >= 0 else []
        n_prods = await s.scalar(select(func.count()).select_from(Product).where(*prod_where(cid))) if cid != 0 else 0
        has_sale = cid == 0 and bool(await s.scalar(
            select(func.count()).select_from(Product).where(*prod_where(SALE))))
    rows = [[(f"📁 {c.name}", f"cat:{c.id}")] for c in subs]
    if has_sale:
        rows.insert(0, [("🔥 Скидки", f"cat:{SALE}")])
    if cid:
        back = 0 if cid == SALE else ((cat.parent_id if cat else 0) or 0)
        rows.append([("⬅️ Назад", f"cat:{back}")])
    if cid == SALE:
        text = "🔥 <b>Скидки</b>"
    elif cat:
        text = f"📂 <b>{esc(cat.name)}</b>" + ("" if subs or n_prods else "\nЗдесь пока пусто.")
    else:
        text = "🛍 <b>Каталог</b>\nВыберите раздел 👇" if rows else "Каталог пока пуст."
    kb = ikb(*rows) if rows else None
    if edit:
        await edit_or_send(msg, text, kb)
    else:
        await msg.answer(text, reply_markup=kb)
    if n_prods:
        await send_cards(msg, cid, 0)


@router.callback_query(F.data.startswith("cat:"))
async def cat_cb(c: CallbackQuery):
    await show_cat(c.message, int(c.data.split(":")[1]), edit=True)
    await c.answer()


@router.callback_query(F.data.startswith("more:"))
async def more_cb(c: CallbackQuery):
    _, cid, off = c.data.split(":")
    try:
        await c.message.delete()
    except Exception:
        pass
    await send_cards(c.message, int(cid), int(off))
    await c.answer()


@router.callback_query(F.data.startswith("prod:"))
async def prod_cb(c: CallbackQuery):
    pid = int(c.data.split(":")[1])
    async with Session() as s:
        p = await s.get(Product, pid)
    if not p or p.hidden:
        return await c.answer("Товар недоступен", show_alert=True)
    if p.old_price and p.old_price > p.price:
        price = f"<s>{p.old_price} {CURRENCY}</s> <b>{p.price} {CURRENCY}</b> 🔥"
    else:
        price = f"<b>{p.price} {CURRENCY}</b>"
    stock = f"✅ В наличии: {p.stock} шт." if p.stock > 0 else "❌ Нет в наличии"
    desc = f"\n\n{esc(p.description)}" if p.description else ""
    text = f"<b>{esc(p.title)}</b>{desc}\n\n💰 {price}\n{stock}"
    rows, hint = [], "👇 Действия"
    if p.stock > 0:
        vs = p.variant_list
        if vs:
            hint = "👇 Выберите вариант (модель):"
            btns = [(f"🛒 {v}", f"add:{p.id}:{i}") for i, v in enumerate(vs)]
            rows += [btns[i:i + 2] for i in range(0, len(btns), 2)]
        else:
            rows.append([("🛒 В корзину", f"add:{p.id}:-1")])
    else:
        rows.append([("🔔 Сообщить о поступлении", f"notify:{p.id}")])
    rows.append([("💬 Спросить продавца", "chat"), ("⬅️ Назад", f"cat:{p.category_id}")])
    kb = ikb(*rows)
    await c.answer()
    photos = p.photo_list[:10]
    if len(photos) > 1:
        media = [InputMediaPhoto(media=f, caption=text if i == 0 else None) for i, f in enumerate(photos)]
        await c.message.answer_media_group(media)
        await c.message.answer(hint, reply_markup=kb)
    elif photos:
        await c.message.answer_photo(photos[0], caption=text, reply_markup=kb)
    else:
        await c.message.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("notify:"))
async def notify_cb(c: CallbackQuery):
    pid = int(c.data.split(":")[1])
    async with Session() as s:
        exists = await s.scalar(select(Notify).where(Notify.user_id == c.from_user.id, Notify.product_id == pid))
        if not exists:
            s.add(Notify(user_id=c.from_user.id, product_id=pid))
            await s.commit()
    await c.answer("Сообщу, как только появится 🔔", show_alert=True)


# ---------- корзина ----------
async def cart_rows(uid: int):
    async with Session() as s:
        return (await s.execute(
            select(CartItem, Product).join(Product, Product.id == CartItem.product_id)
            .where(CartItem.user_id == uid).order_by(CartItem.id)
        )).all()


@router.callback_query(F.data.startswith("add:"))
async def add_cb(c: CallbackQuery):
    _, pid, vi = c.data.split(":")
    async with Session() as s:
        p = await s.get(Product, int(pid))
        if not p or p.hidden or p.stock <= 0:
            return await c.answer("Нет в наличии", show_alert=True)
        vs = p.variant_list
        variant = vs[int(vi)] if int(vi) >= 0 and int(vi) < len(vs) else ""
        in_cart = await s.scalar(
            select(func.coalesce(func.sum(CartItem.qty), 0))
            .where(CartItem.user_id == c.from_user.id, CartItem.product_id == p.id)
        )
        if in_cart + 1 > p.stock:
            return await c.answer(f"В наличии только {p.stock} шт.", show_alert=True)
        item = await s.scalar(select(CartItem).where(
            CartItem.user_id == c.from_user.id, CartItem.product_id == p.id, CartItem.variant == variant))
        if item:
            item.qty += 1
        else:
            s.add(CartItem(user_id=c.from_user.id, product_id=p.id, variant=variant, qty=1))
        await s.commit()
    await c.answer("Добавлено в корзину ✅")


async def show_cart(msg: Message, uid: int, edit: bool = False):
    rows = await cart_rows(uid)
    if not rows:
        text, kb = "🛒 Корзина пуста.", None
    else:
        lines, total, kb_rows = ["🛒 <b>Корзина</b>\n"], 0, []
        for ci, p in rows:
            sub = p.price * ci.qty
            total += sub
            v = f" ({esc(ci.variant)})" if ci.variant else ""
            lines.append(f"• {esc(p.title)}{v} × {ci.qty} = {sub} {CURRENCY}")
            kb_rows.append([("➖", f"dec:{ci.id}"), (f"{p.title[:16]} ×{ci.qty}", "noop"),
                            ("➕", f"inc:{ci.id}"), ("❌", f"del:{ci.id}")])
        lines.append(f"\n<b>Итого: {total} {CURRENCY}</b>")
        kb_rows += [[("✅ Оформить заказ", "checkout")], [("🗑 Очистить", "clear")]]
        text, kb = "\n".join(lines), ikb(*kb_rows)
    if edit:
        await edit_or_send(msg, text, kb)
    else:
        await msg.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("del:"))
async def del_cb(c: CallbackQuery):
    async with Session() as s:
        await s.execute(delete(CartItem).where(CartItem.id == int(c.data.split(":")[1]),
                                               CartItem.user_id == c.from_user.id))
        await s.commit()
    await show_cart(c.message, c.from_user.id, edit=True)
    await c.answer()


@router.callback_query(F.data.startswith("inc:"))
async def inc_cb(c: CallbackQuery):
    async with Session() as s:
        ci = await s.get(CartItem, int(c.data.split(":")[1]))
        if not ci or ci.user_id != c.from_user.id:
            return await c.answer()
        p = await s.get(Product, ci.product_id)
        in_cart = await s.scalar(select(func.coalesce(func.sum(CartItem.qty), 0)).where(
            CartItem.user_id == c.from_user.id, CartItem.product_id == ci.product_id))
        if not p or in_cart + 1 > p.stock:
            return await c.answer(f"В наличии только {p.stock if p else 0} шт.", show_alert=True)
        ci.qty += 1
        await s.commit()
    await show_cart(c.message, c.from_user.id, edit=True)
    await c.answer()


@router.callback_query(F.data.startswith("dec:"))
async def dec_cb(c: CallbackQuery):
    async with Session() as s:
        ci = await s.get(CartItem, int(c.data.split(":")[1]))
        if ci and ci.user_id == c.from_user.id:
            if ci.qty <= 1:
                await s.delete(ci)
            else:
                ci.qty -= 1
            await s.commit()
    await show_cart(c.message, c.from_user.id, edit=True)
    await c.answer()


@router.callback_query(F.data == "clear")
async def clear_cb(c: CallbackQuery):
    async with Session() as s:
        await s.execute(delete(CartItem).where(CartItem.user_id == c.from_user.id))
        await s.commit()
    await show_cart(c.message, c.from_user.id, edit=True)
    await c.answer()


# ---------- оформление ----------
@router.callback_query(F.data == "checkout")
async def checkout(c: CallbackQuery, state: FSMContext):
    if not await cart_rows(c.from_user.id):
        return await c.answer("Корзина пуста", show_alert=True)
    await state.set_state(Checkout.name)
    await c.message.answer("Как к вам обращаться?", reply_markup=cancel_kb())
    await c.answer()


@router.message(Checkout.name, F.text)
async def co_name(m: Message, state: FSMContext):
    await state.update_data(name=m.text.strip()[:100])
    await state.set_state(Checkout.phone)
    kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="📱 Поделиться номером", request_contact=True)],
                  [KeyboardButton(text="❌ Отменить оформление")]],
        resize_keyboard=True,
    )
    await m.answer("Ваш номер телефона (кнопкой или текстом):", reply_markup=kb)


@router.message(Checkout.phone)
async def co_phone(m: Message, state: FSMContext):
    phone = m.contact.phone_number if m.contact else (m.text or "").strip()
    if len(phone) < 5:
        return await m.answer("Напишите номер телефона.")
    await state.update_data(phone=phone[:30])
    await state.set_state(Checkout.payment)
    await m.answer("Принято ✅", reply_markup=cancel_kb())
    await m.answer("Как будете оплачивать?", reply_markup=ikb(
        [(PAY["cash"], "pay:cash")], [(PAY["qr"], "pay:qr")], [(PAY["card"], "pay:card")]))


@router.callback_query(Checkout.payment, F.data.startswith("pay:"))
async def co_pay(c: CallbackQuery, state: FSMContext):
    await state.update_data(payment=c.data.split(":")[1])
    await state.set_state(Checkout.place)
    await c.message.answer("Где и когда вам удобно встретиться? (город, место, время)")
    await c.answer()


@router.message(Checkout.place, F.text)
async def co_place(m: Message, state: FSMContext):
    await state.update_data(place=m.text.strip()[:300])
    await state.set_state(Checkout.comment)
    await m.answer("Комментарий к заказу (или отправьте «-»):")


@router.message(Checkout.comment, F.text)
async def co_comment(m: Message, state: FSMContext):
    data = await state.get_data()
    uid = m.from_user.id
    async with Session() as s:
        rows = (await s.execute(
            select(CartItem, Product).join(Product, Product.id == CartItem.product_id)
            .where(CartItem.user_id == uid)
        )).all()
        if not rows:
            return await to_menu(m, state, "Корзина пуста.")
        need: dict[int, int] = {}
        for ci, p in rows:
            need[p.id] = need.get(p.id, 0) + ci.qty
        for ci, p in rows:
            if p.hidden or p.stock < need[p.id]:
                await state.clear()
                return await m.answer(
                    f"К сожалению, «{esc(p.title)}» осталось {max(p.stock, 0)} шт. Измените корзину.",
                    reply_markup=kb_for(uid))
        total = sum(p.price * ci.qty for ci, p in rows)
        order = Order(user_id=uid, username=m.from_user.username, name=data["name"], phone=data["phone"],
                      payment=data["payment"], place=data["place"], comment=m.text.strip()[:300],
                      total=total, status="new")
        s.add(order)
        await s.flush()
        for ci, p in rows:
            s.add(OrderItem(order_id=order.id, product_id=p.id, title=p.title, variant=ci.variant,
                            qty=ci.qty, price=p.price))
        done, sold_out = set(), []
        for ci, p in rows:
            if p.id not in done:
                p.stock -= need[p.id]
                done.add(p.id)
                if p.stock <= 0:
                    sold_out.append(p.title)
        # чат с клиентом сразу появится в списке чатов продавца
        s.add(ChatMsg(user_id=uid, sender="system", kind="text", seen=False,
                      text=f"🧾 Заказ #{order.id} на {total} {CURRENCY} оформлен"))
        await s.execute(delete(CartItem).where(CartItem.user_id == uid))
        await s.commit()
        oid = order.id
    await state.clear()
    text = await order_card(oid)
    extra = ""
    if data["payment"] in ("qr", "card"):
        info = await get_text("qr_info" if data["payment"] == "qr" else "card_info")
        if info:
            extra = f"\n\n💳 <b>Реквизиты для оплаты:</b>\n{info}"
    await m.answer(f"Заказ оформлен! Продавец свяжется с вами в этом чате.\n\n{text}{extra}",
                   reply_markup=kb_for(uid))
    for aid in ADMIN_IDS:
        try:
            await m.bot.send_message(aid, f"🆕 <b>Новый заказ!</b>\n\n{text}", reply_markup=status_kb(oid, uid))
            if sold_out:
                await m.bot.send_message(aid, "⚠️ Закончился товар: " + ", ".join(f"«{esc(t)}»" for t in sold_out))
        except Exception:
            pass


# ---------- чат с продавцом ----------
async def client_to_seller(m: Message):
    """Сохранить сообщение клиента и показать его продавцам."""
    u = m.from_user
    kind, text, fid = extract(m)
    async with Session() as s:
        row = await s.get(User, u.id)
        if row:
            row.username, row.name = u.username, u.full_name
        else:
            s.add(User(id=u.id, username=u.username, name=u.full_name))
        prev_unseen = await s.scalar(select(func.count()).select_from(ChatMsg).where(
            ChatMsg.user_id == u.id, ChatMsg.sender == "client", ChatMsg.seen.is_(False)))
        live = any(OPEN.get(a) == u.id for a in ADMIN_IDS)
        s.add(ChatMsg(user_id=u.id, sender="client", kind=kind, text=text, file_id=fid, seen=live))
        await s.commit()
    name = esc(u.full_name)
    for aid in ADMIN_IDS:
        try:
            if OPEN.get(aid) == u.id:  # чат открыт — сообщение приходит прямо в диалог
                await deliver(m.bot, aid, f"👤 <b>{name}:</b>", kind, text, fid)
            else:
                preview = (KIND_LABEL.get(kind, "") + " " if kind != "text" else "") + esc(text[:80])
                await m.bot.send_message(
                    aid, f"💬 <b>{name}</b>: {preview}".strip(),
                    reply_markup=ikb([("💬 Открыть чат", f"ch:open:{u.id}")]),
                    disable_notification=bool(prev_unseen))
        except Exception:
            pass


async def enter_chat(msg: Message, state: FSMContext, uid: int):
    await state.set_state(Chat.active)
    await msg.answer("💬 Вы в чате с продавцом. Пишите, можно присылать фото и голосовые. "
                     "Ответ придёт сюда.", reply_markup=cancel_kb("⬅️ Выйти из чата"))


@router.message(StateFilter("*"), F.text == "💬 Связь с продавцом")
async def chat_btn(m: Message, state: FSMContext):
    await enter_chat(m, state, m.from_user.id)


@router.callback_query(F.data == "chat")
async def chat_cb(c: CallbackQuery, state: FSMContext):
    await enter_chat(c.message, state, c.from_user.id)
    await c.answer()


@router.message(Chat.active)
async def chat_msg(m: Message):
    await client_to_seller(m)


# ---------- всё остальное: любое сообщение вне меню уходит продавцу ----------
@router.message(StateFilter(None))
async def fallback(m: Message, state: FSMContext):
    if m.from_user.id in ADMIN_IDS or (m.text and m.text.startswith("/")):
        return await m.answer("Пользуйтесь меню 👇", reply_markup=kb_for(m.from_user.id))
    await state.set_state(Chat.active)
    await client_to_seller(m)
    await m.answer("Передал продавцу ✅ Ответ придёт сюда. Можно писать дальше.",
                   reply_markup=cancel_kb("⬅️ Выйти из чата"))


@router.callback_query()
async def stale_cb(c: CallbackQuery):
    await c.answer("Эта кнопка устарела. Откройте меню заново 👇", show_alert=True)
