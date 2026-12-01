import logging

from aiogram import Bot, F, Router
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    CallbackQuery, KeyboardButton, LabeledPrice, Message, PreCheckoutQuery,
    ReplyKeyboardMarkup,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder

import crypto
import db
from config import CRYPTOBOT_TOKEN
from texts import D, T, t
from utils import (
    ADMIN_BTN, admin_ids, esc, is_admin, mark_paid, not_cmd, order_card,
    pdesc, pname, show, show_photo, show_rich, ulang,
)

router = Router()


class Proof(StatesGroup):
    waiting = State()


class Support(StatesGroup):
    waiting = State()


# ---------------- клавиатуры ----------------
def lang_kb():
    kb = InlineKeyboardBuilder()
    kb.button(text="🇷🇺 Русский", callback_data="setlang:ru")
    kb.button(text="🇬🇧 English", callback_data="setlang:en")
    kb.adjust(2)
    return kb.as_markup()


async def main_kb(lang: str, uid: int):
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_shop"), callback_data="menu:shop")
    kb.button(text=t(lang, "btn_profile"), callback_data="menu:profile")
    kb.button(text=t(lang, "btn_lang"), callback_data="menu:lang")
    kb.button(text=t(lang, "btn_support"), callback_data="menu:support")
    if await is_admin(uid):
        kb.button(text=ADMIN_BTN, callback_data="adm:home")
    kb.adjust(1, 2, 1, 1)
    return kb.as_markup()


async def reply_kb(lang: str, uid: int) -> ReplyKeyboardMarkup:
    rows = [
        [KeyboardButton(text=t(lang, "btn_shop")), KeyboardButton(text=t(lang, "btn_profile"))],
        [KeyboardButton(text=t(lang, "btn_lang")), KeyboardButton(text=t(lang, "btn_support"))],
    ]
    if await is_admin(uid):
        rows.append([KeyboardButton(text=ADMIN_BTN)])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, is_persistent=True)


async def send_reply_kb(ev, lang: str):
    msg = ev if isinstance(ev, Message) else ev.message
    await msg.answer(t(lang, "kb_hint"), reply_markup=await reply_kb(lang, ev.from_user.id))


def back_kb(lang: str, to: str = "menu:home"):
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_back"), callback_data=to)
    return kb.as_markup()


def home_kb(lang: str):
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_home"), callback_data="menu:home")
    return kb.as_markup()


async def send_home(ev, lang: str):
    text = await db.get_setting(f"greeting_{lang}") or t(lang, "default_greeting")
    await show_rich(ev, text, await main_kb(lang, ev.from_user.id))


# ---------------- /start и меню ----------------
@router.message(CommandStart())
async def start(m: Message, state: FSMContext):
    await state.clear()
    existing = await db.get_user(m.from_user.id)
    await db.upsert_user(m.from_user)
    if not existing:
        await m.answer(t("ru", "choose_lang"), reply_markup=lang_kb())
        return
    await send_home(m, existing["lang"])
    await send_reply_kb(m, existing["lang"])


