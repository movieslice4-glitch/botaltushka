"""Telegram-бот: мониторинг OLX.ua и уведомления о выгодных объявлениях.

Логика "выгодности": цена объявления сравнивается с медианой цен уже
виденных объявлений по этому же поиску. Если цена ниже медианы на
заданный вами процент и больше - вам приходит уведомление.

Управление - через кнопки меню. Доступ: владелец (OWNER_ID) + пользователи,
которых владелец добавил в разделе "Доступ".
"""
import asyncio
import html
import logging
import os
import random
import re
import sqlite3
import statistics
import time

import httpx
from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BotCommand,
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

# ---------------------------------------------------------------- настройки
BOT_TOKEN = os.environ["BOT_TOKEN"]
OWNER_ID = int(os.environ["OWNER_ID"])  # ваш Telegram ID, управляет доступом
DATA_DIR = os.getenv("DATA_DIR", "./data")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "300"))  # секунд между кругами
PROXY_URL = os.getenv("PROXY_URL", "")  # необязательно: http://user:pass@host:port
MIN_SAMPLES = int(os.getenv("MIN_SAMPLES", "10"))  # минимум объявлений для медианы

OLX_API = "https://www.olx.ua/api/v1/offers/"
PAGE_SIZE = 40
SEED_PAGES = 3  # сколько страниц собрать при первом проходе для базы цен
CURRENCY = {"UAH": "грн", "USD": "$", "EUR": "€"}

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
)
log = logging.getLogger("olxbot")

# --------------------------------------------------------------------- база
SCHEMA = """
CREATE TABLE IF NOT EXISTS searches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    query TEXT NOT NULL,
    price_min INTEGER,
    price_max INTEGER,
    discount INTEGER NOT NULL DEFAULT 20,
    exclude TEXT NOT NULL DEFAULT '',
    active INTEGER NOT NULL DEFAULT 1,
    seeded INTEGER NOT NULL DEFAULT 0,
    created INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS seen (
    search_id INTEGER NOT NULL,
    offer_id INTEGER NOT NULL,
    title TEXT,
    price REAL,
    currency TEXT,
    url TEXT,
    first_seen INTEGER NOT NULL,
    PRIMARY KEY (search_id, offer_id)
);
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    added INTEGER NOT NULL
);
"""
_conn: sqlite3.Connection


