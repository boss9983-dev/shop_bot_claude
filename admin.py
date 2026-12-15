import asyncio
import datetime as dt
import io
import json

from aiogram import F, Router
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, KeyboardButton, Message, ReplyKeyboardMarkup
from sqlalchemy import and_, case, delete, func, select, update

from common import (KIND_LABEL, OPEN, STATUS, backup_chat_id, deliver, edit_or_send, esc, extract,
                    fmt_time, ikb, main_kb, make_backup, notify_subscribers, order_card,
                    send_kind, status_kb)
from config import ADMIN_IDS, CURRENCY, TZ_OFFSET
from db import (TEXT_TITLES, CartItem, Category, ChatMsg, Order, OrderItem, Product, Session, User,
                get_text, now, restore_all, set_text)

router = Router()
router.message.filter(F.from_user.id.in_(ADMIN_IDS))
router.callback_query.filter(F.from_user.id.in_(ADMIN_IDS))


class AddCat(StatesGroup):
    name = State()
    parent = State()


class AddP(StatesGroup):
    cat = State()
    title = State()
    desc = State()
    price = State()
    old = State()
    stock = State()
    variants = State()
    photos = State()


class EditP(StatesGroup):
    value = State()


class Bc(StatesGroup):
    msg = State()


class EditText(StatesGroup):
    value = State()


def admin_kb():
    return ikb(
        [("💬 Чаты", "ch:list:0")],
        [("➕ Товар", "adm:addp"), ("📂 Категории", "adm:cats")],
        [("📦 Товары", "adm:prods"), ("🧾 Заказы", "adm:orders")],
        [("📣 Рассылка", "adm:bc"), ("📊 Статистика", "adm:stats")],
        [("📝 Тексты", "adm:texts"), ("💾 Бэкап", "adm:backup")],
    )


def num(t: str):
    t = (t or "").strip().replace(" ", "")
    return int(t) if t.isdigit() else None


async def cat_paths():
    async with Session() as s:
        cats = (await s.scalars(select(Category))).all()
    by = {c.id: c for c in cats}

    def path(c):
        return (path(by[c.parent_id]) + " / " if c.parent_id in by else "") + c.name

    return sorted([(c.id, path(c)) for c in cats], key=lambda x: x[1])


# ---------- меню ----------
@router.message(Command("admin"))
@router.message(StateFilter("*"), F.text == "🔧 Админка")
async def admin_cmd(m: Message, state: FSMContext):
    was_chat = await state.get_state() == AdminChat.active.state
    await state.clear()
    OPEN.pop(m.from_user.id, None)
    if was_chat:
        await m.answer("Вышли из чата", reply_markup=main_kb(True))
    await m.answer("🔧 <b>Админ-панель</b>", reply_markup=admin_kb())


@router.callback_query(F.data == "adm:menu")
async def admin_menu(c: CallbackQuery, state: FSMContext):
    await state.clear()
    await edit_or_send(c.message, "🔧 <b>Админ-панель</b>", admin_kb())
    await c.answer()


# ---------- категории ----------
@router.callback_query(F.data == "adm:cats")
async def cats_menu(c: CallbackQuery):
    paths = await cat_paths()
    rows = [[(f"🗑 {p}", f"adm:cdel:{i}")] for i, p in paths]
    rows += [[("➕ Добавить категорию", "adm:cadd")], [("⬅️ Назад", "adm:menu")]]
    await edit_or_send(c.message, "📂 <b>Категории</b> (нажмите, чтобы удалить)", ikb(*rows))
    await c.answer()


@router.callback_query(F.data == "adm:cadd")
async def cadd(c: CallbackQuery, state: FSMContext):
    await state.set_state(AddCat.name)
    await c.message.answer("Название новой категории:")
    await c.answer()


@router.message(AddCat.name, F.text)
async def cadd_name(m: Message, state: FSMContext):
    await state.update_data(name=m.text.strip()[:100])
    await state.set_state(AddCat.parent)
    paths = await cat_paths()
    rows = [[("— корневая категория —", "adm:cp:0")]] + [[(p, f"adm:cp:{i}")] for i, p in paths]
    await m.answer("Где разместить?", reply_markup=ikb(*rows))


@router.callback_query(AddCat.parent, F.data.startswith("adm:cp:"))
async def cadd_parent(c: CallbackQuery, state: FSMContext):
    data = await state.get_data()
    pid = int(c.data.split(":")[2]) or None
    async with Session() as s:
        s.add(Category(name=data["name"], parent_id=pid))
        await s.commit()
    await state.clear()
    await c.message.answer("Категория добавлена ✅", reply_markup=admin_kb())
    await c.answer()


