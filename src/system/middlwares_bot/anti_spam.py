"""Anti-flood + ban middleware for both callback queries and text messages.

Previously only ``on_process_callback_query`` was implemented, so every
text/FSM message handler bypassed both throttling and ban checks, and a
ban was only lifted when checked on its exact expiry day.
"""

import asyncio
import logging

from aiogram import types
from aiogram.dispatcher.handler import CancelHandler, current_handler
from aiogram.dispatcher.middlewares import BaseMiddleware
from aiogram.utils.exceptions import TelegramAPIError, Throttled

from loader import dp
from src.processing import data_processing as datapro
from src.system.ban_system import is_ban_user
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


class ThrottlingMiddleware(BaseMiddleware):

    def __init__(self, limit=2, key_prefix="antiflood"):
        self.rate_limit = limit
        self.prefix = key_prefix
        super().__init__()

    # -- helpers ---------------------------------------------------------

    def _limit_and_key(self):
        try:
            handler = current_handler.get()
        except LookupError:
            handler = None
        if handler:
            limit = getattr(handler, "throttling_rate_limit", self.rate_limit)
            key = getattr(
                handler, "throttling_key", f"{self.prefix}_{handler.__name__}"
            )
        else:
            limit = self.rate_limit
            key = f"{self.prefix}_message"
        return limit, key

    def _text(self, lang_code, key):
        messages = _messages.get("message", {})
        return (
            messages.get(lang_code, {}).get(key)
            or messages.get("en", {}).get(key)
            or key
        )

    async def _resolve_lang(self, user_id, fallback=None):
        user = await datapro.processing_select_all_info_user(user_id)
        if user:
            return user.lang_code
        return fallback if fallback in _messages.get("message", {}) else "en"

    async def _active_ban_text(self, user_id, lang_code):
        """Ban message if the user is currently banned, else None.

        is_ban_user lazily deletes expired bans, so an expired ban simply
        returns None here and the update proceeds normally.
        """
        if not await is_ban_user(user_id):
            return None
        info_ban = await datapro.processing_select_info_ban_user(user_id)
        text = self._text(lang_code, "ban")
        if info_ban and len(info_ban) >= 2 and info_ban.discription:
            text += f"\n\n<b>Description ban:</b>\n<i>-{info_ban.discription}</i>"
        return text

    async def _throttle(self, lang_code, notify, user_id):
        """Return True if allowed; on throttle, notify + sleep and return False."""
        dispatcher = dp.get_current()
        limit, key = self._limit_and_key()
        try:
            # user_id is explicit: Dispatcher.throttle would otherwise fall
            # back to the current-user context var. Equivalent bucket under
            # aiogram 2.25, but no reliance on context-var timing here.
            await dispatcher.throttle(key, rate=limit, user_id=user_id)
            return True
        except Throttled as throttled:
            if throttled.exceeded_count <= 5:
                await notify(self._text(lang_code, "time_take_user"))
            delta = max(throttled.rate - throttled.delta, 0)
            await asyncio.sleep(delta)
            return False

    # -- hooks -----------------------------------------------------------

    async def on_process_callback_query(self, call: types.CallbackQuery, data: dict):
        lang = await self._resolve_lang(
            call.from_user.id, getattr(call.from_user, "language_code", None)
        )

        ban_text = await self._active_ban_text(call.from_user.id, lang)
        if ban_text is not None:
            shown = False
            # Inline-message callbacks have call.message=None; media
            # messages cannot be text-edited. Fall back to callback answer.
            if call.message is not None:
                try:
                    await call.message.edit_text(ban_text)
                    shown = True
                except TelegramAPIError as exc:
                    logger.debug(
                        "Could not show ban message by editing callback message: %s",
                        exc,
                    )
            if not shown:
                try:
                    await call.answer(ban_text, show_alert=True)
                except TelegramAPIError as exc:
                    logger.debug(
                        "Could not show ban message in callback answer: %s", exc
                    )
            raise CancelHandler()

        async def notify(text):
            await call.answer(text, show_alert=True)

        if not await self._throttle(lang, notify, call.from_user.id):
            raise CancelHandler()

    async def on_process_message(self, message: types.Message, data: dict):
        lang = await self._resolve_lang(
            message.from_user.id, getattr(message.from_user, "language_code", None)
        )

        ban_text = await self._active_ban_text(message.from_user.id, lang)
        if ban_text is not None:
            try:
                await message.answer(ban_text)
            except TelegramAPIError as exc:
                logger.debug("Could not show ban message in message answer: %s", exc)
            raise CancelHandler()

        async def notify(text):
            await message.answer(text)

        if not await self._throttle(lang, notify, message.from_user.id):
            raise CancelHandler()
