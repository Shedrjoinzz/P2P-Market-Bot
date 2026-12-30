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
from datetime import date, datetime, timedelta, timezone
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
    # Shown without "@": a P2P name is not a Telegram handle, and the
    # Telegram-name fallbacks below must not resurrect the "@" either.
    p2p_username = getattr(user, "p2p_username", None)
    if p2p_username:
        return p2p_username
    full_name = " ".join(
        part
        for part in (getattr(user, "name", None), getattr(user, "lastname", None))
        if part
    ).strip()
    if full_name:
        return full_name
    if getattr(user, "username", None):
        return user.username.lstrip("@")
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


async def _trade_stats(user_id, user_currency, period):
    """Trading statistics for one user over a period.

    Returns a dict: completed/finished counts, completion percent
    (integer, profile-style), fiat volume + its currency (the user's
    own currency when they traded in it) and the average completed
    deal duration in seconds (None without data).
    """
    orders = await DExecute.select_user_orders(user_id)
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
    user_currency = str(user_currency or "").upper()
    if user_currency in volumes:
        volume_currency = user_currency
    elif volumes:
        volume_currency = sorted(volumes)[0]
    else:
        volume_currency = user_currency or "USD"
    volume = volumes.get(volume_currency, Decimal("0"))

    durations = []
    for order in completed:
        created_at = _aware(order.created_at)
        updated_at = _aware(order.updated_at)
        if created_at is not None and updated_at is not None:
            seconds = (updated_at - created_at).total_seconds()
            if seconds >= 0:
                durations.append(seconds)
    avg_seconds = sum(durations) / len(durations) if durations else None

    return {
        "completed": len(completed),
        "finished": finished,
        "percent": percent,
        "volume": volume,
        "volume_currency": volume_currency,
        "avg_seconds": avg_seconds,
    }


async def _profile_text(user, lang_code, period):
    stats = await _trade_stats(user.id_user, getattr(user, "currency", None), period)
    completed = stats["completed"]
    percent = stats["percent"]
    avg_seconds = stats["avg_seconds"]
    volume = f"{_fmt_amount(stats['volume'])} {stats['volume_currency']}"

    period_key = (
        "profile_period_30_label" if period == PERIOD_30 else "profile_period_all_label"
    )
    lines = [
        _text("profile_title", lang_code, name=html.escape(_display_name(user))),
        _text("profile_stats_title", lang_code, period=_text(period_key, lang_code)),
        _text(
            "profile_stats_line",
            lang_code,
            completed=completed,
            percent=percent,
            volume=volume,
        ),
        _text(
            "profile_transfer_time",
            lang_code,
            speed=_speed_label(lang_code, avg_seconds),
        ),
    ]
    registered = _registered_line(user, lang_code)
    if registered:
        lines.insert(2, registered)
    return "\n\n".join(lines)


async def _user_lang(user_id, fallback=None):
    user = await DExecute.select_user_all_info(user_id)
    if user is None:
        return None, normalize_lang_code(fallback)
    if not getattr(user, "p2p_username", None):
        # Legacy users predating random-name assignment: give them an
        # anonymous name now instead of showing their Telegram name.
        await DExecute.assign_random_p2p_username(user_id)
        refreshed = await DExecute.select_user_all_info(user_id)
        if refreshed is not None:
            user = refreshed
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
        reply_markup=ikb.p2p_username_prompt_keyboard(lang_code),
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


@router.callback_query(F.data == "profile_random_username")
async def profile_random_username(call: types.CallbackQuery, state: FSMContext):
    """Dice button on the set-username screen: fresh random anonymous name."""
    await state.clear()
    user, lang_code = await _user_lang(call.from_user.id, call.from_user.language_code)
    if user is None:
        await call.answer()
        return
    await DExecute.assign_random_p2p_username(user.id_user, force=True)
    fresh_user, lang_code = await _user_lang(user.id_user, lang_code)
    if fresh_user is not None:
        positive, _negative, percent = _reviews(fresh_user)
        await call.message.edit_text(
            await _profile_text(fresh_user, lang_code, PERIOD_30),
            reply_markup=ikb.p2p_profile_keyboard(
                lang_code, PERIOD_30, positive, percent
            ),
        )
    await call.answer()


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