@router.callback_query(F.data.startswith("adm:cdel:"))
async def cdel(c: CallbackQuery):
    cid = int(c.data.split(":")[2])
    async with Session() as s:
        sub = await s.scalar(select(func.count()).select_from(Category).where(Category.parent_id == cid))
        prods = await s.scalar(select(func.count()).select_from(Product).where(Product.category_id == cid))
        if sub or prods:
            return await c.answer("Сначала удалите вложенные категории и товары", show_alert=True)
        await s.execute(delete(Category).where(Category.id == cid))
        await s.commit()
    await c.answer("Удалено")
    await cats_menu(c)


# ---------- добавление товара ----------
@router.callback_query(F.data == "adm:addp")
async def addp(c: CallbackQuery, state: FSMContext):
    paths = await cat_paths()
    if not paths:
        return await c.answer("Сначала создайте категорию", show_alert=True)
    await state.set_state(AddP.cat)
    await edit_or_send(c.message, "Выберите категорию:",
                       ikb(*[[(p, f"adm:pc:{i}")] for i, p in paths], [("⬅️ Отмена", "adm:menu")]))
    await c.answer()


@router.callback_query(AddP.cat, F.data.startswith("adm:pc:"))
async def addp_cat(c: CallbackQuery, state: FSMContext):
    await state.update_data(cat=int(c.data.split(":")[2]), photos=[])
    await state.set_state(AddP.title)
    await c.message.answer("Название товара:")
    await c.answer()


@router.message(AddP.title, F.text)
async def addp_title(m: Message, state: FSMContext):
    await state.update_data(title=m.text.strip()[:200])
    await state.set_state(AddP.desc)
    await m.answer("Описание (до 600 символов) или «-»:")


@router.message(AddP.desc, F.text)
async def addp_desc(m: Message, state: FSMContext):
    d = "" if m.text.strip() == "-" else m.text.strip()[:600]
    await state.update_data(desc=d)
    await state.set_state(AddP.price)
    await m.answer(f"Цена в {CURRENCY} (число):")


@router.message(AddP.price, F.text)
async def addp_price(m: Message, state: FSMContext):
    v = num(m.text)
    if v is None:
        return await m.answer("Нужно число, например 500")
    await state.update_data(price=v)
    await state.set_state(AddP.old)
    await m.answer("Старая цена (для скидки) или «-»:")


@router.message(AddP.old, F.text)
async def addp_old(m: Message, state: FSMContext):
    v = None if m.text.strip() == "-" else num(m.text)
    if v is None and m.text.strip() != "-":
        return await m.answer("Число или «-»")
    await state.update_data(old=v)
    await state.set_state(AddP.stock)
    await m.answer("Сколько штук в наличии:")


@router.message(AddP.stock, F.text)
async def addp_stock(m: Message, state: FSMContext):
    v = num(m.text)
    if v is None:
        return await m.answer("Нужно число")
    await state.update_data(stock=v)
    await state.set_state(AddP.variants)
    await m.answer("Варианты через запятую (например: iPhone 14, iPhone 15, Samsung S23) или «-»:")


@router.message(AddP.variants, F.text)
async def addp_variants(m: Message, state: FSMContext):
    v = "" if m.text.strip() == "-" else m.text.strip()
    await state.update_data(variants=v)
    await state.set_state(AddP.photos)
    await m.answer("Пришлите до 10 фото по одному (чем больше, тем лучше выглядит карточка). Когда закончите — напишите «готово» (или «-» без фото).")


async def finish_product(m: Message, state: FSMContext):
    d = await state.get_data()
    async with Session() as s:
        p = Product(category_id=d["cat"], title=d["title"], description=d["desc"], price=d["price"],
                    old_price=d["old"], stock=d["stock"], variants=d["variants"],
                    photos=json.dumps(d.get("photos", [])))
        s.add(p)
        await s.commit()
    await state.clear()
    await m.answer(f"Товар «{esc(d['title'])}» добавлен ✅", reply_markup=admin_kb())


@router.message(AddP.photos, F.photo)
async def addp_photo(m: Message, state: FSMContext):
    d = await state.get_data()
    photos = d.get("photos", []) + [m.photo[-1].file_id]
    await state.update_data(photos=photos)
    if len(photos) >= 10:
        return await finish_product(m, state)
    await m.answer(f"Фото {len(photos)}/10 принято. Ещё фото или «готово».")


