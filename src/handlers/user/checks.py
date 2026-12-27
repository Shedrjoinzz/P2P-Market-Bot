"""Payment checks: instant bearer-link transfers between users.

Flow: Wallet -> Checks -> create (coin -> amount -> confirm) debits
the creator and posts a ``?start=check_<code>`` deep link. Anyone who
opens the link (or pastes the code via "Activate check") can claim it
after a preview tap — the credit is atomic and exactly-once. Active
checks can be listed, viewed and cancelled (refunded) from My checks.
"""

import logging
import re
import uuid
from decimal import Decimal, InvalidOperation

from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.utils.keyboard import InlineKeyboardBuilder

from loader import bot, router
from src.database._common import _to_decimal
from src.database.checks_repo import (
    CHECK_ACTIVE,
    CHECK_CANCELLED,
    CHECK_CLAIMED,
    hash_check_password,
)
from src.database.dbase import DExecute
from src.database.model import normalize_lang_code
from src.handlers.keyboards import inline_keyboards as ikb
from src.handlers.keyboards._markup import paginate
from src.states.state import CheckActivate, CheckCreate
from src.system.message_system import _messages
from src.system.timezones import format_user_datetime

logger = logging.getLogger(__name__)

_bot_username: str | None = None


async def _lang_code(user_id, fallback=None) -> str:
    user = await DExecute.select_user_all_info(user_id)
    if user is not None and user.lang_code in _messages["message"]:
        return user.lang_code
    return normalize_lang_code(fallback)


def _text(key, lang_code, **fmt) -> str:
    return _messages["message"][lang_code][key].format(**fmt)


def _fmt(amount) -> str:
    dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    return format(dec.normalize(), "f")


def _status_text(status, lang_code) -> str:
    return _messages["message"][lang_code][f"check_status_{status}"]


async def check_link(code: str) -> str:
    """Deep link for a check; falls back to the raw payload if the bot
    username cannot be resolved (activation by code still works)."""
    global _bot_username
    if _bot_username is None:
        try:
            _bot_username = (await bot.me()).username or ""
        except Exception:
            logger.debug("Could not resolve bot username for check link")
            _bot_username = ""
    if _bot_username:
        return f"https://t.me/{_bot_username}?start=check_{code}"
    return f"check_{code}"


def extract_check_code(text: str) -> str:
    """Pull a check code out of a pasted link or a bare code."""
    raw = (text or "").strip()
    match = re.search(r"check_([A-Za-z0-9_-]+)", raw)
    if match:
        return match.group(1).strip()
    return raw.split()[0] if raw.split() else ""


def _parse_amount(raw: str) -> Decimal | None:
    cleaned = (raw or "").strip().replace(",", ".").replace(" ", "").replace("\xa0", "")
    try:
        amount = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount <= 0:
        return None
    try:
        quantized = amount.quantize(Decimal("0.00000001"))
    except InvalidOperation:
        return None
    if amount != quantized:
        return None
    return amount


async def _positive_balances(user_id: int) -> list:
    rows = await DExecute.select_all_balances(user_id) or []
    balances = []
    for coin, balance in rows:
        amount = _to_decimal(balance)
        if amount is not None and amount > 0:
            balances.append((coin, amount))
    return balances


def _back_markup(lang_code, callback_data="checks_menu"):
    builder = InlineKeyboardBuilder()
    builder.button(
        text=_messages["button"][lang_code]["back"], callback_data=callback_data
    )
    return builder.as_markup()


def _wallet_markup(lang_code):
    builder = InlineKeyboardBuilder()
    builder.button(
        text=_messages["button"][lang_code]["wallet"], callback_data="wallet"
    )
    builder.button(
        text=_messages["button"][lang_code]["checks"], callback_data="checks_menu"
    )
    return builder.as_markup()


def _int_suffix(data: str, prefix: str) -> int | None:
    try:
        return int(data[len(prefix) :])
    except (TypeError, ValueError):
        return None


async def _notify_creator_claimed(info) -> None:
    creator_lang = await _lang_code(info.id_user)
    try:
        await bot.send_message(
            info.id_user,
            _text(
                "check_you_received",
                creator_lang,
                amount=_fmt(info.amount),
                coin=info.coin,
            ),
        )
    except Exception:
        logger.debug(
            "Creator notification for claimed check %s failed",
            info.id,
            exc_info=True,
        )


def _password_skip_markup(lang_code):
    builder = InlineKeyboardBuilder()
    builder.button(
        text=_messages["button"][lang_code]["check_password_skip_btn"],
        callback_data="check_password_skip",
    )
    builder.button(
        text=_messages["button"][lang_code]["back"], callback_data="checks_menu"
    )
    return builder.as_markup()


