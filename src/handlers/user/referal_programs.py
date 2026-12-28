from aiogram import F, types

from loader import bot, get_bot_username, router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages


@router.callback_query(F.data == "referral_program")
async def information_referal_program(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)

    referrals = await DExecute.select_all_referrals(call.from_user.id)
    bot_username = await get_bot_username(bot)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["referrals_information"].format(
            id_user=call.from_user.id, referrals=referrals, bot_username=bot_username
        ),
        reply_markup=await ikb.back_to_setting(user.lang_code),
    )