def init_db() -> None:
    global _conn
    os.makedirs(DATA_DIR, exist_ok=True)
    _conn = sqlite3.connect(os.path.join(DATA_DIR, "olx.db"), check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    _conn.executescript(SCHEMA)
    cols = {r["name"] for r in _conn.execute("PRAGMA table_info(searches)")}
    for name, ddl in (
        ("last_check", "INTEGER"),
        ("last_error", "TEXT NOT NULL DEFAULT ''"),
        ("notified", "INTEGER NOT NULL DEFAULT 0"),
        ("seeded_at", "INTEGER"),
    ):
        if name not in cols:
            _conn.execute(f"ALTER TABLE searches ADD COLUMN {name} {ddl}")
    _conn.commit()


def is_allowed(user_id: int) -> bool:
    if user_id == OWNER_ID:
        return True
    row = _conn.execute(
        "SELECT 1 FROM users WHERE user_id = ?", (user_id,)
    ).fetchone()
    return row is not None


def active_searches():
    # поиски пользователей, у которых отозвали доступ, не обрабатываются
    return _conn.execute(
        "SELECT * FROM searches WHERE active = 1 AND "
        "(chat_id = ? OR chat_id IN (SELECT user_id FROM users))",
        (OWNER_ID,),
    ).fetchall()


def get_search(search_id: int, chat_id: int):
    return _conn.execute(
        "SELECT * FROM searches WHERE id = ? AND chat_id = ?", (search_id, chat_id)
    ).fetchone()


def is_seen(search_id: int, offer_id: int) -> bool:
    row = _conn.execute(
        "SELECT 1 FROM seen WHERE search_id = ? AND offer_id = ?",
        (search_id, offer_id),
    ).fetchone()
    return row is not None


def market_median(search_id: int, currency: str, skip_offer: int):
    rows = _conn.execute(
        "SELECT price FROM seen WHERE search_id = ? AND currency = ? "
        "AND offer_id != ? AND price > 0",
        (search_id, currency, skip_offer),
    ).fetchall()
    if len(rows) < MIN_SAMPLES:
        return None
    return statistics.median(r["price"] for r in rows)


def search_stats(search_id: int):
    """Сколько объявлений в базе и медиана цен в грн (для карточки поиска)."""
    total = _conn.execute(
        "SELECT COUNT(*) FROM seen WHERE search_id = ?", (search_id,)
    ).fetchone()[0]
    rows = _conn.execute(
        "SELECT price FROM seen WHERE search_id = ? AND currency = 'UAH' "
        "AND price > 0",
        (search_id,),
    ).fetchall()
    med = statistics.median(r["price"] for r in rows) if rows else None
    return total, med


def ago(ts) -> str:
    if not ts:
        return "ещё не было"
    d = int(time.time() - ts)
    if d < 60:
        return "только что"
    if d < 3600:
        return f"{d // 60} мин назад"
    if d < 86400:
        return f"{d // 3600} ч назад"
    return f"{d // 86400} дн назад"


def new_last_24h(s) -> int:
    """Сколько новых объявлений появилось по поиску за сутки (без стартовой базы)."""
    since = max(time.time() - 86400, (s["seeded_at"] or s["created"]))
    return _conn.execute(
        "SELECT COUNT(*) FROM seen WHERE search_id = ? AND first_seen > ?",
        (s["id"], since),
    ).fetchone()[0]


def health(s):
    """(иконка, текст): работает ли поиск прямо сейчас."""
    if not s["active"]:
        return "⏸", "На паузе"
    if s["last_error"]:
        return "⚠️", f"Ошибка: {s['last_error']}"
    if not s["last_check"]:
        return "⏳", "Ещё не проверялся"
    if time.time() - s["last_check"] > POLL_INTERVAL * 3 + 300:
        return "⚠️", "Давно не проверялся"
    return "✅", "Работает"


def set_error(search_id: int, text: str) -> None:
    _conn.execute("UPDATE searches SET last_error = ? WHERE id = ?", (text, search_id))
    _conn.commit()


# ------------------------------------------------------------------- OLX
def parse_offer(raw: dict):
    price = currency = None
    for p in raw.get("params") or []:
        if p.get("key") == "price":
            v = p.get("value") or {}
            price, currency = v.get("value"), v.get("currency")
    if not price or not currency:
        return None  # без цены (обмен, "договорная" и т.п.) пропускаем

    photo = None
    photos = raw.get("photos") or []
    if photos:
        link = photos[0].get("link") or ""
        photo = link.replace("{width}", "800").replace("{height}", "600")

    loc = raw.get("location") or {}
    city = (loc.get("city") or {}).get("name")
    region = (loc.get("region") or {}).get("name")
    return {
        "id": int(raw["id"]),
        "title": raw.get("title") or "",
        "description": raw.get("description") or "",
        "url": raw.get("url") or "",
        "price": float(price),
        "currency": currency,
        "photo": photo or None,
        "place": ", ".join(x for x in (city, region) if x),
    }


async def fetch_page(client: httpx.AsyncClient, s, offset: int) -> list:
    params = {
        "offset": offset,
        "limit": PAGE_SIZE,
        "query": s["query"],
        "sort_by": "created_at:desc",
    }
    if s["price_min"] is not None:
        params["filter_float_price:from"] = s["price_min"]
    if s["price_max"] is not None:
        params["filter_float_price:to"] = s["price_max"]
    r = await client.get(OLX_API, params=params)
    r.raise_for_status()
    return r.json().get("data") or []


def fmt_num(n) -> str:
    return f"{int(n):,}".replace(",", " ")


def fmt_price(price: float, currency: str) -> str:
    return fmt_num(price) + " " + CURRENCY.get(currency, currency)


ALERT_COOLDOWN = 6 * 3600  # не чаще раза в 6 часов на один тип проблемы
_last_alert: dict = {}


async def alert_owner(bot: Bot, key: str, text: str) -> None:
    """Сообщает владельцу о проблеме с OLX, чтобы она не оставалась молчаливой."""
    now = time.time()
    if now - _last_alert.get(key, 0) < ALERT_COOLDOWN:
        return
    _last_alert[key] = now
    try:
        await bot.send_message(OWNER_ID, text)
    except Exception as e:
        log.warning("alert failed: %s", e)


async def send_photo_safe(bot: Bot, client: httpx.AsyncClient, chat_id: int,
                          url: str, caption: str) -> bool:
    """Фото по ссылке; если Telegram не смог её забрать - скачиваем сами."""
    try:
        await bot.send_photo(chat_id, url, caption=caption)
        return True
    except Exception as e:
        log.info("send_photo by url failed: %s", e)
    try:
        r = await client.get(url, headers={"Accept": "image/*"})
        r.raise_for_status()
        await bot.send_photo(
            chat_id, BufferedInputFile(r.content, filename="photo.jpg"), caption=caption
        )
        return True
    except Exception as e:
        log.warning("send_photo by upload failed: %s", e)
    return False


async def notify(bot: Bot, client: httpx.AsyncClient, chat_id: int, o: dict,
                 drop: int) -> None:
    """Название, фото (если получится), ссылка, ниже - цена."""
    lines = [
        f"<b>{html.escape(o['title'][:150])}</b>",
        "",
        f"🔗 {html.escape(o['url'])}",
        "",
        f"💰 <b>{fmt_price(o['price'], o['currency'])}</b>  (на {drop}% ниже рынка)",
    ]
    if drop >= 70:
        lines += ["", "⚠️ Подозрительно дёшево, проверьте продавца"]
    text = "\n".join(lines)
    if o["photo"] and await send_photo_safe(bot, client, chat_id, o["photo"], text):
        return
    await bot.send_message(chat_id, text)


async def report_seed(bot: Bot, client: httpx.AsyncClient, s, fresh: list) -> None:
    """Итог первого прохода: сообщаем, что нашли, и сразу показываем лучшие цены."""
    chat_id = s["chat_id"]
    name = html.escape(s["query"])
    if not fresh:
        await bot.send_message(
            chat_id,
            f"🔎 <b>{name}</b>\n\nПо этому запросу ничего не нашлось. Проверьте "
            "название или уберите ограничения по цене и минус-слова.",
        )
        return

    deals = []
    for o in fresh:
        median = market_median(s["id"], o["currency"], o["id"])
        if median and o["price"] <= median * (1 - s["discount"] / 100):
            deals.append((o, round((1 - o["price"] / median) * 100)))
    deals.sort(key=lambda d: -d[1])

    total, med = search_stats(s["id"])
    if total < MIN_SAMPLES:
        text = (
            f"🔎 <b>{name}</b>\n\n✅ Нашёл всего {total} объявл. Для оценки выгоды "
            f"нужно хотя бы {MIN_SAMPLES}, поэтому лучше сделать запрос шире. "
            "Бот всё равно продолжит следить за новыми."
        )
    else:
        text = (
            f"🔎 <b>{name}</b>\n\n✅ База цен собрана: {total} объявл."
            + (f", медиана {fmt_num(med)} грн" if med else "")
            + "\n"
        )
        if deals:
            text += f"🔥 Выгодных прямо сейчас: {len(deals)}"
            if len(deals) > 5:
                text += " (показываю 5 лучших)"
        else:
            text += "Выгодных сейчас нет - напишу, как только появится."
    await bot.send_message(chat_id, text)

    if total >= MIN_SAMPLES:
        for o, drop in deals[:5]:
            await notify(bot, client, chat_id, o, drop)
            await asyncio.sleep(0.5)
        if deals:
            _conn.execute(
                "UPDATE searches SET notified = notified + ? WHERE id = ?",
                (min(len(deals), 5), s["id"]),
            )
            _conn.commit()


async def process_search(bot: Bot, client: httpx.AsyncClient, s) -> None:
    seeded = bool(s["seeded"])
    offers: list = []
    for page in range(1 if seeded else SEED_PAGES):
        batch = await fetch_page(client, s, page * PAGE_SIZE)
        offers.extend(batch)
        if len(batch) < PAGE_SIZE:
            break
        await asyncio.sleep(1.5)

    _conn.execute(
        "UPDATE searches SET last_check = ?, last_error = '' WHERE id = ?",
        (int(time.time()), s["id"]),
    )
    _conn.commit()

    exclude = [w.strip() for w in s["exclude"].lower().split(",") if w.strip()]
    fresh: list = []  # новые объявления этого прохода
    sent = 0
    for raw in reversed(offers):  # от старых к новым
        o = parse_offer(raw)
        if not o or is_seen(s["id"], o["id"]):
            continue
        haystack = (o["title"] + " " + o["description"]).lower()
        if any(w in haystack for w in exclude):
            continue

        if seeded:
            median = market_median(s["id"], o["currency"], o["id"])
            if median and o["price"] <= median * (1 - s["discount"] / 100):
                drop = round((1 - o["price"] / median) * 100)
                await notify(bot, client, s["chat_id"], o, drop)
                sent += 1
                await asyncio.sleep(0.5)

        _conn.execute(
            "INSERT OR IGNORE INTO seen VALUES (?, ?, ?, ?, ?, ?, ?)",
            (s["id"], o["id"], o["title"], o["price"], o["currency"], o["url"],
             int(time.time())),
        )
        fresh.append(o)
    _conn.commit()

    if not seeded:
        _conn.execute(
            "UPDATE searches SET seeded = 1, seeded_at = ? WHERE id = ?",
            (int(time.time()), s["id"]),
        )
        _conn.commit()
        log.info("search %s: база цен собрана (%d объявлений)", s["id"], len(fresh))
        await report_seed(bot, client, s, fresh)
    elif sent:
        _conn.execute(
            "UPDATE searches SET notified = notified + ? WHERE id = ?", (sent, s["id"])
        )
        _conn.commit()
        log.info("search %s: отправлено %d", s["id"], sent)


async def poller(bot: Bot) -> None:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        ),
        "Accept": "application/json",
        "Accept-Language": "uk-UA,uk;q=0.9,ru;q=0.8",
        "Referer": "https://www.olx.ua/",
    }
    async with httpx.AsyncClient(headers=headers, timeout=20,
                                 follow_redirects=True,
                                 proxy=PROXY_URL or None) as client:
        while True:
            for s in active_searches():
                try:
                    await process_search(bot, client, s)
                except httpx.HTTPStatusError as e:
                    code = e.response.status_code
                    log.warning("search %s: HTTP %s", s["id"], code)
                    set_error(s["id"], f"OLX вернул HTTP {code}")
                    hint = (
                        "Похоже, OLX блокирует запросы с этого сервера (обычно из-за IP дата-центра "
                        "или не из Украины). Решение: прокси с украинским IP в переменной "
                        "PROXY_URL или запуск бота с украинского IP."
                        if code in (403, 429)
                        else "Возможно, OLX изменил свой API."
                    )
                    await alert_owner(bot, f"http{code}",
                                      f"⚠️ OLX вернул ошибку HTTP {code}. {hint}")
                    if code in (403, 429):
                        await asyncio.sleep(120)  # нас притормозили - ждём
                except Exception:
                    log.exception("search %s failed", s["id"])
                    set_error(s["id"], "сбой при проверке (см. логи)")
                    await alert_owner(bot, "error",
                                      "⚠️ Ошибка при проверке OLX, детали в логах Railway.")
                await asyncio.sleep(random.uniform(3, 7))
            await asyncio.sleep(POLL_INTERVAL)


