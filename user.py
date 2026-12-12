from aiogram import F, Router
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (CallbackQuery, InputMediaPhoto, KeyboardButton, Message,
                           ReplyKeyboardMarkup)
from sqlalchemy import delete, func, select

from common import (PAY, STATUS, cancel_kb, edit_or_send, esc, ikb, main_kb, order_card,
                    status_kb)
from config import ADMIN_IDS, CURRENCY
from db import (CartItem, Category, Notify, Order, OrderItem, Product, Relay, Session, User,
                get_text)

router = Router()
CANCEL = {"❌ Отменить оформление", "⬅️ Выйти из чата"}


class Checkout(StatesGroup):
    name = State()
    phone = State()
    payment = State()
    place = State()
    comment = State()


class Chat(StatesGroup):
    active = State()


async def to_menu(m: Message, state: FSMContext, text: str = "Главное меню 👇"):
    await state.clear()
    await m.answer(text, reply_markup=main_kb())


# ---------- старт и меню ----------
@router.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    u = m.from_user
    async with Session() as s:
        row = await s.get(User, u.id)
        if row:
            row.username, row.name = u.username, u.full_name
        else:
            s.add(User(id=u.id, username=u.username, name=u.full_name))
        await s.commit()
    await m.answer(await get_text("welcome"), reply_markup=main_kb())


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
        "Ваши заказы:",
        reply_markup=ikb(*[[(f"#{o.id} · {STATUS.get(o.status)} · {o.total} {CURRENCY}", f"order:{o.id}")]
                           for o in orders]),
    )


@router.callback_query(F.data.startswith("order:"))
async def order_view(c: CallbackQuery):
    oid = int(c.data.split(":")[1])
    text = await order_card(oid)
    async with Session() as s:
        o = await s.get(Order, oid)
    if not o or o.user_id != c.from_user.id:
        return await c.answer("Заказ не найден", show_alert=True)
    await c.message.answer(text)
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


# ---------- каталог ----------
async def show_cat(msg: Message, cid: int, edit: bool = False):
    async with Session() as s:
        cat = await s.get(Category, cid) if cid else None
        subs = (await s.scalars(
            select(Category).where(Category.parent_id == (cid or None)).order_by(Category.name)
        )).all()
        prods = (await s.scalars(
            select(Product).where(Product.category_id == cid, Product.hidden.is_(False)).order_by(Product.title)
        )).all() if cid else []
    rows = [[(f"📁 {c.name}", f"cat:{c.id}")] for c in subs]
    for p in prods:
        tail = "" if p.stock > 0 else " (нет в наличии)"
        rows.append([(f"{p.title} — {p.price} {CURRENCY}{tail}", f"prod:{p.id}")])
    if cid:
        rows.append([("⬅️ Назад", f"cat:{(cat.parent_id if cat else 0) or 0}")])
    if not rows:
        text = "Каталог пока пуст."
    elif cid and not subs and not prods:
        text = "Здесь пока пусто."
    else:
        text = f"📂 <b>{esc(cat.name)}</b>" if cat else "🛍 <b>Каталог</b>"
    kb = ikb(*rows) if rows else None
    if edit:
        await edit_or_send(msg, text, kb)
    else:
        await msg.answer(text, reply_markup=kb)


@router.callback_query(F.data.startswith("cat:"))
async def cat_cb(c: CallbackQuery):
    await show_cat(c.message, int(c.data.split(":")[1]), edit=True)
    await c.answer()


