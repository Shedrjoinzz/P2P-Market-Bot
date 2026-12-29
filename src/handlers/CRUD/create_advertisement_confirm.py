import html
import logging
import uuid
from datetime import datetime
from decimal import Decimal

from aiogram import F, exceptions, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.database._common import _normalize_rate_type
from src.database.dbase import DExecute
from src.filters.filter import fmt_fiat_rate
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages

logger = logging.getLogger(__name__)
from src.states.state import AdvertisementState, fsm_data


def _fmt_premium(premium) -> str:
    try:
        value = Decimal(str(premium or 0))
    except Exception:
        value = Decimal("0")
    sign = "+" if value > 0 else ""
    return f"{sign}{format(value.normalize(), 'f')}"


@router.callback_query(
    F.data == "continue_advertisement",
    StateFilter(AdvertisementState.payment_method.state),
)
async def call_continue_advertisement(call: types.CallbackQuery, state: FSMContext):
    async with fsm_data(state) as data:
        selected_payments = data.get("payment_method") or []
        ad_currency = data.get("currency", "")

    user = await DExecute.select_user_all_info(call.from_user.id)

    if not selected_payments:
        return await call.answer(
            _messages["message"][user.lang_code]["error_payment_ad"].format(
                str(ad_currency).upper()
            ),
            show_alert=True,
        )

    await state.set_state(AdvertisementState.amount_time.state)
    async with fsm_data(state) as data:
        data["amount_time"] = 15

    user = await DExecute.select_user_all_info(call.from_user.id)

    try:
        await call.message.edit_text(
            _messages["message"][user.lang_code]["select_time_deals"],
            reply_markup=await ikb.select_timer_deals(user.lang_code, "timerDeals_15"),
        )
    except exceptions.TelegramBadRequest:
        logger.debug("Message not modified")


@router.callback_query(
    F.data.startswith("timerDeals_"), StateFilter(AdvertisementState.amount_time.state)
)
async def call_continue_advertisement(call: types.CallbackQuery, state: FSMContext):
    _timer = call.data.split("_")[1]

    user = await DExecute.select_user_all_info(call.from_user.id)

    async with fsm_data(state) as data:
        data["amount_time"] = int(_timer)

    try:
        await call.message.edit_text(
            _messages["message"][user.lang_code]["select_time_deals"],
            reply_markup=await ikb.select_timer_deals(user.lang_code, call.data),
        )
    except exceptions.TelegramBadRequest:
        logger.debug("Message not modified")


async def _confirmation_payload(state, user):
    """(text, markup) for the final confirmation screen, terms included."""
    messages = _messages["message"][user.lang_code]

    async with fsm_data(state) as data:
        _type = data["type_add"]
        crypto = data["crypto"]
        currency = data["currency"]
        crypto_rates = data["crypto_rates"]
        count = data["count"]
        limit_deals = data["limit_deals"]  # list deals limit
        payment_method = data["payment_method"]
        amount_time = data["amount_time"]
        terms = data.get("terms")
        rate_type = _normalize_rate_type(data.get("rate_type"))
        rate_premium = data.get("rate_premium")
        data["date"] = datetime.now().date()
        # Publish immediately: the ad appears in the market right away
        # (the owner can still deactivate it from "My offers"). Both flags
        # are set: `status` is the legacy twin of `advertisement`, and
        # leaving it False made a live ad count as 0/1 in "My offers".
        data["advertisement"] = True
        data["status"] = True
        if not data.get("create_idempotency_key"):
            data["create_idempotency_key"] = uuid.uuid4().hex

    payment_records = await DExecute.select_payments_by_ids(
        user.id_user, payment_method
    )

    _payment_method = ""

    for number, payment in enumerate(payment_method):
        try:
            pay = payment_records.get(int(payment))
        except (TypeError, ValueError):
            continue
        if pay is None:
            continue
        account_number = "*" + pay.payment_data[-4:] if pay.payment_data else ""
        _payment_method += (
            f"{number+1}) {html.escape(str(pay.payment_method or ''))} "
            f"{html.escape(account_number)}\n"
        )

    _amount_time = ""

    if amount_time == 15 or amount_time == 30:
        _amount_time = _messages["button"][user.lang_code]["time_min"].format(
            amount_time
        )

    if amount_time == 1:
        _amount_time = _messages["button"][user.lang_code]["time_hour"].format(
            amount_time
        )

    _type_add = _messages["button"][user.lang_code][_type]

    text = messages["verification_and_confirmation"].format(
        _type_add,
        crypto,
        currency,
        fmt_fiat_rate(crypto_rates),
        currency,
        count,
        crypto,
        limit_deals[0],
        currency,
        float(limit_deals[1]),
        currency,
        _payment_method,
        _amount_time,
    )
    if rate_type == "floating":
        text += "\n" + messages["ad_card_floating_rate"].format(
            premium=_fmt_premium(rate_premium)
        )
    if terms:
        text += (
            f"\n\n{messages['ad_card_terms_label']}\n"
            f"<blockquote expandable>{html.escape(str(terms))}</blockquote>"
        )
    return text, await ikb.create_offer_user(user.lang_code)


