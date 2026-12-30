"""Anti-flood + ban middleware for both callback queries and text messages.

Registered separately on the message and callback_query observers
(see main.py). Returning without calling the next handler swallows
the update (the aiogram 3 way; v2 raised CancelHandler).

Updates that pass both checks also refresh the user's ``last_seen``
timestamp (throttled in the repository layer), which backs the
"last active ... ago" line on public P2P profiles.

Previously only ``on_process_callback_query`` was implemented, so every
text/FSM message handler bypassed both throttling and ban checks, and a
ban was only lifted when checked on its exact expiry day.
"""

import logging
import time

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramAPIError

from src.database.dbase import DExecute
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

    def __init__(self, kind="message", limit=1, key_prefix="antiflood"):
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

    async def _touch_last_seen(self, user_id):
        """Best-effort activity stamp; never blocks the handler."""
        try:
            await DExecute.touch_user_last_seen(user_id)
        except Exception:
            logger.debug(
                "Could not record last_seen for user %s", user_id, exc_info=True
            )

    async def _resolve_lang(self, user_id, fallback=None):
        user = await DExecute.select_user_all_info(user_id)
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
        info_ban = await DExecute.is_user_ban(user_id)
        text = self._text(lang_code, "ban")
        if info_ban and len(info_ban) >= 2 and info_ban.description:
            text += f"\n\n<b>Description ban:</b>\n<i>-{info_ban.description}</i>"
        return text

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
        """Return True if allowed; silently drop repeats inside the window.

        Callbacks are bucketed by their data: pressing different buttons
        (normal fast navigation) never blocks — only hammering the same
        button does. Messages keep one bucket per user. A dropped
        callback is acked empty so the client spinner stops; no alert
        text and no sleep, so a drop feels instant rather than punitive.
        """
        if self.kind == "callback":
            key = (user_id, self.kind, getattr(event, "data", "") or "")
        else:
            key = (user_id, self.kind, "")
        now = time.monotonic()
        last = self._buckets.get(key, 0.0)
        if now - last >= self.rate_limit:
            self._buckets[key] = now
            return True
        if self.kind == "callback":
            try:
                await event.answer()
            except TelegramAPIError as exc:
                logger.debug("Could not ack throttled callback: %s", exc)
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
        await self._touch_last_seen(user_id)
        return await handler(event, data)
