"""Navigation tracker: keep only the freshest menu message interactive.

CryptoBot-style behaviour: when the user navigates (presses a button on
some menu message, or runs /start which sends a new menu), every older
navigation message loses its inline keyboard, so stale screens can no
longer be tapped. Tapping a button makes its message the latest one.

Registered on the callback_query observer AFTER ThrottlingMiddleware
(first registered = outermost in aiogram, so the tracker sits closest
to the handler and only sees updates that passed the throttle).
/start registers its freshly sent menu via ``activate`` directly.

State is a process-local {(chat_id, user_id): message_id} dict — fine
for a single polling instance; entries whose messages were deleted are
dropped lazily when Telegram rejects the edit.
"""

import logging

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError

logger = logging.getLogger(__name__)


class NavTrackingMiddleware(BaseMiddleware):
    def __init__(self):
        super().__init__()
        self._latest: dict[tuple[int, int], int] = {}

    async def activate(self, bot, chat_id: int, user_id: int, message_id: int):
        """Mark ``message_id`` as the user's current navigation message
        and strip the keyboard from the previously tracked one."""
        key = (chat_id, user_id)
        previous = self._latest.get(key)
        self._latest[key] = message_id
        if previous is None or previous == message_id:
            return
        try:
            await bot.edit_message_reply_markup(
                chat_id=chat_id, message_id=previous, reply_markup=None
            )
        except TelegramAPIError as exc:
            logger.debug(
                "Could not deactivate stale navigation message %s: %s",
                previous,
                exc,
            )

    async def __call__(self, handler, event, data):
        result = await handler(event, data)
        message = getattr(event, "message", None)
        from_user = getattr(event, "from_user", None)
        if message is not None and from_user is not None:
            chat = getattr(message, "chat", None)
            chat_id = getattr(chat, "id", None)
            message_id = getattr(message, "message_id", None)
            if chat_id is not None and message_id is not None:
                await self.activate(data.get("bot"), chat_id, from_user.id, message_id)
        return result


# Shared instance: middleware registration (main.py) and the /start
# handler must agree on the same tracking state.
nav_tracker = NavTrackingMiddleware()
