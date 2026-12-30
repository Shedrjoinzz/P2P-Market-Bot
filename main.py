import asyncio
import logging

import aiohttp
from aiogram import types
from aiogram.exceptions import TelegramNetworkError, TelegramUnauthorizedError

from loader import bot, dp
from src.database.dbase import DExecute
from src.database.dbsession import dispose_engine
from src.handlers import *  # noqa: F401,F403  (registration side effect)
from src.settings.config import (
    SWEEPS_ENABLED,
    TONCENTER_API_KEY,
    WITHDRAWALS_ENABLED,
)
from src.settings.set_commands import set_default_commands
from src.system import wallet_hd
from src.system.deal_expiry import while_expire_orders
from src.system.deposit_monitor import (
    toncenter_key_fingerprint,
    toncenter_key_ok,
    while_deposits,
)
from src.system.message_system import _messages
from src.system.middlewares.anti_spam import ThrottlingMiddleware
from src.system.middlewares.nav_tracker import nav_tracker
from src.system.middlewares.update_currency import while_method_update
from src.system.sweep_worker import while_sweeps
from src.system.withdrawal_worker import while_withdrawals

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


_rates_task = None
_orders_task = None
_deposits_task = None
_withdrawals_task = None
_sweeps_task = None


async def on_startup():
    global _rates_task, _orders_task, _deposits_task, _withdrawals_task, _sweeps_task
    _rates_task = asyncio.create_task(while_method_update(True))
    _orders_task = asyncio.create_task(while_expire_orders(True))
    if wallet_hd.deposits_enabled():
        _deposits_task = asyncio.create_task(while_deposits(True))
        if WITHDRAWALS_ENABLED:
            _withdrawals_task = asyncio.create_task(while_withdrawals(True))
        if SWEEPS_ENABLED:
            _sweeps_task = asyncio.create_task(while_sweeps(True))
    if not WITHDRAWALS_ENABLED:
        logger.warning(
            "WITHDRAWALS_ENABLED is off: the withdraw button replies "
            "'temporarily unavailable' and the withdrawal worker is not "
            "running. Set WITHDRAWALS_ENABLED=true in .env to enable."
        )
    elif not wallet_hd.deposits_enabled():
        logger.warning(
            "WITHDRAWALS_ENABLED=true but HD_WALLET_SEED is not set: "
            "withdrawal worker not started (requests would be accepted "
            "but never broadcast)"
        )
    if TONCENTER_API_KEY:
        logger.info(
            "TONCENTER_API_KEY loaded (%s); this mask must match "
            "the key @tonapibot shows you",
            toncenter_key_fingerprint(),
        )
        async with aiohttp.ClientSession() as session:
            if not await toncenter_key_ok(session):
                logger.warning(
                    "TONCENTER_API_KEY (%s) is rejected by "
                    "Toncenter (HTTP 401: key does not exist); "
                    "continuing WITHOUT it (anonymous 1 RPS tier) "
                    "instead of failing every GRAM call. To fix: "
                    "in @tonapibot open the Mainnet tab first "
                    "(a key created under Testnet is rejected "
                    "here), create a key there, copy it with the "
                    "copy icon, verify with curl -H "
                    '"X-API-Key: <key>"'
                    " https://toncenter.com/api/v3/masterchainInfo "
                    "(must be HTTP 200), paste it as the single "
                    "TONCENTER_API_KEY=<key> line in .env, and "
                    "restart.",
                    toncenter_key_fingerprint(),
                )
    await set_default_commands(bot, _messages.get("commands", {}))


async def on_shutdown():
    global _rates_task, _orders_task, _deposits_task, _withdrawals_task, _sweeps_task
    for task in (
        _rates_task,
        _orders_task,
        _deposits_task,
        _withdrawals_task,
        _sweeps_task,
    ):
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    _rates_task = None
    _orders_task = None
    _deposits_task = None
    _withdrawals_task = None
    _sweeps_task = None
    try:
        await dp.storage.close()
    except Exception:
        logger.debug("FSM storage close failed", exc_info=True)
    await dispose_engine()


dp.startup.register(on_startup)
dp.shutdown.register(on_shutdown)


async def global_error_handler(event: types.ErrorEvent) -> bool:
    """Log any unhandled handler/middleware exception and notify the user.

    aiogram 3 wraps the failure in an ErrorEvent carrying the original
    update; unwrap the concrete event before resolving the
    user/language. The full update is NOT logged: message text may
    contain payment details. Returning True marks the update as
    handled so polling keeps going.
    """
    exception = event.exception
    update = event.update
    logger.error(
        "Unhandled exception in update %s (%s)",
        getattr(update, "update_id", "?"),
        type(update).__name__,
        exc_info=(type(exception), exception, exception.__traceback__),
    )
    inner = getattr(update, "message", None) or getattr(update, "callback_query", None)
    lang_code = "en"
    from_user = getattr(inner, "from_user", None)
    if from_user is not None:
        try:
            user = await DExecute.select_user_all_info(from_user.id)
            if user is not None:
                lang_code = user.lang_code
        except Exception:
            logger.debug("Could not resolve language for error reply", exc_info=True)
    text = _messages["message"][lang_code]["error_generic"]
    try:
        if isinstance(inner, types.Message):
            await inner.answer(text)
        elif isinstance(inner, types.CallbackQuery):
            await inner.answer(text, show_alert=True)
    except Exception:
        logger.debug("Failed to notify user about unhandled error", exc_info=True)
    return True


dp.error.register(global_error_handler)


# Registered at import time so every entry point polling dp gets ban +
# anti-flood enforcement, not only the __main__ path.
dp.message.middleware(ThrottlingMiddleware("message", limit=1))
dp.callback_query.middleware(ThrottlingMiddleware("callback", limit=1))
# Registered after throttling => innermost: only updates that passed the
# throttle reach it. Keeps just the freshest navigation message active.
dp.callback_query.middleware(nav_tracker)


async def main():
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot, skip_updates=True)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except TelegramNetworkError:
        logger.error(
            "ОЩИБКА: Не удается подключиться к хосту, проверьте подключение к интернету"
        )
    except TelegramUnauthorizedError:
        logger.error("Токен недействителен!\nУкажите ТОКЕН!")