_MONTHS = {
    "ru": [
        "января",
        "февраля",
        "марта",
        "апреля",
        "мая",
        "июня",
        "июля",
        "августа",
        "сентября",
        "октября",
        "ноября",
        "декабря",
    ],
    "en": [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ],
    "id": [
        "Januari",
        "Februari",
        "Maret",
        "April",
        "Mei",
        "Juni",
        "Juli",
        "Agustus",
        "September",
        "Oktober",
        "November",
        "Desember",
    ],
    "pt": [
        "janeiro",
        "fevereiro",
        "março",
        "abril",
        "maio",
        "junho",
        "julho",
        "agosto",
        "setembro",
        "outubro",
        "novembro",
        "dezembro",
    ],
    "tr": [
        "Ocak",
        "Şubat",
        "Mart",
        "Nisan",
        "Mayıs",
        "Haziran",
        "Temmuz",
        "Ağustos",
        "Eylül",
        "Ekim",
        "Kasım",
        "Aralık",
    ],
    "az": [
        "yanvar",
        "fevral",
        "mart",
        "aprel",
        "may",
        "iyun",
        "iyul",
        "avqust",
        "sentyabr",
        "oktyabr",
        "noyabr",
        "dekabr",
    ],
    "uz": [
        "yanvar",
        "fevral",
        "mart",
        "aprel",
        "may",
        "iyun",
        "iyul",
        "avgust",
        "sentabr",
        "oktabr",
        "noyabr",
        "dekabr",
    ],
    "es": [
        "enero",
        "febrero",
        "marzo",
        "abril",
        "mayo",
        "junio",
        "julio",
        "agosto",
        "septiembre",
        "octubre",
        "noviembre",
        "diciembre",
    ],
    "kk": [
        "қаңтар",
        "ақпан",
        "наурыз",
        "сәуір",
        "мамыр",
        "маусым",
        "шілде",
        "тамыз",
        "қыркүйек",
        "қазан",
        "қараша",
        "желтоқсан",
    ],
    "uk": [
        "січня",
        "лютого",
        "березня",
        "квітня",
        "травня",
        "червня",
        "липня",
        "серпня",
        "вересня",
        "жовтня",
        "листопада",
        "грудня",
    ],
}


def _registered_line(user, lang_code):
    reg_date = getattr(user, "date", None)
    if reg_date is None:
        return None
    months = _MONTHS.get(lang_code) or _MONTHS["en"]
    try:
        month_name = months[reg_date.month - 1]
        date_text = f"{reg_date.day} {month_name} {reg_date.year}"
    except Exception:
        return None
    return _text("public_profile_registered", lang_code, date=date_text)


def _activity_moment(value):
    """Normalise a stored last_seen value to an aware datetime."""
    if isinstance(value, datetime):
        return _aware(value)
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=timezone.utc)
    return None


