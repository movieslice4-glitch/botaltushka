import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BotCommand, Message
from aiogram import Router

import db
import handlers_admin
import handlers_user
from config import BOT_TOKEN, OWNER_IDS
from utils import BanMiddleware

logging.basicConfig(level=logging.INFO)

common = Router()


@common.message(Command("cancel"))
async def cancel(m: Message, state: FSMContext):
    await state.clear()
    await m.answer("❌ Отменено / Cancelled")


async def main():
    if not BOT_TOKEN:
        raise SystemExit("BOT_TOKEN не задан в переменных Railway")
    if not OWNER_IDS:
        logging.warning("ADMIN_IDS пуст: админ-панель будет недоступна")
    await db.init()
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher()
    # забаненные пользователи не могут пользоваться ботом
    for observer in (dp.message, dp.callback_query, dp.pre_checkout_query):
        observer.outer_middleware(BanMiddleware())
    dp.include_router(common)
    dp.include_router(handlers_admin.router)
    dp.include_router(handlers_user.router)
    await bot.set_my_commands([BotCommand(command="start", description="🏠 Меню / Menu")])
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


if __name__ == "__main__":
    asyncio.run(main())