# ---------------------------------------------------------- тексты и кнопки
BTN_ADD = "➕ Новый поиск"
BTN_LIST = "📋 Мои поиски"
BTN_HELP = "ℹ️ Помощь"
BTN_ACCESS = "👥 Доступ"

WELCOME = (
    "👋 <b>Привет!</b>\n\n"
    "Я слежу за новыми объявлениями на <b>OLX.ua</b> по всей Украине и пишу, "
    "когда цена заметно ниже рынка.\n\n"
    "🔎 Создайте поиск, задайте условия - остальное я сделаю сам.\n"
    "Пользуйтесь меню внизу ↓"
)

HELP = (
    "ℹ️ <b>Как это работает</b>\n\n"
    "1️⃣ Создайте поиск: товар, диапазон цены, нужная скидка и минус-слова.\n"
    "2️⃣ Сначала я молча собираю базу цен по этому товару.\n"
    "3️⃣ Каждые несколько минут проверяю новые объявления на OLX.ua.\n"
    "4️⃣ Если цена ниже медианы на заданный процент - присылаю объявление "
    "с фото и ссылкой.\n\n"
    "💡 <b>Советы</b>\n"
    "• Чем конкретнее запрос (модель, объём памяти), тем точнее оценка.\n"
    "• Минус-слова отсекают чехлы, запчасти и «на разборку».\n"
    "• Скидка 70% и больше - частая примета обмана, проверяйте продавца.\n\n"
    "🩺 <b>Как понять, что поиск работает</b>\n"
    "Откройте 📋 Мои поиски и нужный поиск: там статус, время последней проверки "
    "и число новых объявлений за сутки. Если статус ✅, а уведомлений нет - "
    "значит, выгодных новых объявлений пока не было."
)

