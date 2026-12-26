import asyncio

from aiogram import F, exceptions, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.states.state import AdvertisementState, Payments, fsm_data
from src.system.message_system import _messages


@router.callback_query(F.data == "add_payment_method")
async def call_add_payment_method(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    count_payments = await datapro.processing_select_count_payments_user(
        call.from_user.id
    )

    limit_payments = 15
    if not count_payments is None:
        if count_payments > limit_payments:
            return await call.answer(
                _messages["message"][user.lang_code]["error_max_count_payments"].format(
                    limit_payments
                ),
                show_alert=True,
            )

    await call.message.edit_text(
        _messages["message"][user.lang_code]["message_select_p2p_payments_currency"],
        reply_markup=await ikb.select_currency_bot(
            user.lang_code, user.currency, "Payments", "payment_currency"
        ),
    )


@router.callback_query(F.data.startswith("selectCurrencyPayments_"))
async def add_payments_user(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(Payments.currency.state)

    currency = call.data.split("_")[1].upper()

    async with fsm_data(state) as data:
        data["currency"] = currency

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["message_select_payments"].format(
            currency
        ),
        reply_markup=await ikb.select_payments_admin(user.lang_code, currency, datapro),
    )


@router.callback_query(
    F.data.startswith("addPaymentsAdmin_"), StateFilter(Payments.currency.state)
)
async def add_payments_users(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(Payments.payment.state)
    payments = call.data.split("_")

    async with fsm_data(state) as data:
        data["payment"] = payments[1]
        data["_type"] = payments[2]

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["message_payments_data"].format(
            payments[1]
        ),
        reply_markup=await ikb.state_add_payments_back(user.lang_code),
    )


@router.message(StateFilter(Payments.payment.state))
async def message_data_payments(message: types.Message, state: FSMContext):
    payment_data = message.text
    user = await datapro.processing_select_all_info_user(message.from_user.id)

    if len(payment_data) < 5:
        return await message.answer(
            _messages["message"][user.lang_code]["message_min_characters"]
        )

    if len(payment_data) > 150:
        return await message.answer(
            _messages["message"][user.lang_code]["message_max_characters"]
        )

    async with fsm_data(state) as data:
        data["data"] = message.text

    await state.set_state(Payments.title.state)

    await message.answer(
        _messages["message"][user.lang_code]["message_add_title_payments"],
        reply_markup=await ikb.skip_add_title_payments(user.lang_code),
    )


@router.callback_query(F.data == "skip", StateFilter(Payments.title.state))
async def call_skip_add_title_payments(call: types.CallbackQuery, state: FSMContext):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    async with fsm_data(state) as data:
        await datapro.processing_add_payments_user(
            call.from_user.id,
            data["payment"],
            data["_type"],
            data["data"],
            None,
            data["currency"],
        )
    await state.clear()

    await call.message.edit_text(
        _messages["message"][user.lang_code]["message_successfully_add_payments"]
    )

    await call.message.answer(
        _messages["message"][user.lang_code]["p2p_payment"],
        reply_markup=await ikb.select_all_payment_user(
            user.lang_code, datapro, call.from_user.id
        ),
    )


@router.message(StateFilter(Payments.title.state))
async def message_title_payments(message: types.Message, state: FSMContext):
    payment_data = message.text

    user = await datapro.processing_select_all_info_user(message.from_user.id)

    if len(payment_data) > 20:
        payment_data = payment_data[:20]

    async with fsm_data(state) as data:
        await datapro.processing_add_payments_user(
            message.from_user.id,
            data["payment"],
            data["_type"],
            data["data"],
            payment_data,
            data["currency"],
        )
    await state.clear()
    await message.answer(
        _messages["message"][user.lang_code]["message_successfully_add_payments"]
    )
    await message.answer(
        _messages["message"][user.lang_code]["p2p_payment"],
        reply_markup=await ikb.select_all_payment_user(
            user.lang_code, datapro, message.from_user.id
        ),
    )


@router.callback_query(
    F.data == "add_payment_method_state", StateFilter(AdvertisementState)
)
async def call_add_payment_method_state(call: types.CallbackQuery, state: FSMContext):
    await state.clear()
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    count_payments = await datapro.processing_select_count_payments_user(
        call.from_user.id
    )

    limit_payments = 15
    if not count_payments is None:
        if count_payments > limit_payments:
            return await call.answer(
                _messages["message"][user.lang_code]["error_max_count_payments"].format(
                    limit_payments
                ),
                show_alert=True,
            )

    await call.message.edit_text(
        _messages["message"][user.lang_code]["message_select_p2p_payments_currency"],
        reply_markup=await ikb.select_currency_bot(
            user.lang_code, user.currency, "Payments", "payment_currency"
        ),
    )


@router.callback_query(F.data == "cancel_add_payment_method", StateFilter(Payments))
async def cal_cancel_add_payment_method(call: types.CallbackQuery, state: FSMContext):
    await state.clear()

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["message_select_p2p_payments_currency"],
        reply_markup=await ikb.select_currency_bot(
            user.lang_code, user.currency, "Payments", "payment_currency"
        ),
    )