@router.message(AddP.photos, F.text)
async def addp_done(m: Message, state: FSMContext):
    if m.text.strip().lower().lstrip("/") in ("готово", "-"):
        return await finish_product(m, state)
    await m.answer("Пришлите фото или напишите «готово».")


# ---------- список и правка товаров ----------
@router.callback_query(F.data == "adm:prods")
async def prods(c: CallbackQuery):
    async with Session() as s:
        items = (await s.scalars(select(Product).order_by(Product.id.desc()).limit(40))).all()
    rows = [[(f"{'🙈 ' if p.hidden else ''}{p.title} · {p.stock} шт.", f"adm:p:{p.id}")] for p in items]
    rows.append([("⬅️ Назад", "adm:menu")])
    await edit_or_send(c.message, "📦 <b>Товары</b>" if items else "Товаров пока нет.", ikb(*rows))
    await c.answer()


async def show_product(msg, pid: int):
    async with Session() as s:
        p = await s.get(Product, pid)
    if not p:
        return await msg.answer("Не найден")
    old = f" (было {p.old_price})" if p.old_price else ""
    text = (f"<b>{esc(p.title)}</b>\n{esc(p.description)}\n\n💰 {p.price} {CURRENCY}{old}\n"
            f"📦 Остаток: {p.stock}\n🔀 Варианты: {esc(p.variants) or '—'}\n"
            f"🖼 Фото: {len(p.photo_list)}\n{'🙈 Скрыт' if p.hidden else '👁 Виден'}")
    await edit_or_send(msg, text, ikb(
        [("✏️ Цена", f"adm:e:price:{pid}"), ("🏷 Старая цена", f"adm:e:old:{pid}")],
        [("📦 Остаток", f"adm:e:stock:{pid}"), ("🔀 Варианты", f"adm:e:variants:{pid}")],
        [("✏️ Название", f"adm:e:title:{pid}"), ("📝 Описание", f"adm:e:desc:{pid}")],
        [("🖼 Фото", f"adm:ph:{pid}")],
        [("👁/🙈 Скрыть/показать", f"adm:hide:{pid}"), ("🗑 Удалить", f"adm:pdel:{pid}")],
        [("⬅️ К списку", "adm:prods")],
    ))


@router.callback_query(F.data.startswith("adm:p:"))
async def prod_menu(c: CallbackQuery):
    await show_product(c.message, int(c.data.split(":")[2]))
    await c.answer()


FIELDS = {"price": "новую цену", "old": "старую цену (или «-» убрать)", "stock": "новый остаток",
          "variants": "варианты через запятую (или «-» убрать)", "title": "новое название",
          "desc": "новое описание"}


@router.callback_query(F.data.startswith("adm:e:"))
async def edit_start(c: CallbackQuery, state: FSMContext):
    _, _, field, pid = c.data.split(":")
    await state.set_state(EditP.value)
    await state.update_data(field=field, pid=int(pid))
    await c.message.answer(f"Введите {FIELDS[field]}:")
    await c.answer()


@router.message(EditP.value, F.text)
async def edit_value(m: Message, state: FSMContext):
    d = await state.get_data()
    field, pid, raw = d["field"], d["pid"], m.text.strip()
    restock = False
    async with Session() as s:
        p = await s.get(Product, pid)
        if not p:
            await state.clear()
            return await m.answer("Товар не найден")
        if field in ("price", "stock"):
            v = num(raw)
            if v is None:
                return await m.answer("Нужно число")
            if field == "stock":
                restock = p.stock <= 0 < v
                p.stock = v
            else:
                p.price = v
        elif field == "old":
            if raw == "-":
                p.old_price = None
            else:
                v = num(raw)
                if v is None:
                    return await m.answer("Число или «-»")
                p.old_price = v
        elif field == "variants":
            p.variants = "" if raw == "-" else raw
        elif field == "title":
            p.title = raw[:200]
        elif field == "desc":
            p.description = "" if raw == "-" else raw[:600]
        await s.commit()
    await state.clear()
    await m.answer("Сохранено ✅")
    if restock:
        await notify_subscribers(m.bot, [pid])
    await show_product(m, pid)


@router.callback_query(F.data.startswith("adm:hide:"))
async def hide(c: CallbackQuery):
    pid = int(c.data.split(":")[2])
    async with Session() as s:
        p = await s.get(Product, pid)
        if p:
            p.hidden = not p.hidden
            await s.commit()
    await show_product(c.message, pid)
    await c.answer()