P_QUERY = (
    "🔎 <b>Новый поиск · шаг 1 из 5</b>\n\n"
    "Что ищем? Напишите название товара, например:\n<i>iphone 13 128gb</i>"
)
P_PMIN = (
    "💰 <b>Шаг 2 из 5 · Минимальная цена</b>\n\n"
    "Введите сумму в грн или нажмите «Пропустить»."
)
P_PMAX = (
    "💰 <b>Шаг 3 из 5 · Максимальная цена</b>\n\n"
    "Введите сумму в грн или нажмите «Пропустить»."
)
P_DISC = (
    "🎯 <b>Шаг 4 из 5 · Выгодная скидка</b>\n\n"
    "На сколько процентов ниже медианы цена считается выгодной?\n"
    "Выберите кнопкой или напишите число от 1 до 90."
)
P_EXCL = (
    "🚫 <b>Шаг 5 из 5 · Минус-слова</b>\n\n"
    "Объявления с этими словами будут пропускаться. Через запятую, например:\n"
    "<i>чехол, запчасти, разбит</i>"
)


def main_kb(user_id: int) -> ReplyKeyboardMarkup:
    row2 = [KeyboardButton(text=BTN_HELP)]
    if user_id == OWNER_ID:
        row2.append(KeyboardButton(text=BTN_ACCESS))
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=BTN_ADD), KeyboardButton(text=BTN_LIST)], row2],
        resize_keyboard=True,
        input_field_placeholder="Выберите действие в меню ↓",
    )


