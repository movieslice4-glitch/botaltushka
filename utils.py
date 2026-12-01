import html

from aiogram import BaseMiddleware, Bot
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import BaseFilter
from aiogram.types import (
    CallbackQuery, InlineKeyboardMarkup, Message, PreCheckoutQuery, TelegramObject,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

import db
from config import OWNER_IDS
from texts import D, T, t

esc = html.escape

METHODS = {"stars": "⭐ Stars", "crypto": "🪙 CryptoBot", "ton": "💎 TON", "usdt": "💵 USDT"}
STATUS_RU = {
    "pending": "⏳ ожидает оплаты",
    "review": "🔎 на проверке",
    "paid": "💰 оплачен, ждёт выдачи",
    "delivered": "✅ выдан",
    "rejected": "❌ отклонён",
}

ADMIN_BTN = "⚙️ Админ-панель"
MENU_LABELS = {
    T[lang][k] for lang in T for k in ("btn_shop", "btn_profile", "btn_lang", "btn_support")
} | {ADMIN_BTN}


# ---------------- админы ----------------
async def admin_ids() -> set[int]:
    return set(OWNER_IDS) | set(await db.list_admins())


async def is_admin(uid: int) -> bool:
    return uid in await admin_ids()


class IsAdmin(BaseFilter):
    async def __call__(self, event: TelegramObject) -> bool:
        u = getattr(event, "from_user", None)
        return bool(u and await is_admin(u.id))


def not_cmd(m: Message) -> bool:
    """Обычный ввод: не команда и не нажатие кнопки нижнего меню."""
    return not (m.text and (m.text.startswith("/") or m.text in MENU_LABELS))


# ---------------- бан ----------------
class BanMiddleware(BaseMiddleware):
    async def __call__(self, handler, event, data):
        u = getattr(event, "from_user", None)
        if u and await db.is_banned(u.id) and not await is_admin(u.id):
            # оплату, которая уже прошла, пропускаем, чтобы заказ не потерялся
            if isinstance(event, Message) and event.successful_payment:
                return await handler(event, data)
            note = "🚫 Вы заблокированы / You are banned"
            if isinstance(event, Message):
                await event.answer(note)
            elif isinstance(event, CallbackQuery):
                await event.answer(note, show_alert=True)
            elif isinstance(event, PreCheckoutQuery):
                await event.answer(ok=False, error_message="Banned")
            return None
        return await handler(event, data)


# ---------------- общие хелперы ----------------
async def ulang(uid: int) -> str:
    u = await db.get_user(uid)
    return u["lang"] if u else "ru"


def pname(p: dict, lang: str) -> str:
    return (p.get(f"name_{lang}") or p.get("name_ru") or "").strip()


def pdesc(p: dict, lang: str) -> str:
    return (p.get(f"desc_{lang}") or p.get("desc_ru") or "").strip()


async def show(ev, text: str, kb: InlineKeyboardMarkup | None = None, parse_mode="HTML"):
    """Нажатие кнопки: правит сообщение (если оно текстовое), иначе шлёт новое."""
    if isinstance(ev, CallbackQuery):
        msg = ev.message
        if msg is not None and getattr(msg, "text", None) is not None:
            try:
                await msg.edit_text(text, reply_markup=kb, parse_mode=parse_mode)
                return
            except TelegramBadRequest as e:
                if "not modified" in str(e):
                    return
                if "parse entities" in str(e):
                    raise
        else:
            try:  # фото-карточка или счёт: заменяем новым сообщением
                await msg.delete()
            except Exception:
                pass
        await ev.bot.send_message(ev.from_user.id, text, reply_markup=kb, parse_mode=parse_mode)
    else:
        await ev.answer(text, reply_markup=kb, parse_mode=parse_mode)


async def show_rich(ev, text: str, kb: InlineKeyboardMarkup | None = None):
    """Текст от админа: HTML-разметка, а если она сломана, обычный текст."""
    try:
        await show(ev, text, kb, "HTML")
    except TelegramBadRequest:
        await show(ev, text, kb, None)


async def show_photo(ev, photo: str, caption: str, kb: InlineKeyboardMarkup | None = None):
    """Карточка с фото. Если фото не отправилось, показываем обычный текст."""
    try:
        await ev.bot.send_photo(ev.from_user.id, photo, caption=caption, reply_markup=kb)
    except Exception:
        return await show(ev, caption, kb)
    if isinstance(ev, CallbackQuery):
        try:
            await ev.message.delete()
        except Exception:
            pass


async def notify_admins(bot: Bot, text: str, kb: InlineKeyboardMarkup | None = None):
    for aid in await admin_ids():
        try:
            await bot.send_message(aid, text, reply_markup=kb)
        except Exception:
            pass


# ---------------- заказы ----------------
def amount_text(o: dict) -> str:
    return f"⭐ {o['amount']}" if o["method"] == "stars" else f"${o['amount']}"


async def order_card(oid: int):
    o = await db.get_order(oid)
    u = await db.get_user(o["user_id"]) or {"name": "?", "username": "", "id": o["user_id"]}
    p = await db.get_product(o["product_id"]) or {"name_ru": "?"}
    uname = f"@{u['username']}" if u.get("username") else ""
    text = (
        f"🧾 <b>Заказ #{oid}</b>\n{D}\n"
        f"🛍 Товар: {esc(p['name_ru'])}\n"
        f"💳 Способ: {METHODS.get(o['method'], o['method'])}\n"
        f"💰 Сумма: {amount_text(o)}\n"
        f"📌 Статус: {STATUS_RU.get(o['status'], o['status'])}\n"
        f"👤 Покупатель: {esc(u['name'] or '')} {uname} (<code>{u['id']}</code>)"
    )
    kb = InlineKeyboardBuilder()
    if o["status"] == "paid":
        kb.button(text="📦 Выдать товар", callback_data=f"adm_deliver:{oid}")
    elif o["status"] == "review":
        kb.button(text="✅ Подтвердить оплату", callback_data=f"adm_ok:{oid}")
        kb.button(text="❌ Отклонить", callback_data=f"adm_no:{oid}")
    kb.button(text="⬅️ К заказам", callback_data="adm:orders")
    kb.adjust(1)
    return text, kb.as_markup()


async def mark_paid(bot: Bot, oid: int) -> bool:
    """Атомарно помечает заказ оплаченным, уведомляет покупателя и админов."""
    if not await db.set_paid(oid):
        return False
    o = await db.get_order(oid)
    lang = await ulang(o["user_id"])
    try:
        await bot.send_message(o["user_id"], t(lang, "order_paid", id=oid))
    except Exception:
        pass
    text, kb = await order_card(oid)
    await notify_admins(bot, "💰 <b>Новая оплата!</b>\n\n" + text, kb)
    return True