@router.callback_query(F.data.startswith("adm:pdel:"))
async def pdel(c: CallbackQuery):
    pid = int(c.data.split(":")[2])
    async with Session() as s:
        await s.execute(delete(CartItem).where(CartItem.product_id == pid))
        await s.execute(delete(Product).where(Product.id == pid))
        await s.commit()
    await c.answer("Удалено")
    await prods(c)


# ---------- заказы ----------
@router.callback_query(F.data == "adm:orders")
async def orders(c: CallbackQuery):
    async with Session() as s:
        items = (await s.scalars(select(Order).order_by(Order.id.desc()).limit(15))).all()
    rows = [[(f"#{o.id} · {STATUS.get(o.status)} · {o.total} {CURRENCY}", f"adm:o:{o.id}")] for o in items]
    rows.append([("⬅️ Назад", "adm:menu")])
    await edit_or_send(c.message, "🧾 <b>Заказы</b>" if items else "Заказов пока нет.", ikb(*rows))
    await c.answer()


@router.callback_query(F.data.startswith("adm:o:"))
async def order_open(c: CallbackQuery):
    oid = int(c.data.split(":")[2])
    text = await order_card(oid)
    async with Session() as s:
        o = await s.get(Order, oid)
    if not text or not o:
        return await c.answer("Не найден", show_alert=True)
    await c.message.answer(text, reply_markup=status_kb(oid, o.user_id))
    await c.answer()


@router.callback_query(F.data.startswith("st:"))
async def set_status(c: CallbackQuery):
    _, oid, st = c.data.split(":")
    oid = int(oid)
    restock = set()
    async with Session() as s:
        o = await s.get(Order, oid)
        if not o:
            return await c.answer("Не найден", show_alert=True)
        if o.status == st:
            return await c.answer("Уже в этом статусе")
        if o.status == "canceled":
            return await c.answer("Отменённый заказ изменить нельзя", show_alert=True)
        if st == "canceled":
            items = (await s.scalars(select(OrderItem).where(OrderItem.order_id == oid))).all()
            for it in items:
                p = await s.get(Product, it.product_id)
                if p:
                    p.stock += it.qty
                    restock.add(p.id)
        o.status = st
        uid = o.user_id
        await s.commit()
    text = await order_card(oid)
    await edit_or_send(c.message, text, status_kb(oid, uid))
    try:
        await c.bot.send_message(uid, f"📣 Статус вашего заказа #{oid}: <b>{STATUS[st]}</b>")
    except Exception:
        pass
    if restock:
        await notify_subscribers(c.bot, restock)
    await c.answer("Статус обновлён")


# ---------- рассылка ----------
@router.callback_query(F.data == "adm:bc")
async def bc(c: CallbackQuery, state: FSMContext):
    await state.set_state(Bc.msg)
    await c.message.answer("Отправьте сообщение для рассылки (текст, фото — как есть). Отмена: /admin")
    await c.answer()


@router.message(Bc.msg)
async def bc_preview(m: Message, state: FSMContext):
    await state.update_data(chat=m.chat.id, mid=m.message_id)
    async with Session() as s:
        n = await s.scalar(select(func.count()).select_from(User))
    await m.answer(f"Так увидят клиенты (получателей: {n}). Отправить?",
                   reply_markup=ikb([("✅ Отправить", "adm:bcgo"), ("❌ Отмена", "adm:menu")]))