@router.callback_query(F.data == "menu:home")
async def cb_home(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await send_home(cb, await ulang(cb.from_user.id))
    await cb.answer()


async def open_lang(ev):
    await show(ev, t("ru", "choose_lang"), lang_kb())


@router.callback_query(F.data == "menu:lang")
async def cb_lang(cb: CallbackQuery):
    await open_lang(cb)
    await cb.answer()


@router.callback_query(F.data.startswith("setlang:"))
async def cb_setlang(cb: CallbackQuery):
    lang = cb.data.split(":")[1]
    if lang not in ("ru", "en"):
        return await cb.answer()
    await db.upsert_user(cb.from_user)
    await db.set_lang(cb.from_user.id, lang)
    await send_home(cb, lang)
    await send_reply_kb(cb, lang)
    await cb.answer()


# ---------------- поддержка ----------------
async def open_support(ev):
    lang = await ulang(ev.from_user.id)
    text = await db.get_setting(f"support_{lang}") or t(lang, "default_support")
    username = (await db.get_setting("support_username")).lstrip("@").strip()
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_ticket"), callback_data="support:write")
    if username:
        kb.button(text=t(lang, "btn_write"), url=f"https://t.me/{username}")
    kb.button(text=t(lang, "btn_back"), callback_data="menu:home")
    kb.adjust(1)
    await show_rich(ev, text, kb.as_markup())


@router.callback_query(F.data == "menu:support")
async def cb_support(cb: CallbackQuery, state: FSMContext):
    await state.clear()
    await open_support(cb)
    await cb.answer()


@router.callback_query(F.data == "support:write")
async def cb_support_write(cb: CallbackQuery, state: FSMContext):
    lang = await ulang(cb.from_user.id)
    await state.set_state(Support.waiting)
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "btn_cancel"), callback_data="menu:support")
    await show(cb, t(lang, "support_prompt"), kb.as_markup())
    await cb.answer()


@router.message(Support.waiting, not_cmd)
async def got_support(m: Message, state: FSMContext, bot: Bot):
    lang = await ulang(m.from_user.id)
    await state.clear()
    u = m.from_user
    uname = f"@{u.username}" if u.username else "—"
    header = (
        f"📩 <b>Новое обращение в поддержку</b>\n{D}\n"
        f"👤 {esc(u.full_name)}\n🔗 {uname}\n🆔 <code>{u.id}</code>"
    )
    kb = InlineKeyboardBuilder()
    kb.button(text="↩️ Ответить", callback_data=f"adm_reply:{u.id}")
    kb.button(text="🚫 Забанить", callback_data=f"adm_ban:{u.id}")
    kb.adjust(2)
    sent = 0
    for aid in await admin_ids():
        try:
            await bot.send_message(aid, header, reply_markup=kb.as_markup())
            await m.copy_to(aid)
            sent += 1
        except Exception:
            logging.warning("support: не удалось отправить админу %s", aid)
    await m.answer(t(lang, "support_sent" if sent else "support_fail"), reply_markup=home_kb(lang))


# ---------------- профиль ----------------
async def open_profile(ev):
    uid = ev.from_user.id
    lang = await ulang(uid)
    await db.upsert_user(ev.from_user)
    u = await db.get_user(uid)
    orders = await db.user_orders(uid, 5)
    statuses = t(lang, "status")
    lines = [
        f"▫️ #{o['id']} · {esc(o.get('name_' + lang) or o.get('name_ru') or '?')} · "
        f"{statuses.get(o['status'], o['status'])}"
        for o in orders
    ]
    text = t(
        lang, "profile",
        id=uid,
        name=esc(u["name"] or ""),
        language="Русский" if lang == "ru" else "English",
        count=await db.user_paid_count(uid),
        orders="\n".join(lines) or "—",
    )
    await show(ev, text, home_kb(lang))


@router.callback_query(F.data == "menu:profile")
async def cb_profile(cb: CallbackQuery):
    await open_profile(cb)
    await cb.answer()


# ---------------- магазин ----------------
async def open_shop(ev):
    lang = await ulang(ev.from_user.id)
    products = await db.list_products(True)
    kb = InlineKeyboardBuilder()
    for p in products:
        kb.button(
            text=f"🛍 {pname(p, lang)} · ⭐{p['price_stars']} · ${p['price_usd']:g}",
            callback_data=f"prod:{p['id']}",
        )
    kb.button(text=t(lang, "btn_home"), callback_data="menu:home")
    kb.adjust(1)
    await show(ev, t(lang, "shop_title" if products else "shop_empty"), kb.as_markup())


@router.callback_query(F.data == "menu:shop")
async def cb_shop(cb: CallbackQuery):
    await open_shop(cb)
    await cb.answer()


# ---------- нижняя клавиатура (reply-кнопки) ----------
def _labels(key: str) -> set:
    return {T[lg][key] for lg in T}


