"""User-initiated instant withdrawals from the balance to crypto.

Flow: 🪙 Wallet -> Withdraw (`withdraw_` callback) -> coin (+network
for multi-network coins) -> amount -> destination address ->
confirmation -> the worker broadcasts from the hot wallet.

Feature-gated by WITHDRAWALS_ENABLED. The balance is debited at
request creation (amount + flat fee) in one transaction; the worker
refunds exactly once if broadcasting fails.
"""

import logging
from decimal import Decimal, InvalidOperation

from aiogram import F, Router, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from src.handlers.keyboards.inline_keyboards import (
    withdraw_coins_keyboard,
    withdraw_networks_keyboard,
)
from src.processing import data_processing as datapro
from src.settings.config import WITHDRAW_FEES, WITHDRAW_MIN, WITHDRAWALS_ENABLED
from src.states.state import Withdraw
from src.system import chain_signing
from src.system.message_system import _messages

logger = logging.getLogger(__name__)

router = Router()

_ROUTES = {
    ("BTC", "BTC"),
    ("USDT", "TRON"),
    ("USDT", "ETH"),
    ("ETH", "ETH"),
}

_ASK_AMOUNT = "withdraw_ask_amount"
_ASK_ADDRESS = "withdraw_ask_address"
_CONFIRM = "withdraw_confirm"


def _text(key, lang_code, **fmt):
    return _messages["message"][lang_code][key].format(**fmt)


def _fmt(amount: Decimal) -> str:
    return format(amount.normalize(), "f")


@router.callback_query(F.data.startswith("withdraw_"))
async def withdraw_entry(callback: types.CallbackQuery, state: FSMContext):
    lang_code = callback.from_user.language_code
    if not WITHDRAWALS_ENABLED:
        await callback.answer(_text("withdraw_disabled", lang_code), show_alert=True)
        return
    if callback.data == "withdraw_":
        await state.update_data(amount=None, address=None, coin=None, network=None)
        text = _text("withdraw_select_coin", lang_code)
        await callback.message.edit_text(
            text, reply_markup=withdraw_coins_keyboard(lang_code)
        )
        await callback.answer()
        return
    if callback.data == _CONFIRM:
        data = await state.get_data()
        coin, network = data.get("coin"), data.get("network")
        amount = data.get("amount")
        address = data.get("address")
        fee = WITHDRAW_FEES.get((coin, network))
        if not fee or amount is None or not address:
            await callback.answer(_text("withdraw_expired", lang_code), show_alert=True)
            return
        wid = await datapro.processing_create_withdrawal(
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
                amount=_fmt(amount),
                coin=coin,
                total=_fmt(amount + fee),
            )
        )
        await callback.answer()
        return
    if callback.data.startswith("withdraw_coin_"):
        parts = callback.data.split("_")
        coin = parts[2] if len(parts) > 2 else ""
        networks = [n for (c, n) in _ROUTES if c == coin]
        if len(networks) == 1:
            await state.update_data(
                coin=coin, network=networks[0], amount=None, address=None
            )
            text = _text(
                "withdraw_enter_amount",
                lang_code,
                min=str(WITHDRAW_MIN.get(coin, "")),
                fee=_fmt(WITHDRAW_FEES[(coin, networks[0])]),
                coin=coin,
            )
            await callback.message.edit_text(text, reply_markup=_back_markup())
            await state.set_state(Withdraw.amount)
        elif networks:
            text = _text("withdraw_select_network", lang_code, coin=coin)
            await callback.message.edit_text(
                text,
                reply_markup=withdraw_networks_keyboard(coin, lang_code),
            )
            await state.update_data(coin=coin, network=None, amount=None, address=None)
        else:
            await callback.answer(_text("withdraw_expired", lang_code), show_alert=True)
            return
        await callback.answer()
        return
    if callback.data.startswith("withdraw_net_"):
        parts = callback.data.split("_")
        if len(parts) < 4:
            await callback.answer(_text("withdraw_expired", lang_code), show_alert=True)
            return
        coin, network = parts[2], parts[3]
        if (coin, network) not in _ROUTES:
            await callback.answer(_text("withdraw_expired", lang_code), show_alert=True)
            return
        await state.update_data(coin=coin, network=network, amount=None, address=None)
        text = _text(
            "withdraw_enter_amount",
            lang_code,
            min=str(WITHDRAW_MIN.get(coin, "")),
            fee=_fmt(WITHDRAW_FEES[(coin, network)]),
            coin=coin,
        )
        await callback.message.edit_text(text, reply_markup=_back_markup())
        await state.set_state(Withdraw.amount)
        await callback.answer()
        return
    await callback.answer()


def _back_markup():
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    builder = InlineKeyboardBuilder()
    builder.button(text="🔁", callback_data="withdraw_")
    return builder.as_markup()


@router.message(StateFilter(Withdraw.amount))
async def withdraw_amount(message: types.Message, state: FSMContext, lang_code: str):
    raw = (message.text or "").strip().replace(",", ".")
    data = await state.get_data()
    coin, network = data.get("coin"), data.get("network")
    fee = WITHDRAW_FEES.get((coin, network))
    try:
        amount = Decimal(raw)
    except InvalidOperation:
        amount = None
    minimum = WITHDRAW_MIN.get(coin)
    if (
        amount is None
        or not amount.is_finite()
        or amount <= 0
        or (minimum is not None and amount < minimum)
        or fee is None
    ):
        await message.answer(_text("withdraw_invalid_amount", lang_code))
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
async def withdraw_address(message: types.Message, state: FSMContext, lang_code: str):
    data = await state.get_data()
    coin, network = data.get("coin"), data.get("network")
    amount = data.get("amount")
    fee = WITHDRAW_FEES.get((coin, network))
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


def _confirm_markup(lang_code: str):
    from aiogram.utils.keyboard import InlineKeyboardBuilder

    builder = InlineKeyboardBuilder()
    builder.button(
        text=_text("withdraw_confirm_button", lang_code), callback_data=_CONFIRM
    )
    builder.button(text="🔁", callback_data="withdraw_")
    return builder.as_markup()


@router.message(StateFilter(Withdraw.address, Withdraw.amount))
async def withdraw_invalid_input(message: types.Message, lang_code: str):
    await message.answer(_text("withdraw_invalid_input", lang_code))