@router.callback_query(Bc.msg, F.data == "adm:bcgo")
async def bc_go(c: CallbackQuery, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    async with Session() as s:
        ids = (await s.scalars(select(User.id))).all()
    ok = 0
    await c.message.answer("Отправляю…")
    for uid in ids:
        try:
            await c.bot.copy_message(uid, d["chat"], d["mid"])
            ok += 1
        except Exception:
            pass
        await asyncio.sleep(0.05)
    await c.message.answer(f"Готово: доставлено {ok} из {len(ids)}", reply_markup=admin_kb())
    await c.answer()


# ---------- статистика / бэкап ----------
@router.callback_query(F.data == "adm:stats")
async def stats(c: CallbackQuery):
    tz = dt.timedelta(hours=TZ_OFFSET)
    start_today = (now() + tz).replace(hour=0, minute=0, second=0, microsecond=0) - tz
    async with Session() as s:
        users = await s.scalar(select(func.count()).select_from(User))
        rows = (await s.execute(
            select(Order.status, func.count(), func.coalesce(func.sum(Order.total), 0)).group_by(Order.status)
        )).all()
        prods_n = await s.scalar(select(func.count()).select_from(Product))
        t_n, t_sum = (await s.execute(
            select(func.count(), func.coalesce(func.sum(Order.total), 0))
            .where(Order.created >= start_today, Order.status != "canceled"))).one()
        top = (await s.execute(
            select(OrderItem.title, func.sum(OrderItem.qty)).join(Order, Order.id == OrderItem.order_id)
            .where(Order.status != "canceled").group_by(OrderItem.title)
            .order_by(func.sum(OrderItem.qty).desc()).limit(3))).all()
        unread = await s.scalar(select(func.count()).select_from(ChatMsg).where(
            ChatMsg.sender == "client", ChatMsg.seen.is_(False)))
    lines = [f"📊 <b>Статистика</b>\n👥 Пользователей: {users}\n📦 Товаров: {prods_n}\n💬 Непрочитанных: {unread}\n",
             f"📅 <b>Сегодня:</b> {t_n} зак. на {t_sum} {CURRENCY}\n", "<b>По статусам:</b>"]
    revenue = 0
    for st, cnt, total in rows:
        lines.append(f"{STATUS.get(st, st)}: {cnt} шт. на {total} {CURRENCY}")
        if st in ("paid", "done"):
            revenue += total
    lines.append(f"\n💰 Выручка (оплачено + выполнено): <b>{revenue} {CURRENCY}</b>")
    if top:
        lines.append("\n🏆 <b>Топ товаров:</b>\n" + "\n".join(f"{i}. {esc(t)} — {q} шт." for i, (t, q) in enumerate(top, 1)))
    await c.message.answer("\n".join(lines))
    await c.message.answer_document(await make_backup(), caption="Все данные (JSON)")
    await c.answer()


# ---------- тексты ----------
@router.callback_query(F.data == "adm:texts")
async def texts(c: CallbackQuery):
    rows = [[(t, f"adm:t:{k}")] for k, t in TEXT_TITLES.items()] + [[("⬅️ Назад", "adm:menu")]]
    await edit_or_send(c.message, "📝 <b>Тексты магазина</b>", ikb(*rows))
    await c.answer()


@router.callback_query(F.data.startswith("adm:t:"))
async def text_edit(c: CallbackQuery, state: FSMContext):
    key = c.data.split(":")[2]
    await state.set_state(EditText.value)
    await state.update_data(key=key)
    cur = await get_text(key)
    await c.message.answer(f"<b>{TEXT_TITLES[key]}</b>\nСейчас:\n{cur or '—'}\n\nОтправьте новый текст:")
    await c.answer()


@router.message(EditText.value, F.text)
async def text_save(m: Message, state: FSMContext):
    d = await state.get_data()
    await set_text(d["key"], m.html_text)
    await state.clear()
    await m.answer("Сохранено ✅", reply_markup=admin_kb())


# ======================= ЧАТЫ (как на Авито) =======================
class AdminChat(StatesGroup):
    active = State()


class BackupSet(StatesGroup):
    chan = State()


class EditPhotos(StatesGroup):
    active = State()


CHAT_PAGE = 8


def chat_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="⬅️ К списку чатов")], [KeyboardButton(text="🔧 Админка")]],
        resize_keyboard=True,
    )


async def show_chats(msg: Message, page: int = 0, edit: bool = False):
    async with Session() as s:
        rows = (await s.execute(
            select(
                ChatMsg.user_id,
                func.max(ChatMsg.id).label("last"),
                func.sum(case((and_(ChatMsg.sender == "client", ChatMsg.seen.is_(False)), 1), else_=0)).label("unread"),
            ).group_by(ChatMsg.user_id).order_by(func.max(ChatMsg.id).desc())
        )).all()
        total_unread = sum(int(r.unread or 0) for r in rows)
        part = rows[page * CHAT_PAGE:(page + 1) * CHAT_PAGE]
        btns = []
        for r in part:
            u = await s.get(User, r.user_id)
            last = await s.get(ChatMsg, r.last)
            name = (u.name if u and u.name else str(r.user_id))[:18]
            prev = (KIND_LABEL.get(last.kind, "") + " " if last.kind != "text" else "") + (last.text or "")
            prev = prev.replace("\n", " ")[:26]
            if last.sender == "seller":
                prev = "↩️ " + prev
            unread = int(r.unread or 0)
            label = f"{'🔴' if unread else '⚪'} {name} · {prev}" + (f" ({unread})" if unread else "")
            btns.append([(label, f"ch:open:{r.user_id}")])
    nav = []
    if page > 0:
        nav.append(("⬅️", f"ch:list:{page - 1}"))
    nav.append(("🔄 Обновить", f"ch:list:{page}"))
    if (page + 1) * CHAT_PAGE < len(rows):
        nav.append(("➡️", f"ch:list:{page + 1}"))
    kb = ikb(*btns, nav, [("⬅️ В админку", "adm:menu")])
    text = (f"💬 <b>Чаты</b> · непрочитанных: <b>{total_unread}</b>\n🔴 — есть новые, ⚪ — всё прочитано"
            if rows else "💬 <b>Чаты</b>\nПока пусто: чаты появятся, когда клиенты напишут или оформят заказ.")
    if edit:
        await edit_or_send(msg, text, kb)
    else:
        await msg.answer(text, reply_markup=kb)