def _confirm_text(data, lang_code) -> str:
    amount = _to_decimal(data.get("amount")) or 0
    text = _text(
        "check_confirm_text",
        lang_code,
        amount=_fmt(amount),
        coin=data.get("coin"),
    )
    if data.get("password_hash"):
        text += f"\n\n{_text('check_password_set_note', lang_code)}"
    return text


async def show_check_preview(message, code, lang_code, user_id):
    """Answer a `/start check_<code>` deep-link hit with the claim screen."""
    check = await DExecute.select_check_by_code(code)
    if check is None:
        return await message.answer(_text("check_not_found", lang_code))
    if check.id_user == user_id:
        return await message.answer(_text("check_own", lang_code))
    if check.status == CHECK_CLAIMED:
        if check.claimed_by_id == user_id:
            return await message.answer(
                _text(
                    "check_already_claimed_you",
                    lang_code,
                    amount=_fmt(check.amount),
                    coin=check.coin,
                )
            )
        return await message.answer(_text("check_already_claimed", lang_code))
    if check.status == CHECK_CANCELLED:
        return await message.answer(_text("check_cancelled_gone", lang_code))
    if check.status != CHECK_ACTIVE:
        return await message.answer(_text("check_not_found", lang_code))
    return await message.answer(
        _text(
            "check_preview_text",
            lang_code,
            amount=_fmt(check.amount),
            coin=check.coin,
        ),
        reply_markup=(
            ikb.check_password_keyboard(lang_code, check.code)
            if check.password_hash
            else ikb.check_claim_keyboard(
                lang_code, check.code, check.amount, check.coin
            )
        ),
    )


