from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages


@router.callback_query(F.data == "back_menu")
async def back_main_menu(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["old_user"],
        reply_markup=await ikb.main_menu(lang_code=user.lang_code),
    )
