from aiogram import F, types

from loader import router
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.system.message_system import _messages


@router.callback_query(F.data.startswith("page:"))
async def call_page_my_offers(call: types.CallbackQuery):
    page = int(call.data.split(":")[1])
    user = await datapro.processing_select_all_info_user(call.from_user.id)
    await call.message.edit_text(
        _messages["message"][user.lang_code]["offers_manager"],
        reply_markup=await ikb.offers(user.lang_code, datapro, call.from_user.id, page),
    )
