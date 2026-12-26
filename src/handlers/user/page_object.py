from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages


@router.callback_query(F.data.startswith("page:"))
async def call_page_my_offers(call: types.CallbackQuery):
    page = int(call.data.split(":")[1])
    user = await DExecute.select_user_all_info(call.from_user.id)
    await call.message.edit_text(
        _messages["message"][user.lang_code]["offers_manager"],
        reply_markup=await ikb.offers(user.lang_code, call.from_user.id, page),
    )