def kb_add(skip: bool = False, presets: bool = False) -> InlineKeyboardMarkup:
    rows = []
    if presets:
        rows.append([
            InlineKeyboardButton(text=f"−{v}%", callback_data=f"add:disc:{v}")
            for v in (10, 15, 20, 30, 40)
        ])
    last = []
    if skip:
        last.append(InlineKeyboardButton(text="⏭ Пропустить", callback_data="add:skip"))
    last.append(InlineKeyboardButton(text="✖️ Отмена", callback_data="add:cancel"))
    rows.append(last)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def fmt_range(s) -> str:
    lo, hi = s["price_min"], s["price_max"]
    if lo and hi:
        return f"{fmt_num(lo)} – {fmt_num(hi)} грн"
    if lo:
        return f"от {fmt_num(lo)} грн"
    if hi:
        return f"до {fmt_num(hi)} грн"
    return "любая"


def render_list(chat_id: int):
    rows = _conn.execute(
        "SELECT * FROM searches WHERE chat_id = ? ORDER BY id", (chat_id,)
    ).fetchall()
    kb = []
    for s in rows:
        icon = health(s)[0]
        kb.append([InlineKeyboardButton(
            text=f"{icon} {s['query'][:30]} · −{s['discount']}%",
            callback_data=f"s:open:{s['id']}",
        )])
    kb.append([InlineKeyboardButton(text="➕ Новый поиск", callback_data="add:new")])
    if rows:
        text = (
            f"📋 <b>Ваши поиски</b> · {len(rows)}\n\n"
            "Нажмите на поиск, чтобы открыть его настройки."
        )
    else:
        text = (
            "📋 <b>Поисков пока нет</b>\n\n"
            "Создайте первый - я начну следить за объявлениями."
        )
    return text, InlineKeyboardMarkup(inline_keyboard=kb)


def render_card(s):
    total, med = search_stats(s["id"])
    icon, status = health(s)
    ex = html.escape(s["exclude"]) if s["exclude"] else "нет"
    base = f"{total} объявл."
    if med:
        base += f" · медиана {fmt_num(med)} грн"
    text = (
        f"🔎 <b>{html.escape(s['query'])}</b>  <code>#{s['id']}</code>\n"
        "━━━━━━━━━━━━━━━━━\n"
        f"💰 Цена: {fmt_range(s)}\n"
        f"🎯 Выгодно: от −{s['discount']}% к медиане\n"
        f"🚫 Минус-слова: {ex}\n"
        f"📊 В базе: {base}\n"
        f"{icon} Статус: {status}\n"
        f"🕒 Последняя проверка: {ago(s['last_check'])}\n"
        f"🆕 Новых объявлений за 24 ч: {new_last_24h(s)}\n"
        f"📨 Уведомлений отправлено: {s['notified']}"
    )
    if icon == "✅" and s["seeded"] and not s["notified"]:
        text += "\n\nℹ️ Уведомлений пока нет: подходящих выгодных объявлений ещё не появлялось."
    if not s["seeded"]:
        text += "\n\n⏳ Собираю базу цен - это займёт пару минут."
    toggle = "⏸ Пауза" if s["active"] else "▶️ Включить"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text=toggle, callback_data=f"s:tog:{s['id']}"),
            InlineKeyboardButton(text="🗑 Удалить", callback_data=f"s:del:{s['id']}"),
        ],
        [InlineKeyboardButton(text="⬅️ К списку", callback_data="s:list")],
    ])
    return text, kb


def render_access():
    rows = _conn.execute("SELECT user_id FROM users ORDER BY added").fetchall()
    text = f"👥 <b>Доступ к боту</b>\n\n👑 Владелец: <code>{OWNER_ID}</code>\n"
    if rows:
        text += "\n✅ Есть доступ:\n" + "\n".join(
            f"• <code>{r['user_id']}</code>" for r in rows
        )
    else:
        text += "\nДругих пользователей нет."
    kb = [
        [InlineKeyboardButton(text=f"❌ Убрать {r['user_id']}",
                              callback_data=f"u:del:{r['user_id']}")]
        for r in rows
    ]
    kb.append([InlineKeyboardButton(text="➕ Добавить пользователя", callback_data="u:add")])
    return text, InlineKeyboardMarkup(inline_keyboard=kb)


async def edit(cb: CallbackQuery, text: str, kb=None) -> None:
    try:
        await cb.message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest:  # "message is not modified" и т.п.
        pass