@router.callback_query(F.data.startswith("prod:"))
async def prod_cb(c: CallbackQuery):
    pid = int(c.data.split(":")[1])
    async with Session() as s:
        p = await s.get(Product, pid)
    if not p or p.hidden:
        return await c.answer("Товар недоступен", show_alert=True)
    if p.old_price and p.old_price > p.price:
        price = f"<s>{p.old_price} {CURRENCY}</s> <b>{p.price} {CURRENCY}</b>"
    else:
        price = f"<b>{p.price} {CURRENCY}</b>"
    stock = f"✅ В наличии: {p.stock} шт." if p.stock > 0 else "❌ Нет в наличии"
    text = f"<b>{esc(p.title)}</b>\n\n{esc(p.description)}\n\n💰 {price}\n{stock}"
    rows = []
    if p.stock > 0:
        vs = p.variant_list
        if vs:
            btns = [(f"🛒 {v}", f"add:{p.id}:{i}") for i, v in enumerate(vs)]
            rows += [btns[i:i + 2] for i in range(0, len(btns), 2)]
        else:
            rows.append([("🛒 В корзину", f"add:{p.id}:-1")])
    else:
        rows.append([("🔔 Сообщить о поступлении", f"notify:{p.id}")])
    rows.append([("⬅️ Назад", f"cat:{p.category_id}")])
    kb = ikb(*rows)
    await c.answer()
    photos = p.photo_list
    if len(photos) > 1:
        await c.message.answer_media_group([InputMediaPhoto(media=f) for f in photos])
        await c.message.answer(text, reply_markup=kb)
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
            kb_rows.append([(f"❌ {p.title[:30]}", f"del:{ci.id}")])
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
                    reply_markup=main_kb())
        total = sum(p.price * ci.qty for ci, p in rows)
        order = Order(user_id=uid, username=m.from_user.username, name=data["name"], phone=data["phone"],
                      payment=data["payment"], place=data["place"], comment=m.text.strip()[:300],
                      total=total, status="new")
        s.add(order)
        await s.flush()
        for ci, p in rows:
            s.add(OrderItem(order_id=order.id, product_id=p.id, title=p.title, variant=ci.variant,
                            qty=ci.qty, price=p.price))
        done = set()
        for ci, p in rows:
            if p.id not in done:
                p.stock -= need[p.id]
                done.add(p.id)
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
                   reply_markup=main_kb())
    for aid in ADMIN_IDS:
        try:
            sent = await m.bot.send_message(aid, f"🆕 Новый заказ!\n\n{text}\n\n<i>Ответьте на это сообщение, "
                                                 f"чтобы написать клиенту</i>", reply_markup=status_kb(oid))
            async with Session() as s:
                s.add(Relay(admin_id=aid, msg_id=sent.message_id, user_id=uid))
                await s.commit()
        except Exception:
            pass


# ---------- чат с продавцом ----------
async def enter_chat(msg: Message, state: FSMContext):
    await state.set_state(Chat.active)
    await msg.answer("Вы в чате с продавцом. Пишите — я всё передам, ответ придёт сюда.",
                     reply_markup=cancel_kb("⬅️ Выйти из чата"))


@router.message(StateFilter("*"), F.text == "💬 Связь с продавцом")
async def chat_btn(m: Message, state: FSMContext):
    await enter_chat(m, state)


@router.callback_query(F.data == "chat")
async def chat_cb(c: CallbackQuery, state: FSMContext):
    await enter_chat(c.message, state)
    await c.answer()


@router.message(Chat.active)
async def chat_msg(m: Message):
    u = m.from_user
    tag = f" @{u.username}" if u.username else ""
    head = (f"💬 <b>{esc(u.full_name)}</b>{esc(tag)} (id <code>{u.id}</code>)\n"
            f"<i>Ответьте (reply) на это сообщение, чтобы написать клиенту</i>")
    for aid in ADMIN_IDS:
        try:
            h = await m.bot.send_message(aid, head)
            cp = await m.bot.copy_message(aid, m.chat.id, m.message_id)
            async with Session() as s:
                s.add(Relay(admin_id=aid, msg_id=h.message_id, user_id=u.id))
                s.add(Relay(admin_id=aid, msg_id=cp.message_id, user_id=u.id))
                await s.commit()
        except Exception:
            pass


# ---------- всё остальное ----------
@router.message(F.text)
async def fallback(m: Message):
    await m.answer("Пользуйтесь меню 👇", reply_markup=main_kb())
