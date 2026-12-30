import logging
import re
from datetime import datetime
from types import SimpleNamespace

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


async def _show_invoice_preview(message, code, lang_code, user_id, state=None):
    from src.handlers.user.invoices import show_invoice_preview

    return await show_invoice_preview(message, code, lang_code, user_id, state=state)


async def _register_new_user(
    user_id,
    first_name,
    last_name,
    username,
    chat_id,
    code_lang,
    currency,
    payload,
    terms_accepted_at=None,
    timezone_name=None,
):
    ref_id = payload.split("-")[0]

    await DExecute.add_new_user(
        args=(
            user_id,
            first_name,
            last_name,
            f"@{username}",
            0,
            0,
            datetime.now().date(),
            code_lang,
            currency,
            terms_accepted_at,
            timezone_name,
        )
    )
    try:
        # Anonymous by default: every new trader gets a random P2P
        # name instead of trading under their Telegram name/handle.
        await DExecute.assign_random_p2p_username(user_id)
    except Exception:
        logger.debug("Random P2P name assignment failed", exc_info=True)

    if ref_id != "":
        if ref_id != str(chat_id):
            try:
                is_ref_user = await DExecute.select_user_all_info(int(ref_id))
                if is_ref_user is not None:
                    await DExecute.add_new_ref(
                        args=(user_id, int(ref_id), datetime.now().date())
                    )
                    settings = await DExecute.get_notification_settings(int(ref_id))
                    if settings.referral_rewards_enabled:
                        try:
                            await bot.send_message(
                                int(ref_id),
                                _messages["message"][code_lang]["new_ref"],
                                disable_notification=not settings.referral_rewards_sound,
                            )
                        except Exception:
                            logger.debug(
                                "Referrer unreachable (bot blocked?)", exc_info=True
                            )
                else:
                    await DExecute.add_new_ref(
                        args=(user_id, None, datetime.now().date())
                    )
            except ValueError:
                await DExecute.add_new_ref(args=(user_id, None, datetime.now().date()))

    if ref_id == "":
        await DExecute.add_new_ref(args=(user_id, None, datetime.now().date()))


async def _deliver_new_user_start(
    message, user_id, chat_id, code_lang, payload, state=None
):
    invoice_code = (
        payload[2:].split()[0]
        if payload.startswith("IV") and len(payload) > 2
        else None
    )
    check_code = payload[len("check_") :] if payload.startswith("check_") else None
    if invoice_code:
        sent = await _show_invoice_preview(
            message, invoice_code, code_lang, user_id, state=state
        )
    elif check_code:
        sent = await _show_check_preview(
            message, check_code.split()[0], code_lang, user_id
        )
    elif "market" in payload.split("-"):
        sent = await message.answer(
            _messages["message"][code_lang]["p2p"],
            reply_markup=await ikb.market_menu(lang_code=code_lang, id_user=user_id),
        )
    else:
        sent = await message.answer(
            _messages["message"][code_lang]["new_user"],
            reply_markup=await ikb.main_menu(lang_code=code_lang),
        )
    await nav_tracker.activate(bot, chat_id, user_id, sent.message_id)
    return sent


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

        from src.handlers.user.onboarding import begin_onboarding

        return await begin_onboarding(
            message,
            state,
            payload=payload,
            detected_lang=code_lang,
            currency=currency,
        )

    invoice_code = (
        payload[2:].split()[0]
        if payload.startswith("IV") and len(payload) > 2
        else None
    )
    if invoice_code:
        sent = await _show_invoice_preview(
            message, invoice_code, user.lang_code, message.from_user.id, state=state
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

    userinfo_match = re.match(r"^userinfo[_-]([A-Za-z][A-Za-z0-9_]{4,31})$", payload)
    if userinfo_match:
        from src.handlers.user.p2p_profile import show_public_profile

        target = await DExecute.select_user_by_p2p_username(userinfo_match.group(1))
        if target is not None:
            sent = await show_public_profile(
                message, message.from_user.id, target.id_user
            )
            if sent is not None:
                await state.set_state(None)
                await nav_tracker.activate(
                    bot, message.chat.id, message.from_user.id, sent.message_id
                )
                return sent

    profile_match = re.match(r"^u(\d+)(?:o(\d+))?$", payload)
    if profile_match:
        from src.handlers.user.p2p_profile import show_public_profile

        offer_ref = profile_match.group(2)
        sent = await show_public_profile(
            message,
            message.from_user.id,
            int(profile_match.group(1)),
            int(offer_ref) if offer_ref else None,
        )
        if sent is not None:
            await state.set_state(None)
            await nav_tracker.activate(
                bot, message.chat.id, message.from_user.id, sent.message_id
            )
            return sent

    offer_match = re.match(r"^O(\d+)$", payload)
    if offer_match:
        offer = await DExecute.select_offer(int(offer_match.group(1)))
        if (
            offer is not None
            and offer.advertisement
            and offer.id_user != message.from_user.id
        ):
            from src.handlers.user.deals import _render_offer_card

            await state.set_state(None)
            await _render_offer_card(
                SimpleNamespace(message=message),
                state,
                offer,
                user.lang_code,
                None,
            )
            await nav_tracker.activate(
                bot, message.chat.id, message.from_user.id, message.message_id
            )
            return message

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