async def strip_kb(cb: CallbackQuery) -> None:
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except TelegramBadRequest:
        pass


def parse_num(text: str):
    t = text.strip()
    if t in ("-", "0", ""):
        return None
    digits = re.sub(r"\D", "", t)
    if not digits:
        raise ValueError
    return int(digits)


# ------------------------------------------------------------------ Telegram
class Add(StatesGroup):
    query = State()
    pmin = State()
    pmax = State()
    discount = State()
    exclude = State()


class AddUser(StatesGroup):
    uid = State()


# Фильтры - именно async: синхронные функции aiogram запускает в отдельном
# потоке, а работа с SQLite из чужого потока падает с ошибкой.
async def _msg_allowed(m: Message) -> bool:
    return m.from_user is not None and is_allowed(m.from_user.id)


async def _cb_allowed(c: CallbackQuery) -> bool:
    return is_allowed(c.from_user.id)


async def _msg_owner(m: Message) -> bool:
    return m.from_user is not None and m.from_user.id == OWNER_ID


async def _cb_owner(c: CallbackQuery) -> bool:
    return c.from_user.id == OWNER_ID


async def _msg_denied(m: Message) -> bool:
    return m.from_user is not None and not is_allowed(m.from_user.id)


async def _cb_denied(c: CallbackQuery) -> bool:
    return not is_allowed(c.from_user.id)


router = Router()  # владелец и добавленные пользователи
router.message.filter(_msg_allowed)
router.callback_query.filter(_cb_allowed)

admin = Router()  # только владелец
admin.message.filter(_msg_owner)
admin.callback_query.filter(_cb_owner)

denied = Router()  # все остальные
denied.message.filter(_msg_denied)
denied.callback_query.filter(_cb_denied)


# --- главное меню (эти обработчики стоят первыми и работают в любом состоянии)
@router.message(Command("start"))
async def cmd_start(m: Message, state: FSMContext) -> None:
    await state.clear()
    await m.answer(WELCOME, reply_markup=main_kb(m.from_user.id))


@router.message(Command("help"))
@router.message(F.text == BTN_HELP)
async def show_help(m: Message, state: FSMContext) -> None:
    await state.clear()
    await m.answer(HELP, reply_markup=main_kb(m.from_user.id))


@router.message(Command("add"))
@router.message(F.text == BTN_ADD)
async def start_add(m: Message, state: FSMContext) -> None:
    await state.clear()
    await state.set_state(Add.query)
    await m.answer(P_QUERY, reply_markup=kb_add())


@router.message(Command("list"))
@router.message(F.text == BTN_LIST)
async def show_list(m: Message, state: FSMContext) -> None:
    await state.clear()
    text, kb = render_list(m.chat.id)
    await m.answer(text, reply_markup=kb)


@router.message(Command("cancel"))
async def cmd_cancel(m: Message, state: FSMContext) -> None:
    await state.clear()
    await m.answer("✖️ Отменено.", reply_markup=main_kb(m.from_user.id))


@router.message(F.text == BTN_ACCESS)
async def show_access(m: Message, state: FSMContext) -> None:
    await state.clear()
    if m.from_user.id != OWNER_ID:
        return
    text, kb = render_access()
    await m.answer(text, reply_markup=kb)


# --- создание поиска
@router.callback_query(F.data == "add:new")
async def cb_add_new(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.clear()
    await state.set_state(Add.query)
    await cb.message.answer(P_QUERY, reply_markup=kb_add())


@router.callback_query(F.data == "add:cancel")
async def cb_add_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer("Отменено")
    await state.clear()
    await edit(cb, "✖️ Создание поиска отменено.")


@router.message(Add.query)
async def add_query(m: Message, state: FSMContext) -> None:
    text = (m.text or "").strip()
    if len(text) < 2:
        await m.answer("Напишите название товара текстом.")
        return
    await state.update_data(query=text[:100])
    await state.set_state(Add.pmin)
    await m.answer(P_PMIN, reply_markup=kb_add(skip=True))


async def _after_pmin(msg: Message, state: FSMContext, value) -> None:
    await state.update_data(pmin=value)
    await state.set_state(Add.pmax)
    await msg.answer(P_PMAX, reply_markup=kb_add(skip=True))


async def _after_pmax(msg: Message, state: FSMContext, value) -> None:
    await state.update_data(pmax=value)
    await state.set_state(Add.discount)
    await msg.answer(P_DISC, reply_markup=kb_add(presets=True))


async def _after_disc(msg: Message, state: FSMContext, value: int) -> None:
    await state.update_data(discount=value)
    await state.set_state(Add.exclude)
    await msg.answer(P_EXCL, reply_markup=kb_add(skip=True))


async def _finish_add(msg: Message, state: FSMContext, exclude: str) -> None:
    d = await state.get_data()
    cur = _conn.execute(
        "INSERT INTO searches (chat_id, query, price_min, price_max, discount, "
        "exclude, created) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (msg.chat.id, d["query"], d.get("pmin"), d.get("pmax"), d["discount"],
         exclude, int(time.time())),
    )
    _conn.commit()
    await state.clear()
    s = get_search(cur.lastrowid, msg.chat.id)
    text, kb = render_card(s)
    await msg.answer(
        "✅ <b>Поиск создан!</b>\n"
        "Дальше пришлю только выгодные новые объявления.\n\n" + text,
        reply_markup=kb,
    )


