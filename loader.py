import logging
from urllib.parse import unquote, urlparse

from aiogram import Bot, Dispatcher
from aiogram.contrib.fsm_storage.memory import MemoryStorage
from aiogram.contrib.fsm_storage.redis import RedisStorage2
from aiogram.contrib.middlewares.logging import LoggingMiddleware
from aiogram.types import ParseMode

from src.settings.config import REDIS_URL, require_bot_token

bot = Bot(
    token=require_bot_token(), parse_mode=ParseMode.HTML, disable_web_page_preview=True
)


def create_fsm_storage(redis_url: str | None):
    """FSM storage: Redis when REDIS_URL is set, else in-memory.

    Redis (any redis:// or rediss:// URL) makes FSM state survive
    restarts and lets several bot processes share it; unset means the
    dev/test default of MemoryStorage. The Redis client connects
    lazily, so a bogus URL fails on first update, not at import.
    """
    if not redis_url:
        return MemoryStorage()
    parts = urlparse(redis_url)
    if parts.scheme not in ("redis", "rediss"):
        raise RuntimeError(
            f"REDIS_URL must start with redis:// or rediss://, got {redis_url!r}"
        )
    return RedisStorage2(
        host=parts.hostname or "localhost",
        port=parts.port or 6379,
        db=int(parts.path.lstrip("/") or 0),
        password=unquote(parts.password) if parts.password else None,
        ssl=parts.scheme == "rediss",
    )


dp = Dispatcher(bot=bot, storage=create_fsm_storage(REDIS_URL))
dp.middleware.setup(LoggingMiddleware())
logging.info("Сервер запушен")
