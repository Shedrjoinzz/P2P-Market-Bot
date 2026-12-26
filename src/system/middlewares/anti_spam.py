"""Anti-flood + ban middleware for both callback queries and text messages.

Registered separately on the message and callback_query observers
(see main.py). Returning without calling the next handler swallows
the update (the aiogram 3 way; v2 raised CancelHandler).

Previously only ``on_process_callback_query`` was implemented, so every
text/FSM message handler bypassed both throttling and ban checks, and a
ban was only lifted when checked on its exact expiry day.
"""

import asyncio
import logging
import time

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError

from src.processing import data_processing as datapro
from src.system.ban_system import is_ban_user
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


class ThrottlingMiddleware(BaseMiddleware):
    """Per-user rate limit + ban enforcement, one instance per event kind.

    Throttle buckets are keyed by (user_id, kind): a user may perform
    one action per ``limit`` seconds per event kind. The first call
    sets the bucket; calls inside the window are notified (up to 5
    times), slept out, and dropped. aiogram 3 has no built-in
    ``Dispatcher.throttle``, hence the local bucket dict.
    """

    def __init__(self, kind="message", limit=2, key_prefix="antiflood"):
        super().__init__()
        self.kind = kind
        self.rate_limit = limit
        self.prefix = key_prefix
        self._buckets: dict = {}

    # -- helpers ---------------------------------------------------------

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
        if info_ban and len(info_ban) >= 2 and info_ban.description:
            text += f"\n\n<b>Description ban:</b>\n<i>-{info_ban.description}</i>"
        return text

    async def _notify(self, event, text):
        if self.kind == "callback":
            await event.answer(text, show_alert=True)
        else:
            await event.answer(text)

    async def _notify_ban(self, event, ban_text):
        if self.kind != "callback":
            try:
                await event.answer(ban_text)
            except TelegramAPIError as exc:
                logger.debug("Could not show ban message in message answer: %s", exc)
            return
        shown = False
        # Inline-message callbacks have event.message=None; media
        # messages cannot be text-edited. Fall back to callback answer.
        if event.message is not None:
            try:
                await event.message.edit_text(ban_text)
                shown = True
            except TelegramAPIError as exc:
                logger.debug(
                    "Could not show ban message by editing callback message: %s",
                    exc,
                )
        if not shown:
            try:
                await event.answer(ban_text, show_alert=True)
            except TelegramAPIError as exc:
                logger.debug("Could not show ban message in callback answer: %s", exc)

    async def _throttle(self, lang_code, event, user_id):
        """Return True if allowed; on throttle, notify + sleep and return False."""
        key = (user_id, self.kind)
        now = time.monotonic()
        last, exceeded = self._buckets.get(key, (0.0, 0))
        delta = now - last
        if delta >= self.rate_limit:
            self._buckets[key] = (now, 0)
            return True
        exceeded += 1
        self._buckets[key] = (last, exceeded)
        if exceeded <= 5:
            try:
                await self._notify(event, self._text(lang_code, "time_take_user"))
            except TelegramAPIError as exc:
                logger.debug("Could not show throttle notice: %s", exc)
        await asyncio.sleep(max(self.rate_limit - delta, 0))
        return False

    # -- entry point -----------------------------------------------------

    async def __call__(self, handler, event, data):
        user_id = event.from_user.id
        lang = await self._resolve_lang(
            user_id, getattr(event.from_user, "language_code", None)
        )

        ban_text = await self._active_ban_text(user_id, lang)
        if ban_text is not None:
            await self._notify_ban(event, ban_text)
            return None

        if not await self._throttle(lang, event, user_id):
            return None
        return await handler(event, data)
