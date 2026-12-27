"""Bot captcha for new users at /start (admin-panel toggle).

When the ``captcha_enabled`` bot setting is on, a first-time /start
does not register the user immediately: they must solve a small
arithmetic example sent as a message (answer typed back). The
pending registration (payload/referrer, language, currency) is kept
in FSM data and completed by the regular start-handler helpers once
the answer is right. Existing users are never challenged.
"""

import logging
import operator
import random
import time

from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder

from loader import router
from src.database.dbase import DExecute
from src.database.model import normalize_lang_code
from src.states.state import Captcha
from src.system.message_system import _messages

logger = logging.getLogger(__name__)

CAPTCHA_SETTING_KEY = "captcha_enabled"
CAPTCHA_TTL_SECONDS = 300
CAPTCHA_MAX_ATTEMPTS = 3

_OPERATIONS = [
    ("+", operator.add, (2, 50), (2, 50)),
    ("-", operator.sub, (10, 60), (2, 9)),
    ("*", operator.mul, (2, 12), (2, 12)),
]


async def captcha_enabled() -> bool:
    return (await DExecute.get_bot_setting(CAPTCHA_SETTING_KEY)) == "1"


def _new_challenge() -> tuple[str, int]:
    symbol, func, a_range, b_range = random.choice(_OPERATIONS)
    a = random.randint(*a_range)
    b = random.randint(*b_range)
    if symbol == "-" and b > a:
        a, b = b, a
    return f"{a} {symbol} {b}", func(a, b)


def _challenge_text(lang_code, question) -> str:
    return _messages["message"][lang_code]["captcha_title"].format(question=question)


def _refresh_markup(lang_code):
    builder = InlineKeyboardBuilder()
    builder.button(
        text=_messages["button"][lang_code]["captcha_refresh_btn"],
        callback_data="captcha_refresh",
    )
    return builder.as_markup()


async def _issue_challenge(message, state, lang_code, notice_key=None):
    question, answer = _new_challenge()
    await state.set_state(Captcha.answer)
    await state.update_data(
        captcha_answer=str(answer),
        captcha_attempts=0,
        captcha_created_at=time.time(),
    )
    notice = ""
    if notice_key:
        notice = _messages["message"][lang_code][notice_key] + "\n\n"
    return await message.answer(
        notice + _challenge_text(lang_code, question),
        reply_markup=_refresh_markup(lang_code),
    )


async def send_captcha_challenge(
    message, state: FSMContext, payload: str, lang_code: str, currency: str
):
    """Entry point from /start for unregistered users while enabled."""
    await state.update_data(
        pending_payload=payload,
        pending_lang=lang_code,
        pending_currency=currency,
    )
    return await _issue_challenge(message, state, lang_code)


@router.callback_query(F.data == "captcha_refresh")
async def captcha_refresh(call: types.CallbackQuery, state: FSMContext):
    data = await state.get_data()
    lang_code = normalize_lang_code(
        data.get("pending_lang") or call.from_user.language_code
    )
    await _issue_challenge(
        call.message, state, lang_code, notice_key="captcha_new_challenge"
    )
    await call.answer()


@router.message(StateFilter(Captcha.answer))
async def captcha_answer_input(message: types.Message, state: FSMContext):
    data = await state.get_data()
    lang_code = normalize_lang_code(
        data.get("pending_lang") or message.from_user.language_code
    )
    created_at = data.get("captcha_created_at") or 0
    if time.time() - float(created_at) > CAPTCHA_TTL_SECONDS:
        await _issue_challenge(message, state, lang_code, notice_key="captcha_expired")
        return

    try:
        given = int((message.text or "").strip())
    except ValueError:
        given = None
    if given is None or str(given) != (data.get("captcha_answer") or ""):
        attempts = int(data.get("captcha_attempts") or 0) + 1
        if attempts >= CAPTCHA_MAX_ATTEMPTS:
            await _issue_challenge(
                message, state, lang_code, notice_key="captcha_wrong"
            )
        else:
            await state.update_data(captcha_attempts=attempts)
            await message.answer(_messages["message"][lang_code]["captcha_wrong"])
        return

    # Correct: complete the pending registration exactly like /start does.
    telegram_user = message.from_user
    await state.clear()
    from src.handlers.user.start_handler import (
        _deliver_new_user_start,
        _register_new_user,
    )

    await _register_new_user(
        telegram_user.id,
        telegram_user.first_name,
        telegram_user.last_name,
        telegram_user.username,
        message.chat.id,
        lang_code,
        data.get("pending_currency") or "usd",
        data.get("pending_payload") or "",
    )
    await _deliver_new_user_start(
        message,
        telegram_user.id,
        message.chat.id,
        lang_code,
        data.get("pending_payload") or "",
    )
