import asyncio
import logging

from aiogram import executor, types
from aiogram.utils.exceptions import NetworkError, ValidationError

from loader import bot, dp
from src.database.dbsession import dispose_engine
from src.handlers import *
from src.processing import data_processing as datapro
from src.settings.set_commands import set_default_commands
from src.system.deal_expiry import while_expire_orders
from src.system.message_system import _messages
from src.system.middlewares.anti_spam import ThrottlingMiddleware
from src.system.middlewares.update_currency import while_method_update

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


_rates_task = None
_orders_task = None


async def on_startup(dispatcher):
    global _rates_task, _orders_task
    _rates_task = asyncio.create_task(while_method_update(True))
    _orders_task = asyncio.create_task(while_expire_orders(True))
    await set_default_commands(dispatcher, _messages.get("commands", {}))


async def on_shutdown(dispatcher):
    global _rates_task, _orders_task
    for task in (_rates_task, _orders_task):
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
    _rates_task = None
    _orders_task = None
    try:
        await dp.storage.close()
    except Exception:
        logger.debug("FSM storage close failed", exc_info=True)
    await dispose_engine()


@dp.errors_handler()
async def global_error_handler(update, exception):
    """Log any unhandled handler/middleware exception and notify the user.

    aiogram 2 passes a types.Update here (not Message/CallbackQuery), so
    unwrap the concrete event before resolving the user/language. The
    full update is NOT logged: message text may contain payment details.
    Returning True marks the update as handled so polling keeps going.
    """
    logger.error(
        "Unhandled exception in update %s (%s)",
        getattr(update, "update_id", "?"),
        type(update).__name__,
        exc_info=(type(exception), exception, exception.__traceback__),
    )
    event = getattr(update, "message", None) or getattr(update, "callback_query", None)
    lang_code = "en"
    from_user = getattr(event, "from_user", None)
    if from_user is not None:
        try:
            user = await datapro.processing_select_all_info_user(from_user.id)
            if user is not None:
                lang_code = user.lang_code
        except Exception:
            logger.debug("Could not resolve language for error reply", exc_info=True)
    text = _messages["message"][lang_code]["error_generic"]
    try:
        if isinstance(event, types.Message):
            await event.answer(text)
        elif isinstance(event, types.CallbackQuery):
            await event.answer(text, show_alert=True)
    except Exception:
        logger.debug("Failed to notify user about unhandled error", exc_info=True)
    return True


# Registered at import time (like LoggingMiddleware in loader.py) so
# every entry point polling dp gets ban + anti-flood enforcement, not
# only the __main__ path through start_bot().
dp.middleware.setup(ThrottlingMiddleware())


def start_bot():
    executor.start_polling(
        dp, on_startup=on_startup, on_shutdown=on_shutdown, skip_updates=True
    )


if __name__ == "__main__":
    try:
        start_bot()
    except NetworkError:
        logger.error(
            "ОЩИБКА: Не удается подключиться к хосту, проверьте подключение к интернету"
        )
    except ValidationError:
        logger.error("Токен недействителен!\nУкажите ТОКЕН!")
