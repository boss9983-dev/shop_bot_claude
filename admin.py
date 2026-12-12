import asyncio
import json

from aiogram import F, Router
from aiogram.filters import Command, Filter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import delete, func, select

from common import (STATUS, edit_or_send, esc, ikb, make_backup, notify_subscribers, order_card,
                    status_kb)
from config import ADMIN_IDS, BACKUP_CHAT_ID, CURRENCY
from db import (TEXT_TITLES, CartItem, Category, Order, OrderItem, Product, Relay, Session, User,
                get_text, set_text)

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


# ---------- ответы клиентам (reply на сообщение бота) ----------
class RelayReply(Filter):
    async def __call__(self, m: Message):
        if not m.reply_to_message:
            return False
        async with Session() as s:
            r = await s.scalar(select(Relay).where(
                Relay.admin_id == m.from_user.id, Relay.msg_id == m.reply_to_message.message_id))
        return {"relay_uid": r.user_id} if r else False


@router.message(RelayReply())
async def relay_reply(m: Message, relay_uid: int):
    try:
        await m.bot.copy_message(relay_uid, m.chat.id, m.message_id,
                                 reply_markup=ikb([("💬 Ответить продавцу", "chat")]))
        await m.reply("✅ Отправлено клиенту")
    except Exception:
        await m.reply("⚠️ Не удалось отправить (клиент мог заблокировать бота)")


# ---------- меню ----------
@router.message(Command("admin"))
async def admin_cmd(m: Message, state: FSMContext):
    await state.clear()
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
    await m.answer("Пришлите 2–4 фото по одному. Когда закончите — напишите «готово» (или «-» без фото).")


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
    if len(photos) >= 4:
        return await finish_product(m, state)
    await m.answer(f"Фото {len(photos)}/4 принято. Ещё фото или «готово».")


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
    if not text:
        return await c.answer("Не найден", show_alert=True)
    await c.message.answer(text, reply_markup=status_kb(oid))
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
    await edit_or_send(c.message, text, status_kb(oid))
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
    async with Session() as s:
        users = await s.scalar(select(func.count()).select_from(User))
        rows = (await s.execute(
            select(Order.status, func.count(), func.coalesce(func.sum(Order.total), 0)).group_by(Order.status)
        )).all()
        prods_n = await s.scalar(select(func.count()).select_from(Product))
    lines = [f"📊 <b>Статистика</b>\n👥 Пользователей: {users}\n📦 Товаров: {prods_n}\n"]
    revenue = 0
    for st, cnt, total in rows:
        lines.append(f"{STATUS.get(st, st)}: {cnt} шт. на {total} {CURRENCY}")
        if st in ("paid", "done"):
            revenue += total
    lines.append(f"\n💰 Выручка (оплачено + выполнено): <b>{revenue} {CURRENCY}</b>")
    await c.message.answer("\n".join(lines))
    await c.message.answer_document(await make_backup(), caption="Все данные (JSON)")
    await c.answer()


@router.callback_query(F.data == "adm:backup")
@router.message(Command("backup"))
async def backup(event):
    msg = event.message if isinstance(event, CallbackQuery) else event
    doc = await make_backup()
    await msg.answer_document(doc, caption="💾 Бэкап")
    if BACKUP_CHAT_ID:
        try:
            await msg.bot.send_document(BACKUP_CHAT_ID, await make_backup(), caption="💾 Бэкап")
        except Exception:
            await msg.answer("⚠️ Не удалось отправить в канал: проверьте BACKUP_CHAT_ID и что бот — админ канала")
    if isinstance(event, CallbackQuery):
        await event.answer()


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
