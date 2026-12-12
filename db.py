import datetime as dt
import json
from typing import Optional

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, Text, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from config import DATABASE_URL, SHOP_NAME

engine = create_async_engine(DATABASE_URL, pool_pre_ping=True)
Session = async_sessionmaker(engine, expire_on_commit=False)


def now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    parent_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)


class Product(Base):
    __tablename__ = "products"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category_id: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    price: Mapped[int] = mapped_column(Integer)
    old_price: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    stock: Mapped[int] = mapped_column(Integer, default=0)
    variants: Mapped[str] = mapped_column(Text, default="")
    photos: Mapped[str] = mapped_column(Text, default="[]")
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)

    @property
    def photo_list(self) -> list[str]:
        try:
            return json.loads(self.photos or "[]")
        except Exception:
            return []

    @property
    def variant_list(self) -> list[str]:
        return [v.strip() for v in (self.variants or "").split(",") if v.strip()]


class CartItem(Base):
    __tablename__ = "cart"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    product_id: Mapped[int] = mapped_column(Integer)
    variant: Mapped[str] = mapped_column(String(100), default="")
    qty: Mapped[int] = mapped_column(Integer, default=1)


class Order(Base):
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    username: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    name: Mapped[str] = mapped_column(String(128), default="")
    phone: Mapped[str] = mapped_column(String(64), default="")
    payment: Mapped[str] = mapped_column(String(16), default="cash")
    place: Mapped[str] = mapped_column(Text, default="")
    comment: Mapped[str] = mapped_column(Text, default="")
    total: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(16), default="new")
    created: Mapped[dt.datetime] = mapped_column(DateTime, default=now)


class OrderItem(Base):
    __tablename__ = "order_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    variant: Mapped[str] = mapped_column(String(100), default="")
    qty: Mapped[int] = mapped_column(Integer, default=1)
    price: Mapped[int] = mapped_column(Integer, default=0)


class Relay(Base):
    """Связка «сообщение у админа -> клиент», чтобы ответ (reply) уходил клиенту."""
    __tablename__ = "relay"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    admin_id: Mapped[int] = mapped_column(BigInteger)
    msg_id: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[int] = mapped_column(BigInteger)


class Notify(Base):
    __tablename__ = "notify"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger)
    product_id: Mapped[int] = mapped_column(Integer)


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


DEFAULT_TEXTS = {
    "welcome": f"Добро пожаловать в «{SHOP_NAME}»! 👋\nВыберите раздел в меню ниже.",
    "about": f"«{SHOP_NAME}» — чехлы и аксессуары. Заказ и передача при личной встрече.",
    "contacts": "Все вопросы — через кнопку «💬 Связь с продавцом».",
    "terms": "Условия: товар передаётся при личной встрече. Оплата — наличными, по QR или переводом на карту.",
    "qr_info": "",
    "card_info": "",
}
TEXT_TITLES = {
    "welcome": "Приветствие",
    "about": "О магазине",
    "contacts": "Контакты / часы работы",
    "terms": "Условия / возврат",
    "qr_info": "Реквизиты для QR-оплаты",
    "card_info": "Номер карты для перевода",
}


async def get_text(key: str) -> str:
    async with Session() as s:
        row = await s.get(Setting, key)
    return row.value if row and row.value else DEFAULT_TEXTS.get(key, "")


async def set_text(key: str, value: str) -> None:
    async with Session() as s:
        row = await s.get(Setting, key)
        if row:
            row.value = value
        else:
            s.add(Setting(key=key, value=value))
        await s.commit()


MODELS = [User, Category, Product, CartItem, Order, OrderItem, Relay, Notify, Setting]


async def init_db() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def dump_all() -> dict:
    out = {}
    async with Session() as s:
        for model in MODELS:
            rows = (await s.scalars(select(model))).all()
            out[model.__tablename__] = [
                {c.key: getattr(r, c.key) for c in r.__table__.columns} for r in rows
            ]
    return out
