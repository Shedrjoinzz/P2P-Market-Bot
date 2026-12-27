from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages


@router.callback_query(F.data == "setting")
async def setting_user(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["setting"].format(
            user[1], user[2], user.currency.upper()
        ),
        reply_markup=await ikb.setting_menu(
            user.lang_code, user.currency.upper(), getattr(user, "timezone", None)
        ),
    )
