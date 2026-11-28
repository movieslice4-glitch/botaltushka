"""Telegram-бот: мониторинг OLX.ua и уведомления о выгодных объявлениях.

Логика "выгодности": цена объявления сравнивается с медианой цен уже
виденных объявлений по этому же поиску. Если цена ниже медианы на
заданный вами процент и больше - вам приходит уведомление.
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
from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import Message

# ---------------------------------------------------------------- настройки
BOT_TOKEN = os.environ["BOT_TOKEN"]
DATA_DIR = os.getenv("DATA_DIR", "./data")
POLL_INTERVAL = int(os.getenv("POLL_INTERVAL", "300"))  # секунд между кругами
MIN_SAMPLES = int(os.getenv("MIN_SAMPLES", "10"))  # минимум объявлений для медианы
OWNER_ID = int(os.environ["OWNER_ID"])  # ваш Telegram ID, управляет доступом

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
    _conn = sqlite3.connect(os.path.join(DATA_DIR, "olx.db"))
    _conn.row_factory = sqlite3.Row
    _conn.executescript(SCHEMA)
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


def fmt_price(price: float, currency: str) -> str:
    return f"{int(price):,}".replace(",", " ") + " " + CURRENCY.get(currency, currency)


async def notify(bot: Bot, chat_id: int, o: dict, median: float, drop: int) -> None:
    warn = "\n⚠️ Подозрительно дёшево, проверьте объявление" if drop >= 70 else ""
    text = (
        f"🔥 <b>{html.escape(o['title'])}</b>\n"
        f"💰 {fmt_price(o['price'], o['currency'])} "
        f"(на {drop}% ниже медианы {fmt_price(median, o['currency'])})\n"
        f"📍 {html.escape(o['place'] or 'не указано')}{warn}\n"
        f"🔗 {o['url']}"
    )
    try:
        if o["photo"]:
            await bot.send_photo(chat_id, o["photo"], caption=text)
            return
    except Exception as e:  # фото не загрузилось - шлём текстом
        log.warning("send_photo failed: %s", e)
    await bot.send_message(chat_id, text)


async def process_search(bot: Bot, client: httpx.AsyncClient, s) -> None:
    seeded = bool(s["seeded"])
    offers: list = []
    for page in range(1 if seeded else SEED_PAGES):
        batch = await fetch_page(client, s, page * PAGE_SIZE)
        offers.extend(batch)
        if len(batch) < PAGE_SIZE:
            break
        await asyncio.sleep(1.5)

    exclude = [w for w in s["exclude"].lower().split(",") if w.strip()]
    sent = 0
    for raw in reversed(offers):  # от старых к новым
        o = parse_offer(raw)
        if not o or is_seen(s["id"], o["id"]):
            continue
        haystack = (o["title"] + " " + o["description"]).lower()
        if any(w.strip() in haystack for w in exclude):
            continue

        if seeded:
            median = market_median(s["id"], o["currency"], o["id"])
            if median and o["price"] <= median * (1 - s["discount"] / 100):
                drop = round((1 - o["price"] / median) * 100)
                await notify(bot, s["chat_id"], o, median, drop)
                sent += 1
                await asyncio.sleep(0.5)

        _conn.execute(
            "INSERT OR IGNORE INTO seen VALUES (?, ?, ?, ?, ?, ?, ?)",
            (s["id"], o["id"], o["title"], o["price"], o["currency"], o["url"],
             int(time.time())),
        )
    if not seeded:
        _conn.execute("UPDATE searches SET seeded = 1 WHERE id = ?", (s["id"],))
        log.info("search %s: база цен собрана (%d объявлений)", s["id"], len(offers))
    _conn.commit()
    if sent:
        log.info("search %s: отправлено %d", s["id"], sent)


async def poller(bot: Bot) -> None:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
        ),
        "Accept": "application/json",
        "Accept-Language": "uk-UA,uk;q=0.9,ru;q=0.8",
    }
    async with httpx.AsyncClient(headers=headers, timeout=20,
                                 follow_redirects=True) as client:
        while True:
            for s in active_searches():
                try:
                    await process_search(bot, client, s)
                except httpx.HTTPStatusError as e:
                    log.warning("search %s: HTTP %s", s["id"], e.response.status_code)
                    if e.response.status_code in (403, 429):
                        await asyncio.sleep(120)  # нас притормозили - ждём
                except Exception:
                    log.exception("search %s failed", s["id"])
                await asyncio.sleep(random.uniform(3, 7))
            await asyncio.sleep(POLL_INTERVAL)


# ------------------------------------------------------------------ Telegram
router = Router()  # обычные команды: владелец и добавленные пользователи
router.message.filter(
    lambda m: m.from_user is not None and is_allowed(m.from_user.id)
)

admin = Router()  # управление доступом: только владелец
admin.message.filter(lambda m: m.from_user is not None and m.from_user.id == OWNER_ID)

denied = Router()  # все остальные
denied.message.filter(
    lambda m: m.from_user is not None and not is_allowed(m.from_user.id)
)


class Add(StatesGroup):
    query = State()
    pmin = State()
    pmax = State()
    discount = State()
    exclude = State()


def parse_num(text: str):
    t = text.strip()
    if t in ("-", "0", ""):
        return None
    digits = re.sub(r"\D", "", t)
    if not digits:
        raise ValueError
    return int(digits)


HELP = (
    "Я слежу за новыми объявлениями на OLX.ua и пишу, когда цена заметно ниже рынка.\n\n"
    "/add - добавить поиск\n"
    "/list - мои поиски\n"
    "/pause N, /resume N - пауза и возобновление\n"
    "/del N - удалить поиск\n"
    "/cancel - отменить добавление"
)


ADMIN_HELP = (
    "\n\nДоступ (только для владельца):\n"
    "/adduser ID - разрешить пользователю пользоваться ботом\n"
    "/deluser ID - отозвать доступ\n"
    "/users - список пользователей с доступом"
)


@router.message(Command("start", "help"))
async def cmd_start(m: Message) -> None:
    extra = ADMIN_HELP if m.from_user.id == OWNER_ID else ""
    await m.answer(HELP + extra)


@router.message(Command("cancel"))
async def cmd_cancel(m: Message, state: FSMContext) -> None:
    await state.clear()
    await m.answer("Отменено.")


@router.message(Command("add"))
async def add_start(m: Message, state: FSMContext) -> None:
    await state.set_state(Add.query)
    await m.answer("Что ищем? Например: <i>iphone 13 128gb</i>")


@router.message(Add.query)
async def add_query(m: Message, state: FSMContext) -> None:
    if not m.text or len(m.text) < 2:
        await m.answer("Напишите текст запроса.")
        return
    await state.update_data(query=m.text.strip())
    await state.set_state(Add.pmin)
    await m.answer("Минимальная цена в грн? Число или «-», чтобы пропустить.")


@router.message(Add.pmin)
async def add_pmin(m: Message, state: FSMContext) -> None:
    try:
        v = parse_num(m.text or "")
    except ValueError:
        await m.answer("Нужно число или «-».")
        return
    await state.update_data(pmin=v)
    await state.set_state(Add.pmax)
    await m.answer("Максимальная цена в грн? Число или «-».")


@router.message(Add.pmax)
async def add_pmax(m: Message, state: FSMContext) -> None:
    try:
        v = parse_num(m.text or "")
    except ValueError:
        await m.answer("Нужно число или «-».")
        return
    data = await state.get_data()
    if v is not None and data.get("pmin") and v < data["pmin"]:
        await m.answer("Максимум меньше минимума. Введите ещё раз.")
        return
    await state.update_data(pmax=v)
    await state.set_state(Add.discount)
    await m.answer(
        "Насколько процентов ниже медианы считать предложение выгодным? "
        "Число или «-» (по умолчанию 20)."
    )


@router.message(Add.discount)
async def add_discount(m: Message, state: FSMContext) -> None:
    try:
        v = parse_num(m.text or "")
    except ValueError:
        await m.answer("Нужно число или «-».")
        return
    if v is not None and not 1 <= v <= 90:
        await m.answer("Введите значение от 1 до 90.")
        return
    await state.update_data(discount=v or 20)
    await state.set_state(Add.exclude)
    await m.answer(
        "Минус-слова через запятую (объявления с ними пропускаются), "
        "например: <i>чехол, запчасти, разбит</i>. Или «-»."
    )


@router.message(Add.exclude)
async def add_exclude(m: Message, state: FSMContext) -> None:
    d = await state.get_data()
    text = (m.text or "").strip()
    exclude = "" if text == "-" else text.lower()
    cur = _conn.execute(
        "INSERT INTO searches (chat_id, query, price_min, price_max, discount, "
        "exclude, created) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (m.chat.id, d["query"], d.get("pmin"), d.get("pmax"), d["discount"],
         exclude, int(time.time())),
    )
    _conn.commit()
    await state.clear()
    await m.answer(
        f"Поиск #{cur.lastrowid} добавлен.\n"
        "Первый проход соберёт базу цен без уведомлений, дальше буду писать "
        "только о выгодных новых объявлениях."
    )


@router.message(Command("list"))
async def cmd_list(m: Message) -> None:
    rows = _conn.execute(
        "SELECT * FROM searches WHERE chat_id = ? ORDER BY id", (m.chat.id,)
    ).fetchall()
    if not rows:
        await m.answer("Поисков пока нет. Добавьте через /add")
        return
    lines = []
    for s in rows:
        price = f"{s['price_min'] or 0}-{s['price_max'] or '∞'} грн"
        status = "▶️" if s["active"] else "⏸"
        ex = f", минус: {html.escape(s['exclude'])}" if s["exclude"] else ""
        lines.append(
            f"{status} #{s['id']} <b>{html.escape(s['query'])}</b> | {price} | "
            f"от -{s['discount']}%{ex}"
        )
    await m.answer("\n".join(lines))


async def _set_active(m: Message, command: CommandObject, value: int) -> None:
    if not command.args or not command.args.strip().isdigit():
        await m.answer("Укажите номер поиска, например: /pause 1")
        return
    cur = _conn.execute(
        "UPDATE searches SET active = ? WHERE id = ? AND chat_id = ?",
        (value, int(command.args), m.chat.id),
    )
    _conn.commit()
    await m.answer("Готово." if cur.rowcount else "Такого поиска нет.")


@router.message(Command("pause"))
async def cmd_pause(m: Message, command: CommandObject) -> None:
    await _set_active(m, command, 0)


@router.message(Command("resume"))
async def cmd_resume(m: Message, command: CommandObject) -> None:
    await _set_active(m, command, 1)


@router.message(Command("del"))
async def cmd_del(m: Message, command: CommandObject) -> None:
    if not command.args or not command.args.strip().isdigit():
        await m.answer("Укажите номер поиска, например: /del 1")
        return
    sid = int(command.args)
    cur = _conn.execute(
        "DELETE FROM searches WHERE id = ? AND chat_id = ?", (sid, m.chat.id)
    )
    if cur.rowcount:
        _conn.execute("DELETE FROM seen WHERE search_id = ?", (sid,))
    _conn.commit()
    await m.answer("Удалено." if cur.rowcount else "Такого поиска нет.")


def _parse_id(command: CommandObject):
    arg = (command.args or "").strip()
    return int(arg) if arg.isdigit() else None


@admin.message(Command("adduser"))
async def cmd_adduser(m: Message, command: CommandObject) -> None:
    uid = _parse_id(command)
    if uid is None:
        await m.answer("Укажите числовой ID, например: /adduser 123456789")
        return
    if uid == OWNER_ID:
        await m.answer("Вы и так владелец.")
        return
    _conn.execute(
        "INSERT OR IGNORE INTO users (user_id, added) VALUES (?, ?)",
        (uid, int(time.time())),
    )
    _conn.commit()
    await m.answer(f"Доступ выдан: <code>{uid}</code>")


@admin.message(Command("deluser"))
async def cmd_deluser(m: Message, command: CommandObject) -> None:
    uid = _parse_id(command)
    if uid is None:
        await m.answer("Укажите числовой ID, например: /deluser 123456789")
        return
    cur = _conn.execute("DELETE FROM users WHERE user_id = ?", (uid,))
    _conn.commit()
    await m.answer(
        f"Доступ отозван: <code>{uid}</code>. Его поиски больше не проверяются."
        if cur.rowcount
        else "Такого пользователя в списке нет."
    )


@admin.message(Command("users"))
async def cmd_users(m: Message) -> None:
    rows = _conn.execute("SELECT user_id FROM users ORDER BY added").fetchall()
    if not rows:
        await m.answer("Кроме вас, доступа ни у кого нет.")
        return
    await m.answer(
        "Доступ есть у:\n" + "\n".join(f"<code>{r['user_id']}</code>" for r in rows)
    )


@denied.message()
async def no_access(m: Message) -> None:
    if m.chat.type == "private":  # в группах молчим
        await m.answer(
            "У вас нет доступа к этому боту.\n"
            f"Ваш ID: <code>{m.from_user.id}</code>. "
            "Передайте его владельцу, чтобы он добавил вас."
        )


# ---------------------------------------------------------------------- main
async def main() -> None:
    init_db()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    dp.include_router(admin)
    dp.include_router(router)
    dp.include_router(denied)
    task = asyncio.create_task(poller(bot))
    try:
        await dp.start_polling(bot)
    finally:
        task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
