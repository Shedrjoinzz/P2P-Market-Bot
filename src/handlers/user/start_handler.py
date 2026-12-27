import logging
from datetime import datetime

from aiogram import types
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext

from loader import bot, router
from src.database.dbase import DExecute
from src.database.model import normalize_lang_code
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages
from src.system.middlewares.nav_tracker import nav_tracker

logger = logging.getLogger(__name__)


async def _show_check_preview(message, code, lang_code, user_id):
    from src.handlers.user.checks import show_check_preview

    return await show_check_preview(message, code, lang_code, user_id)


@router.message(Command("start"))
async def start_handler(message: types.Message, state: FSMContext):
    # Bans are enforced by ThrottlingMiddleware before handlers run; the
    # old per-handler ban branch here was unreachable dead code.
    start_message = message.text
    ref_id = str(start_message[7:])
    list_start_message = start_message[7:].split("-")
    payload = start_message[7:].strip()
    check_code = payload[len("check_") :] if payload.startswith("check_") else None
    if check_code:
        check_code = check_code.split()[0]

    user = await DExecute.select_user_all_info(message.chat.id)

    if user == None:
        code_lang = normalize_lang_code(message.from_user.language_code)
        ref_id = list_start_message[0]
        currency = "rub"

        if code_lang not in ("ru", "en", "uk", "kk", "uz", "az"):
            currency = "usd"

        await DExecute.add_new_user(
            args=(
                message.from_user.id,
                message.from_user.first_name,
                message.from_user.last_name,
                f"@{message.from_user.username}",
                0,
                0,
                datetime.now().date(),
                code_lang,
                currency,
            )
        )

        if ref_id != "":
            if ref_id != str(message.chat.id):
                try:  # блок исключений для проверки идентификатора пользователя на тип int
                    is_ref_user = await DExecute.select_user_all_info(
                        int(ref_id)
                    )  # проверка есть ли такой пользователь в базе

                    if (
                        is_ref_user != None
                    ):  # если пользователь есть то вернёт данные (data != None)
                        await DExecute.add_new_ref(
                            args=(
                                message.from_user.id,
                                int(ref_id),
                                datetime.now().date(),
                            )
                        )  # если рефовод есть, записываем данные в таблицу реф-системы и добавляем в качестве рефовода ref_id с типом int
                        try:  # вдруг рефовод заблокировал бота
                            await bot.send_message(
                                int(ref_id), _messages["message"][code_lang]["new_ref"]
                            )  # так-же сообщение рефоводу что по его ссылке перешёл новый пользователь
                        except Exception:
                            logger.debug(
                                "Referrer unreachable (bot blocked?)", exc_info=True
                            )
                    else:
                        await DExecute.add_new_ref(
                            args=(message.from_user.id, None, datetime.now().date())
                        )  # иначе если такого рефовода нет в базе то записываем ref_id как None

                except ValueError:  # иначе будет такая запись в бд реф-системы
                    await DExecute.add_new_ref(
                        args=(message.from_user.id, None, datetime.now().date())
                    )

        if ref_id == "":
            await DExecute.add_new_ref(
                args=(message.from_user.id, None, datetime.now().date())
            )

        if check_code:
            sent = await _show_check_preview(
                message, check_code, code_lang, message.from_user.id
            )
            await nav_tracker.activate(
                bot, message.chat.id, message.from_user.id, sent.message_id
            )
            return sent

        if (
            "market" in list_start_message
        ):  # если в ссылке содержалось слово market то откроется раздел P2P (заметим что этот блок для тех кто ещё не зарегестрирован в боте, по этому берём code_lang, а не user.lang_code -> 'ru' or 'en')
            sent = await message.answer(
                _messages["message"][code_lang]["p2p"],
                reply_markup=await ikb.market_menu(
                    lang_code=code_lang, id_user=message.from_user.id
                ),
            )
            await nav_tracker.activate(
                bot, message.chat.id, message.from_user.id, sent.message_id
            )
            return sent

        sent = await message.answer(
            _messages["message"][code_lang]["new_user"],
            reply_markup=await ikb.main_menu(lang_code=code_lang),
        )
        await nav_tracker.activate(
            bot, message.chat.id, message.from_user.id, sent.message_id
        )
        return sent

    if check_code:
        await state.set_state(None)
        sent = await _show_check_preview(
            message, check_code, user.lang_code, message.from_user.id
        )
        await nav_tracker.activate(
            bot, message.chat.id, message.from_user.id, sent.message_id
        )
        return sent

    if "market" in list_start_message:
        return await message.answer(
            _messages["message"][user.lang_code]["p2p"],
            reply_markup=await ikb.market_menu(
                lang_code=user.lang_code, id_user=message.from_user.id
            ),
        )

    await state.set_state(None)
    sent = await message.answer(
        _messages["message"][user.lang_code][
            "old_user"
        ],  # если пользователь есть то отправить стартовое сообщение old-пользователю
        reply_markup=await ikb.main_menu(lang_code=user.lang_code),
    )
    # The fresh menu supersedes every older navigation message: strip
    # their keyboards so only this one stays tappable (CryptoBot-style).
    await nav_tracker.activate(
        bot, message.chat.id, message.from_user.id, sent.message_id
    )
