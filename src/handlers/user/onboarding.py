"""New-user onboarding: language -> captcha (optional) -> terms -> welcome.

Runs only for unregistered users on /start. Nothing is written to the
database until the terms are accepted: choosing a language and
solving the captcha only fill FSM pending data, and declining the
terms leaves no account behind. The original /start payload
(referrer, ``-market``, ``check_<code>``) survives the whole flow.
"""

import logging
from datetime import datetime, timezone

from aiogram import F, types
from aiogram.fsm.context import FSMContext

from loader import router
from src.database.model import SUPPORTED_LANG_CODES, normalize_lang_code
from src.handlers.keyboards import inline_keyboards as ikb
from src.states.state import Onboarding
from src.system.message_system import _messages
from src.system.timezones import default_timezone_for_lang

logger = logging.getLogger(__name__)


def default_currency_for_lang(lang_code: str) -> str:
    """Existing convention: RU-region languages default to RUB."""
    return "rub" if lang_code in ("ru", "uk", "kk", "uz", "az") else "usd"


async def begin_onboarding(
    message, state: FSMContext, payload: str, detected_lang: str, currency: str
):
    """Step 1-2: /start received, ask for the bot language."""
    await state.set_state(Onboarding.language)
    await state.update_data(
        pending_payload=payload,
        pending_lang=detected_lang,
        pending_currency=currency,
    )
    return await message.answer(
        _messages["message"][detected_lang]["onboarding_language_title"],
        reply_markup=ikb.onboarding_language_keyboard(detected_lang),
    )


async def show_terms(message, state: FSMContext, lang_code: str):
    """Step 4: terms of use + personal-data notice with accept/decline."""
    await state.set_state(Onboarding.terms)
    return await message.answer(
        _messages["message"][lang_code]["onboarding_terms"],
        reply_markup=ikb.onboarding_terms_keyboard(lang_code),
    )


async def _pending(state: FSMContext) -> dict:
    return await state.get_data()


@router.callback_query(F.data.startswith("onb_lang_"))
async def onboarding_language(call: types.CallbackQuery, state: FSMContext):
    """Step 2 done: fix the language (and its default currency), then
    captcha if the admin enabled it, otherwise straight to terms."""
    chosen = call.data[len("onb_lang_") :]
    data = await _pending(state)
    detected = normalize_lang_code(
        data.get("pending_lang") or call.from_user.language_code
    )
    lang_code = chosen if chosen in SUPPORTED_LANG_CODES else detected
    payload = data.get("pending_payload") or ""
    currency = default_currency_for_lang(lang_code)
    await state.update_data(pending_lang=lang_code, pending_currency=currency)

    from src.handlers.user.captcha import captcha_enabled, send_captcha_challenge

    if await captcha_enabled():
        await send_captcha_challenge(
            call.message,
            state,
            payload=payload,
            lang_code=lang_code,
            currency=currency,
        )
    else:
        await show_terms(call.message, state, lang_code)
    await call.answer()


@router.callback_query(F.data == "onb_terms_accept")
async def onboarding_terms_accept(call: types.CallbackQuery, state: FSMContext):
    """Step 4 accepted: create the account and deliver the welcome
    (or the market/check screen the deep link pointed at)."""
    data = await _pending(state)
    lang_code = normalize_lang_code(
        data.get("pending_lang") or call.from_user.language_code
    )
    if not data.get("pending_payload") and "pending_lang" not in data:
        await call.answer(
            _messages["message"][lang_code]["onboarding_expired"],
            show_alert=True,
        )
        return
    payload = data.get("pending_payload") or ""
    currency = data.get("pending_currency") or default_currency_for_lang(lang_code)
    await state.clear()

    from src.handlers.user.start_handler import (
        _deliver_new_user_start,
        _register_new_user,
    )

    telegram_user = call.from_user
    await _register_new_user(
        telegram_user.id,
        telegram_user.first_name,
        telegram_user.last_name,
        telegram_user.username,
        call.message.chat.id,
        lang_code,
        currency,
        payload,
        terms_accepted_at=datetime.now(timezone.utc),
        timezone_name=default_timezone_for_lang(lang_code),
    )
    await _deliver_new_user_start(
        call.message,
        telegram_user.id,
        call.message.chat.id,
        lang_code,
        payload,
        state=state,
    )
    await call.answer()


@router.callback_query(F.data == "onb_terms_decline")
async def onboarding_terms_decline(call: types.CallbackQuery, state: FSMContext):
    data = await _pending(state)
    lang_code = normalize_lang_code(
        data.get("pending_lang") or call.from_user.language_code
    )
    await state.clear()
    await call.message.edit_text(
        _messages["message"][lang_code]["onboarding_terms_declined"]
    )
    await call.answer()