@router.message(StateFilter("*"), F.text == "💬 Чаты")
async def chats_btn(m: Message, state: FSMContext):
    was_chat = await state.get_state() == AdminChat.active.state
    await state.clear()
    OPEN.pop(m.from_user.id, None)
    if was_chat:
        await m.answer("↩️ Вышли из чата", reply_markup=main_kb(True))
    await show_chats(m, 0)


@router.message(AdminChat.active, F.text == "⬅️ К списку чатов")
async def chat_exit(m: Message, state: FSMContext):
    await state.clear()
    OPEN.pop(m.from_user.id, None)
    await m.answer("↩️ Вышли из чата", reply_markup=main_kb(True))
    await show_chats(m, 0)


@router.callback_query(F.data.startswith("ch:list:"))
async def ch_list(c: CallbackQuery, state: FSMContext):
    if await state.get_state() == AdminChat.active.state:
        await state.clear()
        OPEN.pop(c.from_user.id, None)
        await c.message.answer("↩️ Вышли из чата", reply_markup=main_kb(True))
    await show_chats(c.message, int(c.data.split(":")[2]), edit=True)
    await c.answer()


async def open_chat(msg: Message, admin_id: int, uid: int, hint: bool):
    async with Session() as s:
        u = await s.get(User, uid)
        msgs = list(reversed((await s.scalars(
            select(ChatMsg).where(ChatMsg.user_id == uid).order_by(ChatMsg.id.desc()).limit(12)
        )).all()))
        n_orders, orders_sum = (await s.execute(
            select(func.count(), func.coalesce(func.sum(Order.total), 0))
            .where(Order.user_id == uid, Order.status != "canceled")
        )).one()
        unread_media = [x for x in msgs if x.sender == "client" and not x.seen and x.kind != "text"]
        await s.execute(update(ChatMsg).where(
            ChatMsg.user_id == uid, ChatMsg.sender == "client", ChatMsg.seen.is_(False)).values(seen=True))
        await s.commit()
    name = esc(u.name) if u and u.name else str(uid)
    tag = f" @{esc(u.username)}" if u and u.username else ""
    head = f"💬 <b>{name}</b>{tag}\n🧾 Заказов: {n_orders} на {orders_sum} {CURRENCY}\n──────────────"
    lines = []
    for x in msgs:
        icon = {"client": "👤", "seller": "🧑‍💼", "system": "⚙️"}.get(x.sender, "•")
        who = " (админ)" if x.sender == "seller" and x.admin_id != admin_id else ""
        body = esc((x.text or "")[:250])
        if x.kind != "text":
            body = KIND_LABEL.get(x.kind, "📎") + (f" {body}" if body else "")
        lines.append(f"{icon}{who} <i>{fmt_time(x.created)}</i>  {body}")
    text = head + "\n" + ("\n".join(lines) if lines else "Сообщений пока нет")
    await msg.answer(text, reply_markup=ikb([("🧾 Заказы клиента", f"ch:orders:{uid}"),
                                            ("🔄 Обновить", f"ch:open:{uid}")]))
    for x in unread_media:  # непрочитанные вложения показываем сами
        try:
            await send_kind(msg.bot, admin_id, x.kind, x.file_id, f"👤 {name} · {fmt_time(x.created)}\n{esc(x.text)}")
        except Exception:
            pass
    if hint:
        await msg.answer("✍️ Вы в чате. Всё, что напишете (текст, фото, голосовое), уйдёт клиенту. "
                         "Выйти — кнопка внизу.", reply_markup=chat_kb())


