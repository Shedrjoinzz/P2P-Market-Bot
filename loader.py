import logging

from aiogram import Bot, Dispatcher
from aiogram.contrib.fsm_storage.memory import MemoryStorage
from aiogram.contrib.middlewares.logging import LoggingMiddleware
from aiogram.types import ParseMode

from src.settings.config import require_bot_token

bot = Bot(
    token=require_bot_token(), parse_mode=ParseMode.HTML, disable_web_page_preview=True
)
dp = Dispatcher(bot=bot, storage=MemoryStorage())
dp.middleware.setup(LoggingMiddleware())
logging.info("Сервер запушен")
