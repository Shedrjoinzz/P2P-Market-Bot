import logging

from aiogram import F, types

from loader import router
from src.database.dbase import DExecute
from src.handlers.keyboards import inline_keyboards as ikb
from src.system.message_system import _messages

logger = logging.getLogger(__name__)


@router.callback_query(F.data == "buy")
async def buy_crypto(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)
    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_cryptocurrency_buy"],
        reply_markup=await ikb.market_buy(user.lang_code, call.from_user.id),
    )


@router.callback_query(F.data.startswith("p2pBuyType_"))
async def buy_pay(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)
    p2p_currency = await DExecute.select_user_p2p_market(call.from_user.id)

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
            call.data.split("_")[1],
            side="buy",
        ),
    )


def _page(call) -> int:
    try:
        return int(call.data.rsplit("_", 1)[-1])
    except ValueError:
        return 1


@router.callback_query(F.data.startswith("buyCoinsPage_"))
async def buy_coins_page(call: types.CallbackQuery):
    user = await DExecute.select_user_all_info(call.from_user.id)
    await call.message.edit_text(
        _messages["message"][user.lang_code]["select_cryptocurrency_buy"],
        reply_markup=await ikb.market_buy(
            user.lang_code, call.from_user.id, _page(call)
        ),
    )