@router.message(Add.pmin)
async def add_pmin(m: Message, state: FSMContext) -> None:
    try:
        v = parse_num(m.text or "")
    except ValueError:
        await m.answer("Нужно число, например: 5000")
        return
    await _after_pmin(m, state, v)


@router.message(Add.pmax)
async def add_pmax(m: Message, state: FSMContext) -> None:
    try:
        v = parse_num(m.text or "")
    except ValueError:
        await m.answer("Нужно число, например: 20000")
        return
    d = await state.get_data()
    if v is not None and d.get("pmin") and v < d["pmin"]:
        await m.answer("Максимум меньше минимума. Введите ещё раз.")
        return
    await _after_pmax(m, state, v)


@router.message(Add.discount)
async def add_discount(m: Message, state: FSMContext) -> None:
    try:
        v = parse_num(m.text or "")
    except ValueError:
        await m.answer("Нужно число от 1 до 90.")
        return
    v = v or 20
    if not 1 <= v <= 90:
        await m.answer("Введите значение от 1 до 90.")
        return
    await _after_disc(m, state, v)


@router.message(Add.exclude)
async def add_exclude(m: Message, state: FSMContext) -> None:
    text = (m.text or "").strip()
    await _finish_add(m, state, "" if text == "-" else text.lower()[:200])


@router.callback_query(F.data == "add:skip")
async def cb_add_skip(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    cur = await state.get_state()
    await strip_kb(cb)
    if cur == Add.pmin.state:
        await _after_pmin(cb.message, state, None)
    elif cur == Add.pmax.state:
        await _after_pmax(cb.message, state, None)
    elif cur == Add.exclude.state:
        await _finish_add(cb.message, state, "")


@router.callback_query(F.data.startswith("add:disc:"))
async def cb_add_disc(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    if await state.get_state() != Add.discount.state:
        return
    await strip_kb(cb)
    await _after_disc(cb.message, state, int(cb.data.split(":")[2]))


# --- мои поиски
@router.callback_query(F.data == "s:list")
async def cb_list(cb: CallbackQuery) -> None:
    await cb.answer()
    text, kb = render_list(cb.message.chat.id)
    await edit(cb, text, kb)


@router.callback_query(F.data.startswith("s:open:"))
async def cb_open(cb: CallbackQuery) -> None:
    await cb.answer()
    s = get_search(int(cb.data.split(":")[2]), cb.message.chat.id)
    if not s:
        text, kb = render_list(cb.message.chat.id)
        await edit(cb, text, kb)
        return
    text, kb = render_card(s)
    await edit(cb, text, kb)


@router.callback_query(F.data.startswith("s:tog:"))
async def cb_toggle(cb: CallbackQuery) -> None:
    sid = int(cb.data.split(":")[2])
    s = get_search(sid, cb.message.chat.id)
    if not s:
        await cb.answer("Поиск не найден")
        return
    new = 0 if s["active"] else 1
    _conn.execute("UPDATE searches SET active = ? WHERE id = ?", (new, sid))
    if new:
        _conn.execute(
            "UPDATE searches SET last_check = NULL, last_error = '' WHERE id = ?", (sid,)
        )
    _conn.commit()
    await cb.answer("▶️ Включён" if new else "⏸ Поставлен на паузу")
    text, kb = render_card(get_search(sid, cb.message.chat.id))
    await edit(cb, text, kb)


@router.callback_query(F.data.startswith("s:del:"))
async def cb_delete_ask(cb: CallbackQuery) -> None:
    await cb.answer()
    sid = int(cb.data.split(":")[2])
    s = get_search(sid, cb.message.chat.id)
    if not s:
        return
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"s:delok:{sid}"),
        InlineKeyboardButton(text="⬅️ Нет", callback_data=f"s:open:{sid}"),
    ]])
    await edit(
        cb,
        f"🗑 Удалить поиск <b>{html.escape(s['query'])}</b>?\n"
        "Вся собранная база цен тоже будет удалена.",
        kb,
    )