def _last_seen_line(user, lang_code, now=None):
    """Relative "last active ... ago" line for the public profile.

    Returns None while ``last_seen`` is unknown (legacy accounts that
    have not interacted since migration 0018); the profile then simply
    omits the line instead of presenting the registration date as
    activity.
    """
    seen_at = _activity_moment(getattr(user, "last_seen", None))
    if seen_at is None:
        return None
    current = _aware(now) if isinstance(now, datetime) else datetime.now(timezone.utc)
    seconds = max(0.0, (current - seen_at).total_seconds())
    if seconds < 60:
        return _text("public_profile_last_seen_now", lang_code)
    minutes = int(seconds // 60)
    if minutes < 60:
        return _text("public_profile_last_seen_minutes", lang_code, value=minutes)
    hours = minutes // 60
    if hours < 24:
        return _text("public_profile_last_seen_hours", lang_code, value=hours)
    days = hours // 24
    if days < 30:
        return _text("public_profile_last_seen_days", lang_code, value=days)
    if days < 365:
        return _text(
            "public_profile_last_seen_months", lang_code, value=max(1, days // 30)
        )
    return _text("public_profile_last_seen_years", lang_code, value=max(1, days // 365))


async def _usd_volume_text(stats) -> str:
    """Trade volume converted to USD for the ad-card style stats line."""
    per_usd = None
    if stats["volume_currency"] == "USD":
        per_usd = Decimal("1")
    else:
        rates = {
            symbol: price
            for symbol, price in (await DExecute.select_all_crypto_rates() or [])
        }
        raw_rate = rates.get("USDT" + stats["volume_currency"])
        if raw_rate:
            try:
                per_usd = Decimal(str(raw_rate))
            except Exception:
                per_usd = None
    volume = stats["volume"] / per_usd if per_usd else stats["volume"]
    return _fmt_amount(volume.quantize(Decimal("0.01")))


async def _public_profile_text(user, lang_code, period) -> str:
    stats = await _trade_stats(user.id_user, getattr(user, "currency", None), period)
    finished = stats["finished"]
    pct_completed = (
        (Decimal(stats["completed"] * 100) / Decimal(finished)).quantize(
            Decimal("0.01")
        )
        if finished
        else Decimal("0")
    )
    period_key = (
        "profile_period_30_label" if period == PERIOD_30 else "profile_period_all_label"
    )
    lines = [
        _text(
            "profile_title",
            lang_code,
            name=html.escape(_display_name(user).lstrip("@")),
        )
    ]
    registered = _registered_line(user, lang_code)
    if registered:
        lines.append(registered)
    last_seen = _last_seen_line(user, lang_code)
    if last_seen:
        lines.append(last_seen)
    lines.append(
        _text("profile_stats_title", lang_code, period=_text(period_key, lang_code))
    )
    lines.append(
        "🏆 "
        + _text(
            "ad_card_stats",
            lang_code,
            deals=stats["completed"],
            percent=_fmt_amount(pct_completed),
            volume=await _usd_volume_text(stats),
        )
    )
    lines.append(
        _text(
            "profile_transfer_time",
            lang_code,
            speed=_speed_label(lang_code, stats["avg_seconds"]),
        )
    )
    return "\n\n".join(lines)


async def _viewer_lang(viewer_id, fallback=None):
    viewer = await DExecute.select_user_all_info(viewer_id)
    if viewer is not None and viewer.lang_code in _messages["message"]:
        return viewer.lang_code
    return normalize_lang_code(fallback)


async def _public_profile_markup(viewer_id, user, lang_code, period, offer_id):
    positive, _negative, percent = _reviews(user)
    ads = await DExecute.select_advertisement(user.id_user) or []
    active_ads = sum(1 for ad in ads if getattr(ad, "advertisement", False))
    blocked_ids = await DExecute.select_user_blacklist(viewer_id) or []
    return ikb.public_profile_keyboard(
        lang_code,
        user.id_user,
        period,
        offer_id,
        positive + _negative,
        percent,
        active_ads,
        user.id_user in blocked_ids,
        viewer_id == user.id_user,
    )


async def _render_public(call, viewer_id, user, lang_code, period, offer_id):
    await call.message.edit_text(
        await _public_profile_text(user, lang_code, period),
        reply_markup=await _public_profile_markup(
            viewer_id, user, lang_code, period, offer_id
        ),
    )


async def show_public_profile(message, viewer_id, profile_id, offer_id=None):
    """Answer a /start deep link with the public profile card."""
    user = await DExecute.select_user_all_info(profile_id)
    if user is None:
        return None
    lang_code = await _viewer_lang(
        viewer_id, getattr(message.from_user, "language_code", None)
    )
    return await message.answer(
        await _public_profile_text(user, lang_code, PERIOD_30),
        reply_markup=await _public_profile_markup(
            viewer_id, user, lang_code, PERIOD_30, offer_id
        ),
    )


def _parse_public_callback(data):
    """pubProfilePeriod_{period}_{id}_{offer} /
    pubProfileBlock_{id}_{offer}_{period} -> (period, id, offer|None)."""
    parts = data.split("_")
    try:
        if data.startswith("pubProfilePeriod_"):
            period = parts[1]
            profile_id = int(parts[2])
            offer_id = int(parts[3]) if len(parts) > 3 else 0
        else:
            profile_id = int(parts[1])
            offer_id = int(parts[2]) if len(parts) > 2 else 0
            period = parts[3] if len(parts) > 3 else PERIOD_30
    except (ValueError, IndexError):
        return PERIOD_30, None, None
    if period not in (PERIOD_30, PERIOD_ALL):
        period = PERIOD_30
    return period, profile_id, (offer_id or None)


@router.callback_query(F.data.startswith("pubProfilePeriod_"))
async def pub_profile_period(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    period, profile_id, offer_id = _parse_public_callback(call.data)
    if profile_id is None:
        return await call.answer()
    user = await DExecute.select_user_all_info(profile_id)
    if user is None:
        return await call.answer()
    lang_code = await _viewer_lang(call.from_user.id, call.from_user.language_code)
    await _render_public(call, call.from_user.id, user, lang_code, period, offer_id)
    await call.answer()


@router.callback_query(F.data.startswith("pubProfileReviews_"))
async def pub_profile_reviews(call: types.CallbackQuery):
    lang_code = await _viewer_lang(call.from_user.id, call.from_user.language_code)
    try:
        profile_id = int(call.data.rsplit("_", 1)[-1])
    except ValueError:
        return await call.answer()
    user = await DExecute.select_user_all_info(profile_id)
    if user is None:
        return await call.answer()
    positive, negative, percent = _reviews(user)
    await call.answer(
        _text(
            "p2p_offer_reviews",
            lang_code,
            seller=html.escape(_display_name(user).lstrip("@")),
            total=positive + negative,
            percent=percent,
            positive=positive,
            negative=negative,
        ),
        show_alert=True,
    )


@router.callback_query(F.data.startswith("pubProfileAds_"))
async def pub_profile_ads(call: types.CallbackQuery):
    lang_code = await _viewer_lang(call.from_user.id, call.from_user.language_code)
    try:
        profile_id = int(call.data.rsplit("_", 1)[-1])
    except ValueError:
        return await call.answer()
    ads = await DExecute.select_advertisement(profile_id) or []
    active_ads = sum(1 for ad in ads if getattr(ad, "advertisement", False))
    if active_ads:
        text = _text("public_profile_ads_alert_count", lang_code, count=active_ads)
    else:
        text = _text("public_profile_no_ads_alert", lang_code)
    await call.answer(text, show_alert=True)


@router.callback_query(F.data.startswith("pubProfileBlock_"))
async def pub_profile_block(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    period, profile_id, offer_id = _parse_public_callback(call.data)
    viewer_id = call.from_user.id
    lang_code = await _viewer_lang(viewer_id, call.from_user.language_code)
    if profile_id is None or profile_id == viewer_id:
        return await call.answer()
    blocked_ids = await DExecute.select_user_blacklist(viewer_id) or []
    if profile_id in blocked_ids:
        await DExecute.remove_user_from_blacklist(viewer_id, profile_id)
        alert_key = "pub_profile_unblocked_alert"
    else:
        result = await DExecute.add_user_to_blacklist(viewer_id, profile_id)
        if result != "ok":
            key = {
                "self": "profile_blacklist_self",
                "already": "profile_blacklist_already",
            }.get(result, "profile_blacklist_not_found")
            return await call.answer(_text(key, lang_code), show_alert=True)
        alert_key = "pub_profile_blocked_alert"
    user = await DExecute.select_user_all_info(profile_id)
    if user is not None:
        await _render_public(call, viewer_id, user, lang_code, period, offer_id)
    await call.answer(_text(alert_key, lang_code))
