"""User-initiated instant withdrawals from the balance to crypto.

Flow: 🪙 Wallet -> Withdraw (`withdraw_` callback) -> coin (+network
for multi-network coins) -> amount -> destination address ->
password (when armed in Settings -> Security) -> confirmation ->
the worker broadcasts from the hot wallet.

Feature-gated by WITHDRAWALS_ENABLED. The balance is debited at
request creation (amount + flat fee) in one transaction; the worker
refunds exactly once if broadcasting fails.
"""

import logging
from decimal import Decimal, InvalidOperation

from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.database.checks_repo import verify_check_password
from src.database.dbase import DExecute
from src.database.model import normalize_lang_code
from src.filters.filter import (
    _normalize_numeric_text,
    coin_price_in_fiat,
    fmt_money_2dp,
)
from src.handlers.keyboards.inline_keyboards import (
    withdraw_coins_keyboard,
    withdraw_networks_keyboard,
)
from src.handlers.user.security import (
    mark_pin_verified,
    password_lock_minutes_left,
    pin_gate_required,
    pin_verified_recently,
)
from src.settings.config import (
    WITHDRAW_DAILY_MAX,
    WITHDRAW_DECIMALS,
    WITHDRAW_MAX_PER_TX,
    WITHDRAW_MIN,
    WITHDRAWALS_ENABLED,
)
from src.states.state import Withdraw
from src.system import chain_signing, coin_registry
from src.system.explorer_links import address_link, address_url, network_name
from src.system.message_system import _messages

logger = logging.getLogger(__name__)

_ASK_AMOUNT = "withdraw_ask_amount"
_ASK_ADDRESS = "withdraw_ask_address"
_CONFIRM = "withdraw_confirm"


def _text(key, lang_code, **fmt):
    return _messages["message"][lang_code][key].format(**fmt)


async def _lang_code(user_id, fallback=None) -> str:
    """User's stored language, normalized; never the raw Telegram
    language_code (aiogram does not inject a ``lang_code`` handler
    argument, and unsupported locales would KeyError the catalogs).
    """
    user = await DExecute.select_user_all_info(user_id)
    if user is not None and user.lang_code in _messages["message"]:
        return user.lang_code
    return normalize_lang_code(fallback)


async def _balance_of(user_id, coin) -> Decimal | None:
    """Current balance of one coin; best-effort (None = unknown, the
    entry pre-check is then skipped rather than blocking the flow)."""
    try:
        balance = await DExecute.select_one_balance_user(user_id, coin)
    except Exception:
        logger.debug("balance lookup failed for %s/%s", user_id, coin, exc_info=True)
        return None
    return Decimal(str(balance or 0))


async def _min_total(coin, network):
    """Smallest debit (minimum + flat fee) a route can be attempted with."""
    minimum = WITHDRAW_MIN.get(coin)
    fee = await DExecute.get_withdraw_fee(coin, network)
    if minimum is None or fee is None:
        return None
    return minimum + fee


def _fmt(amount: Decimal) -> str:
    return format(amount.normalize(), "f")


def _parse_withdraw_amount(raw) -> Decimal | None:
    """Parse a user-typed amount the same forgiving way as ad rates
    (decimal commas, space grouping, copied formatting), but stay in
    Decimal -- money must not round-trip through float."""
    if raw is None:
        return None
    try:
        amount = Decimal(_normalize_numeric_text(str(raw)))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and amount > 0 else None


def _fits_decimals(amount: Decimal, decimals) -> bool:
    """True when the amount is exact at the route's smallest unit."""
    if decimals is None:
        return True
    scaled = amount.scaleb(decimals)
    return scaled == scaled.to_integral_value()


async def _amount_fiat_phrase(user_id, coin, amount) -> str:
    """'15.59 GRAM (1,306.32 RUB)' in the user's local currency."""
    amount = Decimal(str(amount))
    base = f"{_fmt(amount)} {coin}"
    user = await DExecute.select_user_all_info(user_id)
    if user is None:
        return base
    currency = str(getattr(user, "currency", None) or "USD").upper()
    rates = {
        symbol: price
        for symbol, price in (await DExecute.select_all_crypto_rates() or [])
    }
    price = coin_price_in_fiat(coin, currency, rates)
    if price is None:
        return base
    return f"{base} ({fmt_money_2dp(amount * price)} {currency})"


def _open_transaction_markup(lang_code, url):
    if not url:
        return None
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    builder = InlineKeyboardBuilder()
    builder.button(
        text=_messages["button"][lang_code]["open_transaction_button"], url=url
    )
    return builder.as_markup()


