from aiogram import F, types
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext

from loader import router
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.states.state import EditTitlePayment, fsm_data
from src.system.message_system import _messages


@router.callback_query(F.data.startswith("editPayment_"))
async def call_edit_payment(call: types.CallbackQuery, state: FSMContext):
    await state.set_state(EditTitlePayment.id_payment.state)

    _id_payment = int(call.data.split("_")[1])

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    if (
        await datapro.processing_select_payment_info(call.from_user.id, _id_payment)
        is None
    ):
        await state.clear()
        return await call.answer(
            _messages["message"][user.lang_code]["payment_not_found"], show_alert=True
        )

    async with fsm_data(state) as data:
        data["id_payment"] = _id_payment

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["message_new_add_title_payments"],
        reply_markup=await ikb.cancel_edit_payment(user.lang_code),
    )


@router.message(StateFilter(EditTitlePayment.id_payment))
async def message_new_title(message: types.Message, state: FSMContext):
    payment_title = message.text

    user = await datapro.processing_select_all_info_user(message.from_user.id)

    if not payment_title or not payment_title.strip():
        return await message.answer(
            _messages["message"][user.lang_code]["error_invalid_value"]
        )

    if len(payment_title) > 20:
        payment_title = message.text[:20]

    async with fsm_data(state) as data:
        _id_payment = data["id_payment"]
        await datapro.processing_update_payment_title(
            message.from_user.id, _id_payment, payment_title
        )

    await state.clear()

    await message.answer(
        _messages["message"][user.lang_code]["p2p_payment"],
        reply_markup=await ikb.select_all_payment_user(
            user.lang_code, datapro, message.from_user.id
        ),
    )


@router.callback_query(F.data == "cancel_edit_payment", StateFilter(EditTitlePayment))
async def cancel_edit_payment(call: types.CallbackQuery, state: FSMContext):
    await state.clear()

    user = await datapro.processing_select_all_info_user(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["p2p_payment"],
        reply_markup=await ikb.select_all_payment_user(
            user.lang_code, datapro, call.from_user.id
        ),
    )