@router.message(F.text.in_(_labels("btn_shop")))
async def msg_shop(m: Message, state: FSMContext):
    await state.clear()
    await db.upsert_user(m.from_user)
    await open_shop(m)


@router.message(F.text.in_(_labels("btn_profile")))
async def msg_profile(m: Message, state: FSMContext):
    await state.clear()
    await open_profile(m)


@router.message(F.text.in_(_labels("btn_lang")))
async def msg_lang(m: Message, state: FSMContext):
    await state.clear()
    await open_lang(m)


@router.message(F.text.in_(_labels("btn_support")))
async def msg_support(m: Message, state: FSMContext):
    await state.clear()
    await open_support(m)


# ---------------- карточка товара ----------------
@router.callback_query(F.data.startswith("prod:"))
async def cb_product(cb: CallbackQuery):
    lang = await ulang(cb.from_user.id)
    p = await db.get_product(int(cb.data.split(":")[1]))
    if not p or not p["active"]:
        return await cb.answer(t(lang, "unavailable"), show_alert=True)
    desc = pdesc(p, lang)[:700]
    text = t(
        lang, "product_card",
        name=esc(pname(p, lang)),
        desc=(esc(desc) + "\n\n") if desc else "",
        stars=p["price_stars"],
        usd=f"{p['price_usd']:g}",
    )
    kb = InlineKeyboardBuilder()
    kb.button(text=t(lang, "pay_stars"), callback_data=f"buy:{p['id']}:stars")
    if CRYPTOBOT_TOKEN:
        kb.button(text=t(lang, "pay_crypto"), callback_data=f"buy:{p['id']}:crypto")
    if await db.get_setting("wallet_ton"):
        kb.button(text=t(lang, "pay_ton"), callback_data=f"buy:{p['id']}:ton")
    if await db.get_setting("wallet_usdt"):
        kb.button(text=t(lang, "pay_usdt"), callback_data=f"buy:{p['id']}:usdt")
    kb.button(text=t(lang, "btn_back"), callback_data="menu:shop")
    kb.adjust(1)
    if p.get("photo"):
        await show_photo(cb, p["photo"], text, kb.as_markup())
    else:
        await show(cb, text, kb.as_markup())
    await cb.answer()


# ---------------- оплата ----------------
@router.callback_query(F.data.startswith("buy:"))
async def cb_buy(cb: CallbackQuery, bot: Bot):
    _, pid, method = cb.data.split(":")
    uid = cb.from_user.id
    lang = await ulang(uid)
    p = await db.get_product(int(pid))
    if not p or not p["active"]:
        return await cb.answer(t(lang, "unavailable"), show_alert=True)
    await db.upsert_user(cb.from_user)
    name = pname(p, lang) or "Product"
    back = f"prod:{p['id']}"

    if method == "stars":
        oid = await db.create_order(uid, p["id"], "stars", p["price_stars"])
        await bot.send_invoice(
            chat_id=uid,
            title=name[:32],
            description=(pdesc(p, lang) or name)[:255],
            payload=f"order:{oid}",
            currency="XTR",
            prices=[LabeledPrice(label=name[:32], amount=p["price_stars"])],
        )
        return await cb.answer()

    if method == "crypto":
        if not CRYPTOBOT_TOKEN:
            return await cb.answer(t(lang, "unavailable"), show_alert=True)
        oid = await db.create_order(uid, p["id"], "crypto", f"{p['price_usd']:g}")
        try:
            inv = await crypto.create_invoice(p["price_usd"], name, f"order:{oid}")
        except Exception:
            logging.exception("CryptoBot createInvoice failed")
            await db.update_order(oid, status="rejected")
            return await cb.answer(t(lang, "crypto_err"), show_alert=True)
        await db.update_order(oid, invoice_id=str(inv["invoice_id"]))
        kb = InlineKeyboardBuilder()
        kb.button(text=t(lang, "btn_pay_link"), url=inv.get("bot_invoice_url") or inv["pay_url"])
        kb.button(text=t(lang, "btn_check"), callback_data=f"chk:{oid}")
        kb.button(text=t(lang, "btn_back"), callback_data=back)
        kb.adjust(1)
        await show(cb, t(lang, "crypto_invoice", id=oid, amount=f"{p['price_usd']:g}"), kb.as_markup())
        return await cb.answer()

    if method in ("ton", "usdt"):
        addr = await db.get_setting(f"wallet_{method}")
        if not addr:
            return await cb.answer(t(lang, "unavailable"), show_alert=True)
        net = ""
        if method == "usdt":
            n = await db.get_setting("usdt_network")
            net = f" ({esc(n)})" if n else ""
        oid = await db.create_order(uid, p["id"], method, f"{p['price_usd']:g}")
        kb = InlineKeyboardBuilder()
        kb.button(text=t(lang, "btn_paid"), callback_data=f"paid:{oid}")
        kb.button(text=t(lang, "btn_back"), callback_data=back)
        kb.adjust(1)
        text = t(
            lang, "manual_pay", id=oid, amount=f"{p['price_usd']:g}",
            coin=method.upper(), net=net, addr=esc(addr),
        )
        await show(cb, text, kb.as_markup())
        return await cb.answer()

    await cb.answer()