@router.callback_query(F.data.startswith("s:delok:"))
async def cb_delete_ok(cb: CallbackQuery) -> None:
    sid = int(cb.data.split(":")[2])
    if get_search(sid, cb.message.chat.id):
        _conn.execute("DELETE FROM searches WHERE id = ?", (sid,))
        _conn.execute("DELETE FROM seen WHERE search_id = ?", (sid,))
        _conn.commit()
    await cb.answer("Удалено")
    text, kb = render_list(cb.message.chat.id)
    await edit(cb, text, kb)


# --- доступ (только владелец)
@admin.callback_query(F.data == "u:add")
async def cb_user_add(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    await state.set_state(AddUser.uid)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✖️ Отмена", callback_data="u:cancel")]
    ])
    await cb.message.answer(
        "➕ <b>Добавить пользователя</b>\n\n"
        "Отправьте его Telegram ID (только цифры).\n"
        "Узнать ID можно так: человек пишет этому боту, и бот покажет его ID.",
        reply_markup=kb,
    )


@admin.callback_query(F.data == "u:cancel")
async def cb_user_cancel(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer("Отменено")
    await state.clear()
    await edit(cb, "✖️ Отменено.")


@admin.message(AddUser.uid)
async def add_user_id(m: Message, state: FSMContext) -> None:
    text = (m.text or "").strip()
    if not text.isdigit():
        await m.answer("Нужны только цифры. Попробуйте ещё раз или нажмите «Отмена».")
        return
    uid = int(text)
    if uid == OWNER_ID:
        await m.answer("Вы и так владелец.")
        return
    _conn.execute(
        "INSERT OR IGNORE INTO users (user_id, added) VALUES (?, ?)",
        (uid, int(time.time())),
    )
    _conn.commit()
    await state.clear()
    await m.answer(f"✅ Доступ выдан: <code>{uid}</code>")
    t, kb = render_access()
    await m.answer(t, reply_markup=kb)


@admin.callback_query(F.data.startswith("u:del:"))
async def cb_user_del(cb: CallbackQuery) -> None:
    uid = int(cb.data.split(":")[2])
    _conn.execute("DELETE FROM users WHERE user_id = ?", (uid,))
    _conn.commit()
    await cb.answer("Доступ отозван")
    text, kb = render_access()
    await edit(cb, text, kb)


def _parse_id(command: CommandObject):
    arg = (command.args or "").strip()
    return int(arg) if arg.isdigit() else None


@admin.message(Command("adduser"))
async def cmd_adduser(m: Message, command: CommandObject) -> None:
    uid = _parse_id(command)
    if uid is None:
        await m.answer("Укажите числовой ID, например: /adduser 123456789")
        return
    if uid != OWNER_ID:
        _conn.execute(
            "INSERT OR IGNORE INTO users (user_id, added) VALUES (?, ?)",
            (uid, int(time.time())),
        )
        _conn.commit()
    await m.answer(f"✅ Доступ выдан: <code>{uid}</code>")


@admin.message(Command("deluser"))
async def cmd_deluser(m: Message, command: CommandObject) -> None:
    uid = _parse_id(command)
    if uid is None:
        await m.answer("Укажите числовой ID, например: /deluser 123456789")
        return
    cur = _conn.execute("DELETE FROM users WHERE user_id = ?", (uid,))
    _conn.commit()
    await m.answer(
        f"Доступ отозван: <code>{uid}</code>" if cur.rowcount
        else "Такого пользователя в списке нет."
    )


# --- нет доступа
@denied.message()
async def no_access_msg(m: Message) -> None:
    if m.chat.type == "private":  # в группах молчим
        await m.answer(
            "🔒 <b>У вас нет доступа к этому боту.</b>\n\n"
            f"Ваш ID: <code>{m.from_user.id}</code>\n"
            "Передайте его владельцу, чтобы он вас добавил."
        )


@denied.callback_query()
async def no_access_cb(cb: CallbackQuery) -> None:
    await cb.answer("Нет доступа", show_alert=True)


# ---------------------------------------------------------------------- main
async def poller_forever(bot: Bot) -> None:
    while True:
        try:
            await poller(bot)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("poller crashed, restarting in 30s")
            await asyncio.sleep(30)


async def main() -> None:
    init_db()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    await bot.set_my_commands([
        BotCommand(command="start", description="Главное меню"),
        BotCommand(command="add", description="Новый поиск"),
        BotCommand(command="list", description="Мои поиски"),
        BotCommand(command="help", description="Как это работает"),
        BotCommand(command="cancel", description="Отменить действие"),
    ])
    dp = Dispatcher()
    dp.include_router(router)
    dp.include_router(admin)
    dp.include_router(denied)
    task = asyncio.create_task(poller_forever(bot))
    try:
        await dp.start_polling(bot)
    finally:
        task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
