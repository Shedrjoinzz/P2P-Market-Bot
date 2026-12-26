"""Best-effort order-event notifications to the counterparty.

Called after the DB transition has committed; delivery failures (user
blocked the bot, chat gone) are logged at debug level and never roll
back or mask the underlying state change.
"""

import logging

from aiogram import exceptions, types

from loader import bot
from src.processing import data_processing as datapro
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


async def notify_order_event(order, recipient_id: int, text_key: str) -> None:
    """Send a localized message about `order` to one party, if possible."""
    if recipient_id is None:
        return
    try:
        user = await datapro.processing_select_all_info_user(recipient_id)
        lang_code = user.lang_code if user is not None else "en"
        text = _messages["message"][lang_code][text_key].format(order_id=order.id)
        markup = types.InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    types.InlineKeyboardButton(
                        text=_messages["button"][lang_code]["open_order"],
                        callback_data=f"viewOrder_{order.id}",
                    )
                ]
            ]
        )
        await bot.send_message(recipient_id, text, reply_markup=markup)
    except exceptions.TelegramAPIError:
        logger.debug("Notification to %s failed (undeliverable?)", recipient_id)
    except Exception:
        logger.debug("Notification to %s failed", recipient_id, exc_info=True)
