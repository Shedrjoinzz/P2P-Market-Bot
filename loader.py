import logging
from urllib.parse import unquote, urlparse

from aiogram import BaseMiddleware, Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.redis import RedisStorage
from redis.asyncio import Redis as AsyncRedis

from src.settings.config import BOT_USERNAME, REDIS_URL, require_bot_token

logger = logging.getLogger(__name__)

bot = Bot(
    token=require_bot_token(),
    default=DefaultBotProperties(
        parse_mode=ParseMode.HTML,
        link_preview_is_disabled=True,
    ),
)


async def get_bot_username(bot_obj=None) -> str:
    """Public bot username for deep links (``t.me/<username>?start=...``).

    The Telegram API is the source of truth: ``bot.me()`` (aiogram
    caches the BotUser on the instance, so this is not a network call
    after the first) always matches ``BOT_TOKEN``, even if the bot was
    renamed in BotFather. The optional ``BOT_USERNAME`` env var is only
    a fallback for when getMe is unavailable. Returns "" when neither
    works; callers decide their fallback. Failures are never cached
    here, so the next call retries the API.
    """
    active_bot = bot_obj or bot
    try:
        me = await active_bot.me()
        username = (getattr(me, "username", None) or "").lstrip("@")
        if username:
            return username
    except Exception:
        logger.debug("Could not resolve bot username via getMe", exc_info=True)
    return BOT_USERNAME or ""


async def bot_link(payload: str, bot_obj=None, fallback: str | None = None) -> str:
    """``https://t.me/<bot>?start=<payload>`` deep link.

    Falls back to ``fallback`` (usually the bare payload, still
    copy-pasteable into the bot) when the username cannot be resolved.
    """
    username = await get_bot_username(bot_obj)
    if username:
        return f"https://t.me/{username}?start={payload}"
    return fallback if fallback is not None else payload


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
    # Bounded waits: a dead/unreachable Redis must fail fast instead
    # of hanging every FSM-touching handler (button spinners) forever.
    client = AsyncRedis(
        host=parts.hostname or "localhost",
        port=parts.port or 6379,
        db=int(parts.path.lstrip("/") or 0),
        password=unquote(parts.password) if parts.password else None,
        ssl=parts.scheme == "rediss",
        socket_connect_timeout=5,
        socket_timeout=5,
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
