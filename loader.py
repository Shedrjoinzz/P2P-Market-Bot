import logging
from urllib.parse import unquote, urlparse

from aiogram import BaseMiddleware, Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage
from redis.asyncio import Redis as AsyncRedis

from src.settings.config import REDIS_URL, require_bot_token

logger = logging.getLogger(__name__)

bot = Bot(
    token=require_bot_token(),
    default=DefaultBotProperties(
        parse_mode=ParseMode.HTML,
        link_preview_is_disabled=True,
    ),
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
    client = AsyncRedis(
        host=parts.hostname or "localhost",
        port=parts.port or 6379,
        db=int(parts.path.lstrip("/") or 0),
        password=unquote(parts.password) if parts.password else None,
        ssl=parts.scheme == "rediss",
    )
    return RedisStorage(client)


class _LoggingMiddleware(BaseMiddleware):
    """Minimal update logger (aiogram 3 ships no LoggingMiddleware).

    Logs only the update type and user id -- never message text, which
    may contain payment details.
    """

    async def __call__(self, handler, event, data):
        user = getattr(event, "from_user", None)
        logger.debug(
            "Update %s from user %s",
            type(event).__name__,
            getattr(user, "id", "?"),
        )
        return await handler(event, data)


dp = Dispatcher(storage=create_fsm_storage(REDIS_URL))
router = Router()
dp.include_router(router)
dp.update.middleware(_LoggingMiddleware())
logging.info("Сервер запушен")
