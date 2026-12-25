import logging

from aiogram import types
from aiogram.dispatcher.filters import Text

from loader import dp
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


@dp.callback_query_handler(text="sell")
async def sell_crypto(call: types.CallbackQuery):
    logger.debug("sell menu opened")
    user = await datapro.processing_select_all_info_user(call.from_user.id)
    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_cryptocurrency_sell"],
        reply_markup=await ikb.market_sell(user.lang_code, datapro, call.from_user.id),
    )


@dp.callback_query_handler(Text(startswith="p2pSellType_"))
async def sell_pay(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)
    p2p_currency = await datapro.processing_select_user_p2p_market(call.from_user.id)

    if p2p_currency is None:
        logger.warning(
            "sell_pay: no P2P market settings for user %s", call.from_user.id
        )
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_payment_sell"].format(
            p2p_currency.currency_market
        ),
        reply_markup=await ikb.select_sell_payment_method_type(
            user.lang_code,
            p2p_currency.currency_market,
            datapro,
            call.data.split("_")[1],
        ),
    )


@dp.callback_query_handler(Text(startswith="p2pTypePayments_"))
async def give_offers_users(call: types.CallbackQuery):
    call_data = call.data.split("_")
    user = await datapro.processing_select_all_info_user(call.from_user.id)

    user_p2p_market = await datapro.processing_select_user_p2p_market(call.from_user.id)

    if user_p2p_market is None:
        logger.warning(
            "give_offers_users: no P2P market settings for user %s", call.from_user.id
        )
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    side = call_data[3] if len(call_data) > 3 else "sell"
    type_filter = "buy" if side == "sell" else "sell"
    offers = await datapro.processing_select_advertisement_user_method(
        call_data[1], user_p2p_market.currency_market, str(call_data[2]), type_filter
    )
    visible = [o for o in (offers or []) if o.id_user != call.from_user.id]
    logger.debug(
        "deal offers for user %s side=%s: %s",
        call.from_user.id,
        side,
        len(visible),
    )

    lang_code = user.lang_code
    text_key = "offers_found_title" if visible else "no_offers_found"
    await call.message.edit_text(
        _messages["message"][lang_code][text_key],
        reply_markup=await ikb.offers_for_deal(lang_code, visible, side),
    )