@router.callback_query(F.data == "checks_menu")
async def checks_menu(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    await call.message.edit_text(
        _text("checks_menu_title", lang_code),
        reply_markup=ikb.checks_menu_keyboard(lang_code),
    )
    await call.answer()


@router.callback_query(F.data == "check_create")
async def check_create(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    balances = await _positive_balances(call.from_user.id)
    if not balances:
        await call.message.edit_text(
            _text("check_no_funds", lang_code),
            reply_markup=ikb.checks_menu_keyboard(lang_code),
        )
    else:
        await call.message.edit_text(
            _text("check_select_coin", lang_code),
            reply_markup=ikb.check_coins_keyboard(lang_code, balances),
        )
    await call.answer()


@router.callback_query(F.data.startswith("check_coin_"))
async def check_coin(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    coin = call.data[len("check_coin_") :]
    balances = dict(await _positive_balances(call.from_user.id))
    available = balances.get(coin)
    if available is None:
        await call.answer(_text("check_no_funds", lang_code), show_alert=True)
        return
    await state.update_data(
        coin=coin,
        amount=None,
        idempotency_key=uuid.uuid4().hex,
    )
    await state.set_state(CheckCreate.amount)
    await call.message.edit_text(
        _text(
            "check_enter_amount",
            lang_code,
            coin=coin,
            available=_fmt(available),
        ),
        reply_markup=_back_markup(lang_code),
    )
    await call.answer()


@router.message(StateFilter(CheckCreate.amount))
async def check_amount_input(message: types.Message, state: FSMContext):
    lang_code = await _lang_code(message.from_user.id, message.from_user.language_code)
    data = await state.get_data()
    coin = data.get("coin")
    amount = _parse_amount(message.text or "")
    available = None
    if coin:
        available = _to_decimal(
            await DExecute.select_one_balance_user(message.from_user.id, coin)
        )
    if amount is None or available is None or amount > available:
        await message.answer(_text("check_invalid_amount", lang_code))
        return
    await state.update_data(amount=str(amount))
    await state.set_state(CheckCreate.password)
    await message.answer(
        _text("check_password_prompt_create", lang_code),
        reply_markup=_password_skip_markup(lang_code),
    )


@router.message(StateFilter(CheckCreate.password))
async def check_password_create_input(message: types.Message, state: FSMContext):
    lang_code = await _lang_code(message.from_user.id, message.from_user.language_code)
    password = (message.text or "").strip()
    if not (4 <= len(password) <= 64):
        await message.answer(_text("check_password_invalid", lang_code))
        return
    await state.update_data(password_hash=hash_check_password(password))
    await state.set_state(CheckCreate.confirm)
    data = await state.get_data()
    await message.answer(
        _confirm_text(data, lang_code),
        reply_markup=ikb.check_confirm_keyboard(lang_code),
    )


@router.callback_query(F.data == "check_password_skip")
async def check_password_skip(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    data = await state.get_data()
    if not data.get("coin") or data.get("amount") is None:
        await call.answer(_text("check_expired_session", lang_code), show_alert=True)
        return
    await state.update_data(password_hash=None)
    await state.set_state(CheckCreate.confirm)
    data = await state.get_data()
    await call.message.edit_text(
        _confirm_text(data, lang_code),
        reply_markup=ikb.check_confirm_keyboard(lang_code),
    )
    await call.answer()


@router.message(StateFilter(CheckCreate.confirm))
async def check_confirm_input(message: types.Message):
    lang_code = await _lang_code(message.from_user.id, message.from_user.language_code)
    await message.answer(_text("check_expired_session", lang_code))


@router.callback_query(F.data == "check_confirm_create")
async def check_confirm_create(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    data = await state.get_data()
    coin = data.get("coin")
    amount = _to_decimal(data.get("amount"))
    if not coin or amount is None:
        await call.answer(_text("check_expired_session", lang_code), show_alert=True)
        return
    info = await DExecute.create_check(
        call.from_user.id,
        coin,
        amount,
        idempotency_key=data.get("idempotency_key"),
        password_hash=data.get("password_hash"),
    )
    await state.clear()
    if info is None:
        available = _to_decimal(
            await DExecute.select_one_balance_user(call.from_user.id, coin)
        )
        await call.answer(
            _text(
                "check_insufficient",
                lang_code,
                available=_fmt(available or 0),
                coin=coin,
            ),
            show_alert=True,
        )
        return
    await call.message.edit_text(
        _text(
            "check_created",
            lang_code,
            amount=_fmt(info.amount),
            coin=info.coin,
            link=await check_link(info.code),
            code=info.code,
        ),
        reply_markup=_wallet_markup(lang_code),
    )
    await call.answer()


async def _render_checks_list(call: types.CallbackQuery, page: int):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    checks = await DExecute.select_user_checks(call.from_user.id)
    if not checks:
        await call.message.edit_text(
            _text("check_list_empty", lang_code),
            reply_markup=ikb.checks_menu_keyboard(lang_code),
        )
        return
    page_items, page, total_pages = paginate(checks, page)
    await call.message.edit_text(
        _text("check_list_title", lang_code),
        reply_markup=ikb.checks_list_keyboard(lang_code, page_items, page, total_pages),
    )


@router.callback_query(F.data.startswith("checks_list_"))
async def checks_list(call: types.CallbackQuery):
    page = _int_suffix(call.data, "checks_list_") or 1
    await _render_checks_list(call, page)
    await call.answer()


@router.callback_query(F.data.startswith("checksPage_"))
async def checks_page(call: types.CallbackQuery):
    page = _int_suffix(call.data, "checksPage_") or 1
    await _render_checks_list(call, page)
    await call.answer()


async def _render_check_view(call: types.CallbackQuery, check_id: int | None):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    check = await DExecute.select_check(check_id) if check_id is not None else None
    if check is None or check.id_user != call.from_user.id:
        await call.answer(_text("check_not_found", lang_code), show_alert=True)
        return
    viewer_timezone = await DExecute.get_user_timezone(call.from_user.id)
    created_at = format_user_datetime(check.created_at, viewer_timezone)
    link_url = None
    if check.status == CHECK_ACTIVE:
        candidate = await check_link(check.code)
        if candidate.startswith("http"):
            link_url = candidate
    text = _text(
        "check_view_text",
        lang_code,
        id=check.id,
        coin=check.coin,
        amount=_fmt(check.amount),
        status=_status_text(check.status, lang_code),
        created_at=created_at,
    )
    if check.password_hash:
        text += f"\n\n{_text('check_password_set_note', lang_code)}"
    await call.message.edit_text(
        text,
        reply_markup=ikb.check_view_keyboard(lang_code, check, link_url=link_url),
    )


@router.callback_query(F.data.startswith("check_view_"))
async def check_view(call: types.CallbackQuery):
    await _render_check_view(call, _int_suffix(call.data, "check_view_"))
    await call.answer()


@router.callback_query(F.data.startswith("check_cancelConfirm_"))
async def check_cancel_confirm_action(call: types.CallbackQuery):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    check_id = _int_suffix(call.data, "check_cancelConfirm_")
    result, info = await DExecute.cancel_check(check_id, call.from_user.id)
    if result == "ok" and info is not None:
        await call.message.edit_text(
            _text(
                "check_cancelled_done",
                lang_code,
                id=info.id,
                amount=_fmt(info.amount),
                coin=info.coin,
            ),
            reply_markup=_wallet_markup(lang_code),
        )
    elif info is not None and result in ("already_claimed", "already_cancelled"):
        await call.answer(
            _text(
                "check_cant_cancel",
                lang_code,
                status=_status_text(info.status, lang_code),
            ),
            show_alert=True,
        )
        return
    else:
        await call.answer(_text("check_not_found", lang_code), show_alert=True)
        return
    await call.answer()


@router.callback_query(F.data.startswith("check_cancel_"))
async def check_cancel(call: types.CallbackQuery):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    check_id = _int_suffix(call.data, "check_cancel_")
    check = await DExecute.select_check(check_id) if check_id else None
    if check is None or check.id_user != call.from_user.id:
        await call.answer(_text("check_not_found", lang_code), show_alert=True)
        return
    if check.status != CHECK_ACTIVE:
        await call.answer(
            _text(
                "check_cant_cancel",
                lang_code,
                status=_status_text(check.status, lang_code),
            ),
            show_alert=True,
        )
        return
    await call.message.edit_text(
        _text(
            "check_cancel_confirm",
            lang_code,
            id=check.id,
            amount=_fmt(check.amount),
            coin=check.coin,
        ),
        reply_markup=ikb.check_cancel_confirm_keyboard(lang_code, check.id),
    )
    await call.answer()


@router.callback_query(F.data == "check_activate")
async def check_activate(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    await state.set_state(CheckActivate.code)
    await call.message.edit_text(
        _text("check_enter_code", lang_code),
        reply_markup=_back_markup(lang_code),
    )
    await call.answer()


@router.message(StateFilter(CheckActivate.code))
async def check_code_input(message: types.Message, state: FSMContext):
    lang_code = await _lang_code(message.from_user.id, message.from_user.language_code)
    code = extract_check_code(message.text or "")
    check = await DExecute.select_check_by_code(code) if code else None
    if check is None:
        await message.answer(_text("check_invalid_code", lang_code))
        return
    await state.clear()
    await show_check_preview(message, code, lang_code, message.from_user.id)


@router.callback_query(F.data.startswith("check_password_"))
async def check_password_prompt(call: types.CallbackQuery, state: FSMContext):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    code = call.data[len("check_password_") :]
    await state.update_data(code=code)
    await state.set_state(CheckActivate.password)
    await call.message.edit_text(
        _text("check_password_enter_prompt", lang_code),
        reply_markup=_back_markup(lang_code),
    )
    await call.answer()


@router.message(StateFilter(CheckActivate.password))
async def check_password_claim_input(message: types.Message, state: FSMContext):
    lang_code = await _lang_code(message.from_user.id, message.from_user.language_code)
    data = await state.get_data()
    code = data.get("code") or ""
    password = (message.text or "").strip()
    if not code:
        await state.clear()
        await message.answer(_text("check_invalid_code", lang_code))
        return
    if not password:
        await message.answer(_text("check_password_enter_prompt", lang_code))
        return
    result, info = await DExecute.claim_check(
        code, message.from_user.id, password=password
    )
    if result == "ok" and info is not None:
        await state.clear()
        await message.answer(
            _text(
                "check_claimed_success",
                lang_code,
                amount=_fmt(info.amount),
                coin=info.coin,
            ),
            reply_markup=_wallet_markup(lang_code),
        )
        await _notify_creator_claimed(info)
        return
    if result == "wrong_password":
        await message.answer(_text("check_password_wrong", lang_code))
        return
    await state.clear()
    if result == "locked":
        await message.answer(_text("check_locked", lang_code))
    elif result == "own":
        await message.answer(_text("check_own", lang_code))
    elif result == "cancelled":
        await message.answer(_text("check_cancelled_gone", lang_code))
    elif result == "already_claimed" and info is not None:
        if info.claimed_by_id == message.from_user.id:
            await message.answer(
                _text(
                    "check_already_claimed_you",
                    lang_code,
                    amount=_fmt(info.amount),
                    coin=info.coin,
                )
            )
        else:
            await message.answer(_text("check_already_claimed", lang_code))
    else:
        await message.answer(_text("check_not_found", lang_code))


@router.callback_query(F.data.startswith("check_claim_"))
async def check_claim(call: types.CallbackQuery):
    lang_code = await _lang_code(call.from_user.id, call.from_user.language_code)
    code = call.data[len("check_claim_") :]
    result, info = await DExecute.claim_check(code, call.from_user.id)

    if result == "ok" and info is not None:
        await call.message.edit_text(
            _text(
                "check_claimed_success",
                lang_code,
                amount=_fmt(info.amount),
                coin=info.coin,
            ),
            reply_markup=_wallet_markup(lang_code),
        )
        await call.answer()
        await _notify_creator_claimed(info)
        return

    if result == "already_claimed" and info is not None:
        if info.claimed_by_id == call.from_user.id:
            await call.message.edit_text(
                _text(
                    "check_already_claimed_you",
                    lang_code,
                    amount=_fmt(info.amount),
                    coin=info.coin,
                ),
                reply_markup=_wallet_markup(lang_code),
            )
            await call.answer()
        else:
            await call.answer(
                _text("check_already_claimed", lang_code), show_alert=True
            )
        return

    alert_key = {
        "own": "check_own",
        "cancelled": "check_cancelled_gone",
        "password_required": "check_password_required",
        "wrong_password": "check_password_wrong",
        "locked": "check_locked",
    }.get(result, "check_not_found")
    await call.answer(_text(alert_key, lang_code), show_alert=True)
