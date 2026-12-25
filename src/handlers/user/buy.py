import logging

from aiogram import types
from aiogram.dispatcher.filters import Text

from loader import dp
from src.handlers.keyboards import inline_keyboards as ikb
from src.processing import data_processing as datapro
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


@dp.callback_query_handler(text="buy")
async def buy_crypto(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)
    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_cryptocurrency_buy"],
        reply_markup=await ikb.market_buy(user.lang_code, datapro, call.from_user.id),
    )


@dp.callback_query_handler(Text(startswith="p2pBuyType_"))
async def buy_pay(call: types.CallbackQuery):
    user = await datapro.processing_select_all_info_user(call.from_user.id)
    p2p_currency = await datapro.processing_select_user_p2p_market(call.from_user.id)

    if p2p_currency is None:
        logger.warning("buy_pay: no P2P market settings for user %s", call.from_user.id)
        return await call.answer(
            _messages["message"][user.lang_code]["error_ad_crypto_rate"],
            show_alert=True,
        )

    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_payment_buy"].format(
            p2p_currency.currency_market
        ),
        reply_markup=await ikb.select_sell_payment_method_type(
            user.lang_code,
            p2p_currency.currency_market,
            datapro,
            call.data.split("_")[1],
            side="buy",
        ),
    )