@router.callback_query(F.data.startswith("withdraw_"))
async def withdraw_entry(callback: types.CallbackQuery, state: FSMContext):
    logger.info(
        "withdraw callback %r from user %s", callback.data, callback.from_user.id
    )
    # Navigation presses are answered IMMEDIATELY: Telegram keeps the
    # button spinner alive until callback.answer(), so DB/FSM/edit
    # latency before it reads as a hung button. Alert-only outcomes
    # (disabled/expired/insufficient) still resolve the language and
    # answer with an alert below.
    data_value = callback.data or ""
    if WITHDRAWALS_ENABLED and data_value == "withdraw_":
        await callback.answer()
        lang_code = await _lang_code(
            callback.from_user.id, callback.from_user.language_code
        )
        await state.update_data(amount=None, address=None, coin=None, network=None)
        await callback.message.edit_text(
            _text("withdraw_select_coin", lang_code),
            reply_markup=await withdraw_coins_keyboard(
                lang_code, callback.from_user.id
            ),
        )
        return
    if WITHDRAWALS_ENABLED and data_value.startswith("withdraw_coin_"):
        parts = data_value.split("_")
        coin = parts[2] if len(parts) > 2 else ""
        networks = coin_registry.withdraw_networks(coin)
        lang_code = await _lang_code(
            callback.from_user.id, callback.from_user.language_code
        )
        if not networks:
            await callback.answer(
                _text("withdraw_coin_unavailable", lang_code, coin=coin),
                show_alert=True,
            )
            return
        # Balance pre-check at coin selection: if the balance cannot
        # cover even the minimum payout on the cheapest route, stop
        # here with an alert instead of walking the user through the
        # amount/address steps. (Per-route check happens again at
        # network selection for multi-network coins.)
        balance = await _balance_of(callback.from_user.id, coin)
        route_totals = [await _min_total(coin, n) for n in networks]
        cheapest_total = min(
            (t for t in route_totals if t is not None),
            default=None,
        )
        if (
            balance is not None
            and cheapest_total is not None
            and balance < cheapest_total
        ):
            await callback.answer(
                _text("withdraw_insufficient", lang_code, total=_fmt(cheapest_total)),
                show_alert=True,
            )
            return
        await callback.answer()
        if len(networks) == 1:
            await state.update_data(
                coin=coin, network=networks[0], amount=None, address=None
            )
            fee = await DExecute.get_withdraw_fee(coin, networks[0])
            text = _text(
                "withdraw_enter_amount",
                lang_code,
                min=str(WITHDRAW_MIN.get(coin, "")),
                fee=_fmt(fee if fee is not None else Decimal(0)),
                coin=coin,
            )
            await callback.message.edit_text(text, reply_markup=_back_markup())
            await state.set_state(Withdraw.amount)
        else:
            text = _text("withdraw_select_network", lang_code, coin=coin)
            await callback.message.edit_text(
                text,
                reply_markup=withdraw_networks_keyboard(coin, lang_code),
            )
            await state.update_data(coin=coin, network=None, amount=None, address=None)
        return
    if WITHDRAWALS_ENABLED and data_value.startswith("withdraw_net_"):
        parts = data_value.split("_")
        if len(parts) >= 4 and coin_registry.withdrawable(parts[2], parts[3]):
            coin, network = parts[2], parts[3]
            lang_code = await _lang_code(
                callback.from_user.id, callback.from_user.language_code
            )
            balance = await _balance_of(callback.from_user.id, coin)
            total = await _min_total(coin, network)
            if balance is not None and total is not None and balance < total:
                await callback.answer(
                    _text("withdraw_insufficient", lang_code, total=_fmt(total)),
                    show_alert=True,
                )
                return
            await callback.answer()
            await state.update_data(
                coin=coin, network=network, amount=None, address=None
            )
            fee = await DExecute.get_withdraw_fee(coin, network)
            text = _text(
                "withdraw_enter_amount",
                lang_code,
                min=str(WITHDRAW_MIN.get(coin, "")),
                fee=_fmt(fee if fee is not None else Decimal(0)),
                coin=coin,
            )
            await callback.message.edit_text(text, reply_markup=_back_markup())
            await state.set_state(Withdraw.amount)
            return
    lang_code = await _lang_code(
        callback.from_user.id, callback.from_user.language_code
    )
    if not WITHDRAWALS_ENABLED:
        await callback.answer(_text("withdraw_disabled", lang_code), show_alert=True)
        return
    if callback.data == _CONFIRM:
        data = await state.get_data()
        coin, network = data.get("coin"), data.get("network")
        amount = data.get("amount")
        address = data.get("address")
        fee = await DExecute.get_withdraw_fee(coin, network)
        if fee is None or amount is None or not address:
            await callback.answer(_text("withdraw_expired", lang_code), show_alert=True)
            return
        wid = await DExecute.create_withdrawal(
            callback.from_user.id, coin, network, address, amount, fee
        )
        await state.clear()
        if wid is None:
            await callback.answer(
                _text("withdraw_insufficient", lang_code, total=_fmt(amount + fee)),
                show_alert=True,
            )
            return
        await callback.message.edit_text(
            _text(
                "withdraw_created",
                lang_code,
                amount_fiat=await _amount_fiat_phrase(
                    callback.from_user.id, coin, amount
                ),
                address_link=address_link(network, address),
                network_name=network_name(network, lang_code),
            ),
            reply_markup=_open_transaction_markup(
                lang_code, address_url(network, address)
            ),
        )
        await callback.answer()
        return
    if callback.data.startswith(("withdraw_coin_", "withdraw_net_")):
        await callback.answer(_text("withdraw_expired", lang_code), show_alert=True)
        return
    await callback.answer()


