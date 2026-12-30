"""Settings -> Security: optional withdrawal password + balance hiding.

The owner may set a password (salted PBKDF2 hash on the user row,
the same scheme payment checks use). When set and armed, crypto
withdrawals ask for it once before the confirmation screen; a
successful entry opens a short grace window (``PIN_GRACE_SECONDS``)
so back-to-back withdrawals do not re-prompt. Wrong entries share
one counter across the withdraw gate and the settings change/remove
flows: the 3rd consecutive failure locks password entry for
30 minutes (an admin can reset it early with ``/resetpin``).

The blur toggle hides amounts on the wallet screen (shoulder
surfing) without changing any balances.
"""

import logging
import time
from datetime import datetime, timezone

from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.database.checks_repo import hash_check_password, verify_check_password
from src.database.dbase import DExecute
from src.database.model import normalize_lang_code
from src.handlers.keyboards import inline_keyboards as ikb
from src.states.state import Security
from src.system.message_system import _messages

logger = logging.getLogger(__name__)

PASSWORD_MIN_LENGTH = 4
PASSWORD_MAX_LENGTH = 64
PIN_GRACE_SECONDS = 600

# user_id -> timestamp of the last correct password entry. In-memory
# on purpose: a restart simply re-asks (fail-safe direction).
_verified_at: dict[int, float] = {}