@router.callback_query(F.data.startswith("chk:"))
async def cb_check(cb: CallbackQuery, bot: Bot):
    lang = await ulang(cb.from_user.id)
    o = await db.get_order(int(cb.data.split(":")[1]))
    if not o or o["user_id"] != cb.from_user.id:
        return await cb.answer()
    if o["status"] != "pending":
        st = t(lang, "status").get(o["status"], o["status"])
        return await cb.answer(t(lang, "order_status", id=o["id"], status=st), show_alert=True)
    try:
        inv = await crypto.get_invoice(o["invoice_id"])
    except Exception:
        logging.exception("CryptoBot getInvoices failed")
        inv = None
    if inv and inv.get("status") == "paid":
        await mark_paid(bot, o["id"])
        await cb.answer("✅")
    else:
        await cb.answer(t(lang, "not_paid_yet"), show_alert=True)


@router.callback_query(F.data.startswith("paid:"))
async def cb_paid(cb: CallbackQuery, state: FSMContext):
    lang = await ulang(cb.from_user.id)
    o = await db.get_order(int(cb.data.split(":")[1]))
    if not o or o["user_id"] != cb.from_user.id or o["status"] != "pending":
        return await cb.answer()
    await state.set_state(Proof.waiting)
    await state.update_data(oid=o["id"])
    await cb.message.answer(t(lang, "send_proof"))
    await cb.answer()


@router.message(Proof.waiting, not_cmd)
async def got_proof(m: Message, state: FSMContext, bot: Bot):
    lang = await ulang(m.from_user.id)
    oid = (await state.get_data()).get("oid")
    await state.clear()
    o = await db.get_order(oid) if oid else None
    if not o or o["status"] != "pending":
        return
    await db.update_order(oid, status="review")
    text, kb = await order_card(oid)
    for aid in await admin_ids():
        try:
            await bot.send_message(aid, "🔎 <b>Проверьте перевод!</b>\n\n" + text, reply_markup=kb)
            await m.copy_to(aid)
        except Exception:
            pass
    await m.answer(t(lang, "proof_sent"), reply_markup=home_kb(lang))


# ---------------- Telegram Stars ----------------
@router.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    ok = False
    try:
        o = await db.get_order(int(q.invoice_payload.split(":")[1]))
        ok = bool(o and o["status"] == "pending" and o["user_id"] == q.from_user.id)
    except Exception:
        pass
    await q.answer(ok=ok, error_message=None if ok else "Order is not available")


@router.message(F.successful_payment)
async def stars_paid(m: Message, bot: Bot):
    sp = m.successful_payment
    oid = int(sp.invoice_payload.split(":")[1])
    await db.update_order(oid, charge_id=sp.telegram_payment_charge_id)
    await mark_paid(bot, oid)