def _back_markup():
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    builder = InlineKeyboardBuilder()
    builder.button(text="🔁", callback_data="withdraw_")
    return builder.as_markup()


@router.message(StateFilter(Withdraw.amount))
async def withdraw_amount(message: types.Message, state: FSMContext):
    lang_code = await _lang_code(
        message.from_user.id, getattr(message.from_user, "language_code", None)
    )
    if (message.text or "").startswith("/"):
        # Commands (e.g. /start) escape the flow instead of being
        # parsed as amounts ("invalid amount" on every /start).
        await state.clear()
        await message.answer(
            _text("withdraw_select_coin", lang_code),
            reply_markup=await withdraw_coins_keyboard(lang_code, message.from_user.id),
        )
        return
    data = await state.get_data()
    coin, network = data.get("coin"), data.get("network")
    fee = await DExecute.get_withdraw_fee(coin, network)
    amount = _parse_withdraw_amount(message.text)
    minimum = WITHDRAW_MIN.get(coin)
    if (
        amount is None
        or fee is None
        or (minimum is not None and amount < minimum)
        or not _fits_decimals(amount, WITHDRAW_DECIMALS.get((coin, network)))
    ):
        await message.answer(
            _text(
                "withdraw_invalid_amount",
                lang_code,
                min=_fmt(minimum) if minimum is not None else "?",
                coin=coin or "?",
            )
        )
        return
    max_per_tx = WITHDRAW_MAX_PER_TX.get(coin)
    if max_per_tx is not None and amount > max_per_tx:
        await message.answer(
            _text(
                "withdraw_limit_exceeded",
                lang_code,
                limit=_fmt(max_per_tx),
                coin=coin,
            )
        )
        return
    daily_max = WITHDRAW_DAILY_MAX.get(coin)
    if daily_max is not None:
        spent_today = await DExecute.sum_withdrawals_today(message.from_user.id, coin)
        if spent_today + amount > daily_max:
            await message.answer(
                _text(
                    "withdraw_limit_exceeded",
                    lang_code,
                    limit=_fmt(daily_max),
                    coin=coin,
                )
            )
            return
    balance = Decimal(
        str(await DExecute.select_one_balance_user(message.from_user.id, coin) or 0)
    )
    if amount + fee > balance:
        await message.answer(
            _text("withdraw_insufficient", lang_code, total=_fmt(amount + fee))
        )
        return
    await state.update_data(amount=amount)
    await state.set_state(Withdraw.address)
    await message.answer(
        _text(
            "withdraw_enter_address",
            lang_code,
            network=network,
            total=_fmt(amount + fee),
        )
    )