async def _show_confirmation(call, state):
    """Render the confirmation screen by editing the current message."""
    await state.set_state(AdvertisementState.date.state)
    user = await DExecute.select_user_all_info(call.from_user.id)
    text, markup = await _confirmation_payload(state, user)
    await call.message.edit_text(text, reply_markup=markup)


async def call_verification_and_confirmation(
    call: types.CallbackQuery, state: FSMContext
):
    """Backward-compatible entry point: confirmation screen directly."""
    return await _show_confirmation(call, state)


def _terms_keyboard(lang_code):
    buttons = _messages["button"][lang_code]
    return types.InlineKeyboardMarkup(
        inline_keyboard=[
            [
                types.InlineKeyboardButton(
                    text=buttons["skip_terms"], callback_data="adTermsSkip"
                )
            ],
            [
                types.InlineKeyboardButton(
                    text=buttons["cancel_state"],
                    callback_data="Advertisement_cancel",
                )
            ],
        ]
    )


@router.callback_query(
    F.data == "continue_timer_deals", StateFilter(AdvertisementState.amount_time.state)
)
async def call_timer_confirmed(call: types.CallbackQuery, state: FSMContext):
    """Payment timer chosen -> ask for the deal terms (optional step)."""
    async with fsm_data(state) as data:
        data["terms"] = None
    await state.set_state(AdvertisementState.terms.state)
    user = await DExecute.select_user_all_info(call.from_user.id)
    await call.message.edit_text(
        _messages["message"][user.lang_code]["ad_terms_prompt"],
        reply_markup=_terms_keyboard(user.lang_code),
    )


@router.callback_query(
    F.data == "adTermsSkip", StateFilter(AdvertisementState.terms.state)
)
async def call_ad_terms_skip(call: types.CallbackQuery, state: FSMContext):
    async with fsm_data(state) as data:
        data["terms"] = None
    await _show_confirmation(call, state)


@router.message(StateFilter(AdvertisementState.terms.state))
async def call_ad_terms_input(message: types.Message, state: FSMContext):
    user = await DExecute.select_user_all_info(message.from_user.id)
    text = (message.text or "").strip()
    if message.text is None or len(text) > 1000:
        return await message.answer(
            _messages["message"][user.lang_code]["error_invalid_value"]
        )
    async with fsm_data(state) as data:
        data["terms"] = text or None
    await state.set_state(AdvertisementState.date.state)
    payload_text, markup = await _confirmation_payload(state, user)
    await message.answer(payload_text, reply_markup=markup)


@router.callback_query(
    F.data == "create_p2p_offer_user", StateFilter(AdvertisementState.date.state)
)
async def call_create_offer(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(AdvertisementState.advertisement.state)
    user = await DExecute.select_user_all_info(call.from_user.id)

    async with fsm_data(state) as data:
        crypto = data["crypto"]
        type_add = data["type_add"]
        currency = data["currency"]
        crypto_rates = data["crypto_rates"]
        count = data["count"]
        limit_deals = data["limit_deals"]  # list deals limit
        payment_method = data["payment_method"]
        amount_time = data["amount_time"]
        terms = data.get("terms")
        rate_type = data.get("rate_type")
        rate_premium = data.get("rate_premium")
        date = data["date"]
        advertisement = data["advertisement"]
        status = data["status"]
        idempotency_key = data.get("create_idempotency_key")

    # FSM holds payment ids as strings; the DB layer validates ownership,
    # stores JSON and applies the idempotency key atomically with escrow.
    payment_method = [int(p) for p in payment_method]

    # Escrow is settled inside this call's single transaction: for sell ads the
    # amount is atomically debited (balance >= count) together with the insert.
    # False means insufficient balance / no balance row — nothing was created.
    created = await DExecute.add_advertisement(
        crypto,
        currency,
        crypto_rates,
        count,
        payment_method,
        amount_time,
        date,
        advertisement,
        status,
        call.from_user.id,
        type_add,
        limit_deals,
        idempotency_key=idempotency_key,
        terms=terms,
        rate_type=rate_type,
        rate_premium=rate_premium,
    )
    if not created:
        await state.clear()
        balance_user = await DExecute.select_one_balance_user(call.from_user.id, crypto)
        return await call.answer(
            _messages["message"][user.lang_code]["error_insufficient_balance"].format(
                balance_user if balance_user is not None else 0, crypto
            ),
            show_alert=True,
        )

    await state.clear()
    await call.answer(
        _messages["message"][user.lang_code]["alert_success_create_offer"],
        show_alert=False,
    )
    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_type_ad"],
        reply_markup=await ikb.select_create_advertisement_type(user.lang_code),
    )


@router.callback_query(
    F.data == "Advertisement_cancel", StateFilter(AdvertisementState)
)
async def call_cancel_state(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    await state.set_state(None)

    user = await DExecute.select_user_all_info(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_type_ad"],
        reply_markup=await ikb.select_create_advertisement_type(user.lang_code),
    )
