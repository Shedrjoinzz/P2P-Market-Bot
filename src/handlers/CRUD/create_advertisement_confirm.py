import html
import logging
import uuid
from datetime import datetime

from aiogram import F, exceptions, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages

logger = logging.getLogger(__name__)
from src.states.state import AdvertisementState, fsm_data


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


@router.callback_query(
    F.data == "continue_timer_deals", StateFilter(AdvertisementState.amount_time.state)
)
async def call_verification_and_confirmation(
    call: types.CallbackQuery, state: FSMContext
):
    await state.set_state(AdvertisementState.date.state)
    user = await DExecute.select_user_all_info(call.from_user.id)

    async with fsm_data(state) as data:
        _type = data["type_add"]
        crypto = data["crypto"]
        currency = data["currency"]
        crypto_rates = data["crypto_rates"]
        count = data["count"]
        limit_deals = data["limit_deals"]  # list deals limit
        payment_method = data["payment_method"]
        amount_time = data["amount_time"]
        data["date"] = datetime.now().date()
        # Publish immediately: the ad appears in the market right away
        # (the owner can still deactivate it from "My offers").
        data["advertisement"] = True
        data["status"] = False
        if not data.get("create_idempotency_key"):
            data["create_idempotency_key"] = uuid.uuid4().hex

    payment_records = await DExecute.select_payments_by_ids(
        call.from_user.id, payment_method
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

    await call.message.edit_text(
        _messages["message"][user.lang_code]["verification_and_confirmation"].format(
            _type_add,
            crypto,
            currency,
            crypto_rates,
            currency,
            count,
            crypto,
            limit_deals[0],
            currency,
            float(limit_deals[1]),
            currency,
            _payment_method,
            _amount_time,
        ),
        reply_markup=await ikb.create_offer_user(user.lang_code),
    )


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