@router.message(StateFilter(Withdraw.address))
async def withdraw_address(message: types.Message, state: FSMContext):
    lang_code = await _lang_code(
        message.from_user.id, getattr(message.from_user, "language_code", None)
    )
    if (message.text or "").startswith("/"):
        await state.clear()
        await message.answer(
            _text("withdraw_select_coin", lang_code),
            reply_markup=await withdraw_coins_keyboard(lang_code, message.from_user.id),
        )
        return
    data = await state.get_data()
    coin, network = data.get("coin"), data.get("network")
    amount = data.get("amount")
    fee = await DExecute.get_withdraw_fee(coin, network)
    address = (message.text or "").strip()
    if (
        not network
        or amount is None
        or fee is None
        or not chain_signing.validate_address(network, address)
    ):
        await message.answer(
            _text("withdraw_invalid_address", lang_code, network=network or "?")
        )
        return
    await state.update_data(address=address)
    user = await DExecute.select_user_all_info(message.from_user.id)
    if (
        user is not None
        and pin_gate_required(user)
        and not pin_verified_recently(message.from_user.id)
    ):
        locked_minutes = password_lock_minutes_left(
            getattr(user, "withdraw_password_locked_until", None)
        )
        if locked_minutes:
            await state.clear()
            await message.answer(
                _text("withdraw_password_locked", lang_code, minutes=locked_minutes)
            )
            return
        await state.set_state(Withdraw.password)
        await message.answer(_text("withdraw_password_prompt", lang_code))
        return
    await _show_withdraw_confirm(
        message, lang_code, coin, network, amount, fee, address
    )


async def _show_withdraw_confirm(
    message, lang_code, coin, network, amount, fee, address
):
    await message.answer(
        _text(
            "withdraw_confirm_text",
            lang_code,
            amount=_fmt(amount),
            coin=coin,
            fee=_fmt(fee),
            total=_fmt(amount + fee),
            network=network,
            address=address,
        ),
        reply_markup=_confirm_markup(lang_code),
    )


@router.message(StateFilter(Withdraw.password))
async def withdraw_password(message: types.Message, state: FSMContext):
    """Password step of the withdraw flow (Settings -> Security).

    Reached only when the user armed the gate and the grace window
    expired. A correct entry records the success, opens the grace
    window and shows the confirmation screen; wrong entries are
    counted (3rd locks password entry for 30 minutes and abandons
    the withdrawal).
    """
    lang_code = await _lang_code(
        message.from_user.id, getattr(message.from_user, "language_code", None)
    )
    if (message.text or "").startswith("/"):
        await state.clear()
        await message.answer(
            _text("withdraw_select_coin", lang_code),
            reply_markup=await withdraw_coins_keyboard(lang_code, message.from_user.id),
        )
        return
    try:
        await message.delete()
    except Exception:
        logger.debug("could not delete withdraw password message", exc_info=True)
    candidate = (message.text or "").strip()
    if not candidate:
        await message.answer(_text("withdraw_password_prompt", lang_code))
        return
    user = await DExecute.select_user_all_info(message.from_user.id)
    data = await state.get_data()
    coin, network = data.get("coin"), data.get("network")
    amount = data.get("amount")
    address = data.get("address")
    fee = await DExecute.get_withdraw_fee(coin, network)
    if user is not None and pin_gate_required(user):
        locked_minutes = password_lock_minutes_left(
            getattr(user, "withdraw_password_locked_until", None)
        )
        if locked_minutes:
            await state.clear()
            await message.answer(
                _text("withdraw_password_locked", lang_code, minutes=locked_minutes)
            )
            return
        if verify_check_password(
            candidate, getattr(user, "withdraw_password_hash", None)
        ):
            await DExecute.record_withdraw_password_success(message.from_user.id)
            mark_pin_verified(message.from_user.id)
            await state.set_state(Withdraw.address)
            if fee is not None and amount is not None and address:
                await _show_withdraw_confirm(
                    message, lang_code, coin, network, amount, fee, address
                )
            return
        locked_until, attempts_left = await DExecute.record_withdraw_password_failure(
            message.from_user.id
        )
        if locked_until is not None:
            await state.clear()
            await message.answer(
                _text(
                    "withdraw_password_locked",
                    lang_code,
                    minutes=password_lock_minutes_left(locked_until),
                )
            )
            return
        await message.answer(
            _text("withdraw_password_wrong", lang_code, left=attempts_left)
        )
        return
    # Password removed/disabled mid-flow: continue to confirmation.
    await state.set_state(Withdraw.address)
    if fee is not None and amount is not None and address:
        await _show_withdraw_confirm(
            message, lang_code, coin, network, amount, fee, address
        )


def _confirm_markup(lang_code: str):
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    builder = InlineKeyboardBuilder()
    builder.button(
        text=_text("withdraw_confirm_button", lang_code), callback_data=_CONFIRM
    )
    builder.button(text="🔁", callback_data="withdraw_")
    return builder.as_markup()


@router.message(StateFilter(Withdraw.address, Withdraw.amount))
async def withdraw_invalid_input(message: types.Message):
    lang_code = await _lang_code(
        message.from_user.id, getattr(message.from_user, "language_code", None)
    )
    await message.answer(_text("withdraw_invalid_input", lang_code))
