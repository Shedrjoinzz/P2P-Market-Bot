"""P2P Market -> My profile.

Profile screen modeled on the reference bots: display name, trading
statistics for the last 30 days or all time (completed deals,
completion percent, fiat volume, average coin-transfer time),
My ads, set username, blacklist and My reviews. Statistics are
computed from the user's orders at render time; the username and
blacklist are persisted per user (see UsersRepo) and blacklisted
pairs cannot create orders.
"""

import html
import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.database.dbase import DExecute
from src.database.model import normalize_lang_code
from src.handlers.keyboards import inline_keyboards as ikb
from src.handlers.keyboards.p2p_profile_keyboards import PERIOD_30, PERIOD_ALL
from src.states.state import P2PProfile
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


def _text(key, lang_code, **fmt) -> str:
    return _messages["message"][lang_code][key].format(**fmt)


def _display_name(user) -> str:
    p2p_username = getattr(user, "p2p_username", None)
    if p2p_username:
        return f"@{p2p_username}"
    full_name = " ".join(
        part
        for part in (getattr(user, "name", None), getattr(user, "lastname", None))
        if part
    ).strip()
    if full_name:
        return full_name
    if getattr(user, "username", None):
        return user.username
    return str(user.id_user)


def _reviews(user):
    positive = int(getattr(user, "positive_reviews", None) or 0)
    negative = int(getattr(user, "negative_reviews", None) or 0)
    total = positive + negative
    percent = (200 * positive + total) // (2 * total) if total else 0
    return positive, negative, percent


def _aware(value):
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def _fmt_amount(value) -> str:
    dec = value if isinstance(value, Decimal) else Decimal(str(value))
    return format(dec.normalize(), "f")


def _speed_label(lang_code, avg_seconds) -> str:
    if avg_seconds is None:
        return _text("profile_speed_no_data", lang_code)
    if avg_seconds < 60:
        return _text("profile_speed_lt_minute", lang_code)
    if avg_seconds < 3600:
        return _text(
            "profile_speed_minutes",
            lang_code,
            value=max(1, round(avg_seconds / 60)),
        )
    return _text(
        "profile_speed_hours", lang_code, value=max(1, round(avg_seconds / 3600))
    )


async def _profile_text(user, lang_code, period):
    orders = await DExecute.select_user_orders(user.id_user)
    if period == PERIOD_30:
        cutoff = datetime.now(timezone.utc) - timedelta(days=30)
        orders = [
            order
            for order in orders
            if order.created_at is None or _aware(order.created_at) >= cutoff
        ]
    completed = [order for order in orders if order.status == "completed"]
    finished = len(completed) + sum(
        1 for order in orders if order.status in ("cancelled", "expired")
    )
    percent = (200 * len(completed) + finished) // (2 * finished) if finished else 0

    volumes = {}
    for order in completed:
        currency = str(order.currency or "").upper()
        if currency:
            volumes[currency] = volumes.get(currency, Decimal("0")) + Decimal(
                str(order.amount_fiat or 0)
            )
    user_currency = str(getattr(user, "currency", None) or "").upper()
    if user_currency in volumes:
        volume_currency = user_currency
    elif volumes:
        volume_currency = sorted(volumes)[0]
    else:
        volume_currency = user_currency or "USD"
    volume = (
        f"{_fmt_amount(volumes.get(volume_currency, Decimal('0')))} {volume_currency}"
    )

    durations = []
    for order in completed:
        created_at = _aware(order.created_at)
        updated_at = _aware(order.updated_at)
        if created_at is not None and updated_at is not None:
            seconds = (updated_at - created_at).total_seconds()
            if seconds >= 0:
                durations.append(seconds)
    avg_seconds = sum(durations) / len(durations) if durations else None

    period_key = (
        "profile_period_30_label" if period == PERIOD_30 else "profile_period_all_label"
    )
    lines = [
        _text("profile_title", lang_code, name=html.escape(_display_name(user))),
        _text("profile_stats_title", lang_code, period=_text(period_key, lang_code)),
        _text(
            "profile_stats_line",
            lang_code,
            completed=len(completed),
            percent=percent,
            volume=volume,
        ),
        _text(
            "profile_transfer_time",
            lang_code,
            speed=_speed_label(lang_code, avg_seconds),
        ),
    ]
    return "\n\n".join(lines)


async def _user_lang(user_id, fallback=None):
    user = await DExecute.select_user_all_info(user_id)
    if user is None:
        return None, normalize_lang_code(fallback)
    lang_code = user.lang_code if user.lang_code in _messages["message"] else "en"
    return user, lang_code


async def _render_profile(call, user, lang_code, period=PERIOD_30):
    positive, _negative, percent = _reviews(user)
    await call.message.edit_text(
        await _profile_text(user, lang_code, period),
        reply_markup=ikb.p2p_profile_keyboard(lang_code, period, positive, percent),
    )


async def _blacklist_entries(blocked_ids):
    entries = []
    for blocked_id in blocked_ids:
        blocked_user = await DExecute.select_user_all_info(blocked_id)
        label = (
            _display_name(blocked_user) if blocked_user is not None else str(blocked_id)
        )
        entries.append((blocked_id, label))
    return entries


async def _render_blacklist(call, lang_code):
    blocked_ids = await DExecute.select_user_blacklist(call.from_user.id)
    text = _text("profile_blacklist_title", lang_code)
    if not blocked_ids:
        text += f"\n\n{_text('profile_blacklist_empty', lang_code)}"
    await call.message.edit_text(
        text,
        reply_markup=ikb.p2p_blacklist_keyboard(
            lang_code, await _blacklist_entries(blocked_ids)
        ),
    )


