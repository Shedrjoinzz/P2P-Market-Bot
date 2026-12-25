from aiogram import types
from aiogram.dispatcher.filters import Text

from loader import dp
from src.database.model import normalize_lang_code
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.system.message_system import _messages


@dp.callback_query_handler(text="bot_language")
async def replace_language_bot(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_language_bot"],
        reply_markup=await ikb.select_language_bot(user.lang_code),
    )


@dp.callback_query_handler(Text(startswith="selectLanguageBot_"))
async def set_language_bot(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    lang_code = call.data.split("_")[1]
    if normalize_lang_code(lang_code) != lang_code:
        # callback_data is client-controlled: never write/index an
        # unsupported language (it would KeyError every later screen).
        return await call.answer(
            _messages["message"][user.lang_code]["unsupported_language"],
            show_alert=True,
        )

    await datapro.processing_update_language_bot(
        id_user=call.from_user.id, lang_code=lang_code
    )

    await call.message.edit_text(
        _messages["message"][lang_code]["old_user"],
        reply_markup=await ikb.main_menu(lang_code=lang_code),
    )
