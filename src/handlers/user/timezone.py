"""Settings -> Time zone module.

Shows the user's current zone with a live preview (\"now\" in that
zone) and a paginated picker. Selections persist on the user row;
stored datetimes stay in UTC and are converted only for display
(see ``src.system.timezones``).
"""

import logging

from aiogram import F, exceptions, types

from loader import router
from src.database.dbase import DExecute
from src.database.model import normalize_lang_code
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages
from src.system.timezones import (
    TIMEZONE_OPTIONS,
    default_timezone_for_lang,
    format_now,
    normalize_timezone,
    timezone_label,
    timezone_page_for,
)

logger = logging.getLogger(__name__)


async def _user_lang_timezone(user_id, fallback=None):
    user = await DExecute.select_user_all_info(user_id)
    if user is None:
        return normalize_lang_code(fallback), default_timezone_for_lang(fallback)
    lang_code = user.lang_code if user.lang_code in _messages["message"] else "en"
    stored = getattr(user, "timezone", None)
    timezone_name = normalize_timezone(
        stored, fallback=default_timezone_for_lang(lang_code)
    )
    return lang_code, timezone_name


async def _render(call, lang_code, timezone_name, page=None):
    if page is None:
        page = timezone_page_for(timezone_name)
    try:
        await call.message.edit_text(
            _messages["message"][lang_code]["timezone_title"].format(
                current=timezone_label(timezone_name),
                now=format_now(timezone_name),
            ),
            reply_markup=ikb.timezone_keyboard(lang_code, timezone_name, page=page),
        )
    except exceptions.TelegramBadRequest:
        # Re-selecting the already-current zone can render an
        # unchanged message (same minute, same page).
        logger.debug("Timezone screen not modified for user %s", call.from_user.id)


@router.callback_query(F.data == "bot_timezone")
async def timezone_menu(call: types.CallbackQuery):
    lang_code, timezone_name = await _user_lang_timezone(
        call.from_user.id, call.from_user.language_code
    )
    await _render(call, lang_code, timezone_name)
    await call.answer()


@router.callback_query(F.data.startswith("tzpage_"))
async def timezone_page(call: types.CallbackQuery):
    lang_code, timezone_name = await _user_lang_timezone(
        call.from_user.id, call.from_user.language_code
    )
    try:
        page = int(call.data[len("tzpage_") :])
    except ValueError:
        page = timezone_page_for(timezone_name)
    await _render(call, lang_code, timezone_name, page=page)
    await call.answer()


@router.callback_query(F.data.startswith("tzsel_"))
async def timezone_select(call: types.CallbackQuery):
    try:
        index = int(call.data[len("tzsel_") :])
    except ValueError:
        await call.answer()
        return
    if not 0 <= index < len(TIMEZONE_OPTIONS):
        await call.answer()
        return
    timezone_name = TIMEZONE_OPTIONS[index]
    await DExecute.update_timezone_user_bot(call.from_user.id, timezone_name)
    lang_code, current = await _user_lang_timezone(
        call.from_user.id, call.from_user.language_code
    )
    await _render(call, lang_code, current)
    await call.answer()