@router.callback_query(F.data == "p2p_profile")
async def p2p_profile(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    user, lang_code = await _user_lang(call.from_user.id, call.from_user.language_code)
    if user is None:
        await call.answer()
        return
    await _render_profile(call, user, lang_code, PERIOD_30)
    await call.answer()


@router.callback_query(F.data == "profile_period_30")
async def profile_period_30(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    user, lang_code = await _user_lang(call.from_user.id, call.from_user.language_code)
    if user is not None:
        await _render_profile(call, user, lang_code, PERIOD_30)
    await call.answer()


@router.callback_query(F.data == "profile_period_all")
async def profile_period_all(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    user, lang_code = await _user_lang(call.from_user.id, call.from_user.language_code)
    if user is not None:
        await _render_profile(call, user, lang_code, PERIOD_ALL)
    await call.answer()


@router.callback_query(F.data == "profile_reviews")
async def profile_reviews(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    user, lang_code = await _user_lang(call.from_user.id, call.from_user.language_code)
    if user is None:
        await call.answer()
        return
    positive, negative, percent = _reviews(user)
    await call.message.edit_text(
        _text(
            "profile_reviews_text",
            lang_code,
            positive=positive,
            negative=negative,
            percent=percent,
        ),
        reply_markup=ikb.p2p_profile_back_keyboard(lang_code),
    )
    await call.answer()


@router.callback_query(F.data == "profile_set_username")
async def profile_set_username(call: types.CallbackQuery, state: FSMContext):
    user, lang_code = await _user_lang(call.from_user.id, call.from_user.language_code)
    if user is None:
        await call.answer()
        return
    await state.set_state(P2PProfile.username.state)
    await call.message.edit_text(
        _text("profile_set_username_prompt", lang_code),
        reply_markup=ikb.p2p_profile_back_keyboard(lang_code),
    )
    await call.answer()


@router.message(StateFilter(P2PProfile.username.state))
async def profile_username_input(message: types.Message, state: FSMContext):
    user, lang_code = await _user_lang(
        message.from_user.id, message.from_user.language_code
    )
    if user is None:
        await state.clear()
        return
    result = await DExecute.set_p2p_username(user.id_user, message.text or "")
    if result == "invalid":
        await message.answer(_text("profile_username_invalid", lang_code))
        return
    if result == "taken":
        await message.answer(_text("profile_username_taken", lang_code))
        return
    await state.clear()
    fresh_user, lang_code = await _user_lang(user.id_user, lang_code)
    positive, _negative, percent = _reviews(fresh_user)
    await message.answer(
        await _profile_text(fresh_user, lang_code, PERIOD_30),
        reply_markup=ikb.p2p_profile_keyboard(lang_code, PERIOD_30, positive, percent),
    )


@router.callback_query(F.data == "profile_blacklist")
async def profile_blacklist(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    user, lang_code = await _user_lang(call.from_user.id, call.from_user.language_code)
    if user is None:
        await call.answer()
        return
    await _render_blacklist(call, lang_code)
    await call.answer()


@router.callback_query(F.data == "profile_blacklist_add")
async def profile_blacklist_add(call: types.CallbackQuery, state: FSMContext):
    user, lang_code = await _user_lang(call.from_user.id, call.from_user.language_code)
    if user is None:
        await call.answer()
        return
    await state.set_state(P2PProfile.blacklist_add.state)
    await call.message.edit_text(
        _text("profile_blacklist_add_prompt", lang_code),
        reply_markup=ikb.p2p_profile_back_keyboard(lang_code, "profile_blacklist"),
    )
    await call.answer()


@router.message(StateFilter(P2PProfile.blacklist_add.state))
async def profile_blacklist_add_input(message: types.Message, state: FSMContext):
    user, lang_code = await _user_lang(
        message.from_user.id, message.from_user.language_code
    )
    if user is None:
        await state.clear()
        return
    raw = (message.text or "").strip().lstrip("@")
    try:
        blocked_id = int(raw)
    except ValueError:
        await message.answer(_text("profile_blacklist_not_found", lang_code))
        return
    result = await DExecute.add_user_to_blacklist(user.id_user, blocked_id)
    if result != "ok":
        key = {
            "self": "profile_blacklist_self",
            "already": "profile_blacklist_already",
        }.get(result, "profile_blacklist_not_found")
        await message.answer(_text(key, lang_code))
        return
    await state.clear()
    blocked_ids = await DExecute.select_user_blacklist(user.id_user)
    text = _text("profile_blacklist_title", lang_code)
    await message.answer(
        text,
        reply_markup=ikb.p2p_blacklist_keyboard(
            lang_code, await _blacklist_entries(blocked_ids)
        ),
    )


@router.callback_query(F.data.startswith("profile_unblock_"))
async def profile_unblock(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    user, lang_code = await _user_lang(call.from_user.id, call.from_user.language_code)
    if user is None:
        await call.answer()
        return
    try:
        blocked_id = int(call.data[len("profile_unblock_") :])
    except ValueError:
        await call.answer()
        return
    await DExecute.remove_user_from_blacklist(user.id_user, blocked_id)
    await _render_blacklist(call, lang_code)
    await call.answer(_text("profile_blacklist_removed", lang_code))