@router.callback_query(F.data.startswith("ch:open:"))
async def ch_open(c: CallbackQuery, state: FSMContext):
    uid = int(c.data.split(":")[2])
    data = await state.get_data()
    refresh = await state.get_state() == AdminChat.active.state and data.get("uid") == uid
    await state.set_state(AdminChat.active)
    await state.update_data(uid=uid)
    OPEN[c.from_user.id] = uid
    await open_chat(c.message, c.from_user.id, uid, hint=not refresh)
    await c.answer()


@router.callback_query(F.data.startswith("ch:orders:"))
async def ch_orders(c: CallbackQuery):
    uid = int(c.data.split(":")[2])
    async with Session() as s:
        orders_ = (await s.scalars(
            select(Order).where(Order.user_id == uid).order_by(Order.id.desc()).limit(5))).all()
    if not orders_:
        return await c.answer("У клиента пока нет заказов", show_alert=True)
    for o in orders_:
        await c.message.answer(await order_card(o.id), reply_markup=status_kb(o.id))
    await c.answer()


@router.message(AdminChat.active, lambda m: not (m.text and m.text.startswith("/")))
async def chat_send(m: Message, state: FSMContext):
    uid = (await state.get_data()).get("uid")
    if not uid:
        return
    OPEN[m.from_user.id] = uid  # на случай перезапуска сервера
    kind, text, fid = extract(m)
    try:
        await deliver(m.bot, uid, "💬 <b>Продавец:</b>", kind, text, fid,
                      kb=ikb([("✍️ Ответить", "chat")]))
    except Exception:
        return await m.reply("⚠️ Не доставлено (клиент мог заблокировать бота)")
    async with Session() as s:
        s.add(ChatMsg(user_id=uid, sender="seller", admin_id=m.from_user.id, kind=kind, text=text,
                      file_id=fid, seen=True))
        await s.commit()
    try:
        from aiogram.types import ReactionTypeEmoji
        await m.react([ReactionTypeEmoji(emoji="👍")])
    except Exception:
        pass


# ======================= ФОТО ТОВАРА =======================
@router.callback_query(F.data.startswith("adm:ph:"))
async def ph_start(c: CallbackQuery, state: FSMContext):
    await state.set_state(EditPhotos.active)
    await state.update_data(pid=int(c.data.split(":")[2]), photos=[])
    await c.message.answer("Пришлите новые фото по одному (до 10): они ЗАМЕНЯТ старые.\n"
                           "«готово» — сохранить, «-» — удалить все фото, «отмена» — выйти без изменений.")
    await c.answer()


async def ph_save(m: Message, state: FSMContext):
    d = await state.get_data()
    async with Session() as s:
        p = await s.get(Product, d["pid"])
        if p:
            p.photos = json.dumps(d.get("photos", []))
            await s.commit()
    await state.clear()
    await m.answer("Фото сохранены ✅")
    await show_product(m, d["pid"])


@router.message(EditPhotos.active, F.photo)
async def ph_add(m: Message, state: FSMContext):
    d = await state.get_data()
    photos = d.get("photos", []) + [m.photo[-1].file_id]
    await state.update_data(photos=photos)
    if len(photos) >= 10:
        return await ph_save(m, state)
    await m.answer(f"Фото {len(photos)}/10 принято. Ещё или «готово».")


@router.message(EditPhotos.active, F.text)
async def ph_text(m: Message, state: FSMContext):
    t = m.text.strip().lower().lstrip("/")
    d = await state.get_data()
    if t == "отмена":
        await state.clear()
        return await show_product(m, d["pid"])
    if t == "-" or (t == "готово" and d.get("photos")):
        return await ph_save(m, state)
    await m.answer("Пришлите фото или напишите «готово» / «-» / «отмена».")


# ======================= БЭКАП =======================
async def do_backup(msg: Message):
    await msg.answer_document(await make_backup(), caption="💾 Бэкап")
    cid = await backup_chat_id()
    if cid:
        try:
            await msg.bot.send_document(cid, await make_backup(), caption="💾 Бэкап")
            await msg.answer("✅ Копия отправлена и в закрытый канал")
        except Exception:
            await msg.answer("⚠️ В канал отправить не удалось: проверьте, что бот добавлен админом канала")