def password_lock_minutes_left(locked_until) -> int:
    """Whole minutes until password entry unlocks (0 = not locked)."""
    if locked_until is None:
        return 0
    if locked_until.tzinfo is None:
        locked_until = locked_until.replace(tzinfo=timezone.utc)
    remaining = (locked_until - datetime.now(timezone.utc)).total_seconds()
    if remaining <= 0:
        return 0
    return int(remaining // 60) + 1


def pin_gate_required(user) -> bool:
    """True when withdrawals must ask for the password."""
    return bool(getattr(user, "withdraw_password_hash", None)) and bool(
        getattr(user, "withdraw_password_required", True)
    )


def pin_verified_recently(user_id: int) -> bool:
    seen_at = _verified_at.get(user_id)
    return seen_at is not None and (time.time() - seen_at) < PIN_GRACE_SECONDS


def mark_pin_verified(user_id: int) -> None:
    _verified_at[user_id] = time.time()


def forget_pin_verified(user_id: int) -> None:
    _verified_at.pop(user_id, None)


def _has_password(user) -> bool:
    return bool(getattr(user, "withdraw_password_hash", None))


def _locked_minutes(user) -> int:
    return password_lock_minutes_left(
        getattr(user, "withdraw_password_locked_until", None)
    )


def _security_text(user) -> str:
    messages = _messages["message"][user.lang_code]
    has_password = _has_password(user)
    lines = [
        messages[
            (
                "security_status_password_set"
                if has_password
                else "security_status_password_unset"
            )
        ]
    ]
    if has_password:
        lines.append(
            messages[
                (
                    "security_status_required_on"
                    if getattr(user, "withdraw_password_required", True)
                    else "security_status_required_off"
                )
            ]
        )
    locked_minutes = _locked_minutes(user)
    if locked_minutes:
        lines.append(messages["security_status_locked"].format(minutes=locked_minutes))
    lines.append(
        messages[
            (
                "security_status_blur_on"
                if getattr(user, "wallet_hide_balances", False)
                else "security_status_blur_off"
            )
        ]
    )
    if not has_password:
        lines.append(messages["security_hint_unset"])
    return messages["security_title"] + "\n\n" + "\n".join(lines)


async def _security_markup(user):
    return await ikb.security_menu_keyboard(
        user.lang_code, has_password=_has_password(user)
    )


async def _user_messages(message):
    """(user row or None, localized message dict) for a sender."""
    user = await DExecute.select_user_all_info(message.from_user.id)
    lang = (
        user.lang_code
        if user is not None
        else normalize_lang_code(getattr(message.from_user, "language_code", None))
    )
    return user, _messages["message"][lang]


async def _delete_best_effort(message) -> None:
    try:
        await message.delete()
    except Exception:
        logger.debug("could not delete password message", exc_info=True)


async def _slash_escape(message, state, user) -> bool:
    """A "/" command abandons the flow and shows the security screen."""
    if not (message.text or "").startswith("/"):
        return False
    await state.clear()
    if user is not None:
        await message.answer(
            _security_text(user), reply_markup=await _security_markup(user)
        )
    return True


async def _record_wrong(message, state, messages) -> None:
    """Count a wrong password entry; on lockout, end the flow."""
    locked_until, attempts_left = await DExecute.record_withdraw_password_failure(
        message.from_user.id
    )
    if locked_until is not None:
        await state.clear()
        await message.answer(
            messages["withdraw_password_locked"].format(
                minutes=password_lock_minutes_left(locked_until)
            )
        )
        return
    await message.answer(messages["withdraw_password_wrong"].format(left=attempts_left))


async def _accept_new_password(
    candidate, message, state, messages, next_state, prompt_key
) -> None:
    """Validate a freshly typed password and move to confirmation."""
    if not (PASSWORD_MIN_LENGTH <= len(candidate) <= PASSWORD_MAX_LENGTH):
        await message.answer(messages["security_password_too_short"])
        return
    await state.update_data(password_hash=hash_check_password(candidate))
    await state.set_state(next_state)
    await message.answer(messages[prompt_key])


async def _finish_with_security(message, state, user_id, done_key) -> None:
    """Clear the flow and answer with confirmation + security screen."""
    await state.clear()
    user = await DExecute.select_user_all_info(user_id)
    if user is None:
        lang = normalize_lang_code(getattr(message.from_user, "language_code", None))
        await message.answer(_messages["message"][lang][done_key])
        return
    messages = _messages["message"][user.lang_code]
    await message.answer(
        messages[done_key] + "\n\n" + _security_text(user),
        reply_markup=await _security_markup(user),
    )


async def _confirm_new_password(message, state, messages, done_key) -> bool:
    """True when the repeated entry matches the pending password."""
    await _delete_best_effort(message)
    candidate = (message.text or "").strip()
    data = await state.get_data()
    if candidate and verify_check_password(candidate, data.get("password_hash")):
        await DExecute.set_withdraw_password_hash(
            message.from_user.id, data["password_hash"]
        )
        mark_pin_verified(message.from_user.id)
        await _finish_with_security(message, state, message.from_user.id, done_key)
        return True
    await message.answer(messages["security_password_mismatch"])
    return False


async def _verify_current(message, state, messages, user, candidate):
    """Gate for change/remove flows.

    Returns True when the current password matches (and the failure
    counter was reset). Wrong entries are counted/locked through
    ``_record_wrong``; an already-locked entry ends the flow.
    """
    if user is None or not _has_password(user):
        await state.clear()
        return False
    locked_minutes = _locked_minutes(user)
    if locked_minutes:
        await state.clear()
        await message.answer(
            messages["withdraw_password_locked"].format(minutes=locked_minutes)
        )
        return False
    if verify_check_password(candidate, user.withdraw_password_hash):
        await DExecute.record_withdraw_password_success(message.from_user.id)
        return True
    await _record_wrong(message, state, messages)
    return False


@router.callback_query(F.data == "security_menu")
async def security_menu(call: types.CallbackQuery, state: FSMContext):
    await call.answer()
    await state.clear()
    user = await DExecute.select_user_all_info(call.from_user.id)
    if user is None:
        return
    await call.message.edit_text(
        _security_text(user), reply_markup=await _security_markup(user)
    )


@router.callback_query(F.data == "security_set_password")
async def security_set_password(call: types.CallbackQuery, state: FSMContext):
    await call.answer()
    user = await DExecute.select_user_all_info(call.from_user.id)
    if user is None:
        return
    if _has_password(user):
        await call.message.edit_text(
            _security_text(user), reply_markup=await _security_markup(user)
        )
        return
    await state.set_state(Security.set_password)
    await call.message.answer(
        _messages["message"][user.lang_code]["security_enter_new"]
    )


async def _begin_current_password_flow(call, state, target_state) -> None:
    user = await DExecute.select_user_all_info(call.from_user.id)
    if user is None:
        await call.answer()
        return
    messages = _messages["message"][user.lang_code]
    if not _has_password(user):
        await call.message.edit_text(
            _security_text(user), reply_markup=await _security_markup(user)
        )
        await call.answer()
        return
    locked_minutes = _locked_minutes(user)
    if locked_minutes:
        await call.answer(
            messages["withdraw_password_locked"].format(minutes=locked_minutes),
            show_alert=True,
        )
        return
    await call.answer()
    await state.set_state(target_state)
    await call.message.answer(messages["security_enter_current"])


@router.callback_query(F.data == "security_change_password")
async def security_change_password(call: types.CallbackQuery, state: FSMContext):
    await _begin_current_password_flow(call, state, Security.change_current)


@router.callback_query(F.data == "security_remove_password")
async def security_remove_password(call: types.CallbackQuery, state: FSMContext):
    await _begin_current_password_flow(call, state, Security.remove_current)


@router.callback_query(F.data == "security_toggle_required")
async def security_toggle_required(call: types.CallbackQuery, state: FSMContext):
    user = await DExecute.select_user_all_info(call.from_user.id)
    if user is None:
        await call.answer()
        return
    messages = _messages["message"][user.lang_code]
    if not _has_password(user):
        await call.answer(messages["security_no_password_alert"], show_alert=True)
        return
    await state.clear()
    new_required = not bool(getattr(user, "withdraw_password_required", True))
    await DExecute.set_withdraw_password_required(call.from_user.id, new_required)
    if not new_required:
        forget_pin_verified(call.from_user.id)
    user = await DExecute.select_user_all_info(call.from_user.id)
    await call.message.edit_text(
        _security_text(user), reply_markup=await _security_markup(user)
    )
    await call.answer(
        messages["security_required_on" if new_required else "security_required_off"]
    )


@router.callback_query(F.data == "security_toggle_blur")
async def security_toggle_blur(call: types.CallbackQuery, state: FSMContext):
    user = await DExecute.select_user_all_info(call.from_user.id)
    if user is None:
        await call.answer()
        return
    await state.clear()
    new_hide = not bool(getattr(user, "wallet_hide_balances", False))
    await DExecute.update_wallet_hide_balances(call.from_user.id, new_hide)
    user = await DExecute.select_user_all_info(call.from_user.id)
    messages = _messages["message"][user.lang_code]
    await call.message.edit_text(
        _security_text(user), reply_markup=await _security_markup(user)
    )
    await call.answer(messages["security_blur_on" if new_hide else "security_blur_off"])


@router.message(StateFilter(Security.set_password))
async def security_set_password_input(message: types.Message, state: FSMContext):
    user, messages = await _user_messages(message)
    if await _slash_escape(message, state, user):
        return
    await _delete_best_effort(message)
    candidate = (message.text or "").strip()
    if not candidate:
        await message.answer(messages["security_enter_new"])
        return
    await _accept_new_password(
        candidate,
        message,
        state,
        messages,
        Security.set_password_confirm,
        "security_enter_new_confirm",
    )


@router.message(StateFilter(Security.set_password_confirm))
async def security_set_password_confirm_input(
    message: types.Message, state: FSMContext
):
    user, messages = await _user_messages(message)
    if await _slash_escape(message, state, user):
        return
    await _confirm_new_password(message, state, messages, "security_password_set")


@router.message(StateFilter(Security.change_current))
async def security_change_current_input(message: types.Message, state: FSMContext):
    user, messages = await _user_messages(message)
    if await _slash_escape(message, state, user):
        return
    await _delete_best_effort(message)
    candidate = (message.text or "").strip()
    if not candidate:
        await message.answer(messages["security_enter_current"])
        return
    if await _verify_current(message, state, messages, user, candidate):
        await state.set_state(Security.change_new)
        await message.answer(messages["security_enter_new"])


@router.message(StateFilter(Security.change_new))
async def security_change_new_input(message: types.Message, state: FSMContext):
    user, messages = await _user_messages(message)
    if await _slash_escape(message, state, user):
        return
    await _delete_best_effort(message)
    candidate = (message.text or "").strip()
    if not candidate:
        await message.answer(messages["security_enter_new"])
        return
    await _accept_new_password(
        candidate,
        message,
        state,
        messages,
        Security.change_confirm,
        "security_enter_new_confirm",
    )


@router.message(StateFilter(Security.change_confirm))
async def security_change_confirm_input(message: types.Message, state: FSMContext):
    user, messages = await _user_messages(message)
    if await _slash_escape(message, state, user):
        return
    await _confirm_new_password(message, state, messages, "security_password_changed")


@router.message(StateFilter(Security.remove_current))
async def security_remove_current_input(message: types.Message, state: FSMContext):
    user, messages = await _user_messages(message)
    if await _slash_escape(message, state, user):
        return
    await _delete_best_effort(message)
    candidate = (message.text or "").strip()
    if not candidate:
        await message.answer(messages["security_enter_current"])
        return
    if await _verify_current(message, state, messages, user, candidate):
        await DExecute.clear_withdraw_password(message.from_user.id)
        forget_pin_verified(message.from_user.id)
        await _finish_with_security(
            message, state, message.from_user.id, "security_password_removed"
        )