@router.callback_query(F.data == "adm:backup")
async def backup_menu(c: CallbackQuery):
    cid = await backup_chat_id()
    status = f"✅ подключён (<code>{cid}</code>)" if cid else "❌ не подключён"
    await edit_or_send(
        c.message,
        f"💾 <b>Бэкап</b>\nЗакрытый канал: {status}\nАвто-копия уходит в канал раз в сутки. "
        f"Скачать вручную можно в любой момент.",
        ikb([("📥 Сделать бэкап сейчас", "adm:bk:now")],
            [("📡 Привязать / сменить канал", "adm:bk:set")],
            [("♻️ Восстановить из файла", "adm:restore")],
            [("⬅️ Назад", "adm:menu")]),
    )
    await c.answer()


@router.callback_query(F.data == "adm:bk:now")
async def backup_now(c: CallbackQuery):
    await do_backup(c.message)
    await c.answer()


@router.message(Command("backup"))
async def backup_cmd(m: Message):
    await do_backup(m)


@router.callback_query(F.data == "adm:bk:set")
async def backup_set(c: CallbackQuery, state: FSMContext):
    await state.set_state(BackupSet.chan)
    await c.message.answer(
        "Как привязать закрытый канал:\n"
        "1) Создайте канал (тип «Частный») и добавьте этого бота в администраторы с правом публиковать.\n"
        "2) Напишите в канале любое сообщение.\n"
        "3) Перешлите это сообщение сюда (или пришлите ID канала вида -100…).\n\nОтмена: /admin")
    await c.answer()


@router.message(BackupSet.chan)
async def backup_set_chan(m: Message, state: FSMContext):
    cid = None
    origin = getattr(m, "forward_origin", None)
    if origin is not None and getattr(origin, "chat", None) is not None:
        cid = origin.chat.id
    elif m.text and m.text.strip().lstrip("-").isdigit():
        cid = int(m.text.strip())
    if cid is None:
        return await m.answer("Не вижу канал. Перешлите сообщение из канала или пришлите его ID.")
    try:
        await m.bot.send_message(cid, "✅ Канал подключён: сюда будут приходить бэкапы магазина")
    except Exception:
        return await m.answer("⚠️ Не смог написать в канал. Добавьте бота админом канала и попробуйте снова.")
    await set_text("backup_chat", str(cid))
    await state.clear()
    await m.answer("Готово ✅ Отправляю первую копию.", reply_markup=main_kb(True))
    await do_backup(m)


# ======================= ВОССТАНОВЛЕНИЕ =======================
class Restore(StatesGroup):
    file = State()


async def load_backup(bot, file_id: str) -> dict:
    f = await bot.get_file(file_id)
    buf = io.BytesIO()
    await bot.download_file(f.file_path, buf)
    return json.loads(buf.getvalue().decode("utf-8"))


@router.callback_query(F.data == "adm:restore")
async def restore_start(c: CallbackQuery, state: FSMContext):
    await state.set_state(Restore.file)
    await c.message.answer(
        "♻️ <b>Восстановление из бэкапа</b>\nПришлите файл <code>backup_….json</code> (его бот присылал в разделе «Бэкап»).\n"
        "⚠️ Все текущие данные магазина будут ЗАМЕНЕНЫ данными из файла. Отмена: /admin")
    await c.answer()


@router.message(Restore.file, F.document)
async def restore_file(m: Message, state: FSMContext):
    try:
        data = await load_backup(m.bot, m.document.file_id)
        assert isinstance(data, dict) and "products" in data and "categories" in data
    except Exception:
        return await m.answer("Это не похоже на файл бэкапа магазина. Пришлите другой или /admin для отмены.")
    await state.update_data(file_id=m.document.file_id)
    summary = ", ".join(f"{k}: {len(v)}" for k, v in data.items() if v)
    await m.answer(f"В файле: {summary}\n\nЗаменить текущие данные?",
                   reply_markup=ikb([("✅ Да, восстановить", "adm:rs:go"), ("❌ Отмена", "adm:menu")]))


@router.callback_query(Restore.file, F.data == "adm:rs:go")
async def restore_go(c: CallbackQuery, state: FSMContext):
    d = await state.get_data()
    await state.clear()
    try:
        counts = await restore_all(await load_backup(c.bot, d["file_id"]))
    except Exception as e:
        return await c.message.answer(f"⚠️ Не удалось восстановить: {esc(str(e))[:200]}")
    await c.message.answer("✅ Восстановлено: " + ", ".join(f"{k} {v}" for k, v in counts.items() if v),
                           reply_markup=admin_kb())
    await c.answer()
