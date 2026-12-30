"""Admin-only coin listing and dispute management.

Commands (callers must be listed in the ADMIN_IDS env variable; anyone
else is silently ignored):
  /addcoin <SYMBOL>  - validate on Binance and list the coin (or re-enable)
  /delcoin <SYMBOL>  - delist (status=False; prices/ads stop using it)
  /coins             - list every coin with its status
  /resetpin <user_id> - reset a user's withdrawal password + lockout
  /disputes          - list disputed orders; buttons release escrow to
                       the buyer or refund the reservation to the seller

A newly listed coin appears in market menus and the ad-creation crypto
picker immediately (keyboards read crypto_listing dynamically), and the
background rates loop starts fetching its prices (upsert).
Replies are localized via _messages using the admin's stored language.
"""

import logging
import re

from aiogram import F, exceptions, types
from aiogram.filters import Command, CommandObject

from loader import router
from src.database.dbase import DExecute
from src.settings.config import ADMIN_IDS
from src.system import coin_registry
from src.system.message_system import _messages
from src.system.order_notifications import notify_order_event

logger = logging.getLogger(__name__)

_SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,15}$")


def _is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def _parse_symbol(text: str) -> str | None:
    """Normalise a user-supplied coin symbol; None when malformed."""
    symbol = (text or "").strip().upper()
    return symbol if _SYMBOL_RE.match(symbol) else None


async def _lang_code_for(user_id: int) -> str:
    user = await DExecute.select_user_all_info(user_id)
    return user.lang_code if user is not None else "ru"


async def _messages_for(user_id: int) -> dict:
    """Localized message catalog for the admin (stored language)."""
    return _messages["message"][await _lang_code_for(user_id)]


def _wallet_unavailable_text(messages: dict, wallet_hd_module) -> str:
    """Actionable reason the HD wallet addresses cannot be shown."""
    key = (
        "admin_wallet_invalid"
        if wallet_hd_module.wallet_status() == wallet_hd_module.WALLET_INVALID
        else "admin_wallet_not_configured"
    )
    return messages[key]


@router.message(Command("addcoin"))
async def call_add_coin(message: types.Message, command: CommandObject):
    if not _is_admin(message.from_user.id):
        logger.debug("addcoin from non-admin %s ignored", message.from_user.id)
        return
    messages = await _messages_for(message.from_user.id)
    symbol = _parse_symbol(command.args)
    if symbol is None:
        return await message.answer(messages["admin_addcoin_usage"])
    logger.info("Admin %s listing coin %s", message.from_user.id, symbol)

    existing = {
        row.name: row.status for row in await DExecute.select_all_listing_crypto()
    }
    if symbol in existing and existing[symbol]:
        return await message.answer(
            messages["admin_coin_already_listed"].format(coin=symbol)
        )
    if symbol in existing:  # disabled earlier -> re-enable
        if await DExecute.update_listing_status(symbol, True):
            return await message.answer(
                messages["admin_coin_reenabled"].format(coin=symbol)
            )
        return await message.answer(
            messages["admin_coin_enable_failed"].format(coin=symbol)
        )

    if await DExecute.add_listing_crypto(symbol):
        return await message.answer(messages["admin_coin_added"].format(coin=symbol))
    return await message.answer(
        messages["admin_coin_not_on_binance"].format(coin=symbol)
    )


@router.message(Command("delcoin"))
async def call_del_coin(message: types.Message, command: CommandObject):
    if not _is_admin(message.from_user.id):
        logger.debug("delcoin from non-admin %s ignored", message.from_user.id)
        return
    messages = await _messages_for(message.from_user.id)
    symbol = _parse_symbol(command.args)
    if symbol is None:
        return await message.answer(messages["admin_delcoin_usage"])
    logger.info("Admin %s delisting coin %s", message.from_user.id, symbol)
    if await DExecute.update_listing_status(symbol, False):
        return await message.answer(messages["admin_coin_delisted"].format(coin=symbol))
    return await message.answer(messages["admin_coin_not_listed"].format(coin=symbol))


@router.message(Command("coins"))
async def call_coins(message: types.Message):
    if not _is_admin(message.from_user.id):
        logger.debug("coins from non-admin %s ignored", message.from_user.id)
        return
    messages = await _messages_for(message.from_user.id)
    rows = await DExecute.select_all_listing_crypto()
    if not rows:
        return await message.answer(messages["admin_coins_empty"])
    lines = [
        f"{'✅' if row.status else '⏸'} <b>{row.name}</b> ({row.date})" for row in rows
    ]
    await message.answer(messages["admin_coins_title"] + "\n\n" + "\n".join(lines))


@router.message(Command("hotwallet"))
async def call_hotwallet(message: types.Message):
    """Show the hot wallet funding addresses (admin only)."""
    if not _is_admin(message.from_user.id):
        logger.debug("hotwallet from non-admin %s ignored", message.from_user.id)
        return
    messages = await _messages_for(message.from_user.id)
    from src.system import wallet_hd as _whd

    wallet = _whd.get_wallet()
    if wallet is None:
        return await message.answer(_wallet_unavailable_text(messages, _whd))
    lines = [messages["hot_wallet_title"], ""]
    for coin, network in coin_registry.WALLET_ROUTES:
        lines.append(
            f"{coin}/{network}: <code>{wallet.hot_address(coin, network)}</code>"
        )
    await message.answer("\n".join(lines))


@router.message(Command("resetpin"))
async def call_resetpin(message: types.Message):
    """Reset a user's withdrawal password (admin only).

    Clears the hash, the failure counter and any lockout, and
    notifies the user (in their language) so they can set a new
    password in Settings -> Security.
    """
    if not _is_admin(message.from_user.id):
        logger.debug("resetpin from non-admin %s ignored", message.from_user.id)
        return
    messages = await _messages_for(message.from_user.id)
    parts = (message.text or "").split()
    target_id = None
    if len(parts) == 2:
        try:
            target_id = int(parts[1])
        except ValueError:
            target_id = None
    if target_id is None:
        await message.answer(messages["resetpin_usage"])
        return
    if not await DExecute.clear_withdraw_password(target_id):
        await message.answer(messages["resetpin_user_not_found"].format(user=target_id))
        return
    from src.handlers.user.security import forget_pin_verified

    forget_pin_verified(target_id)
    target_messages = await _messages_for(target_id)
    try:
        await message.bot.send_message(
            target_id, target_messages["security_password_removed_notice"]
        )
    except Exception:
        logger.debug("resetpin notice to %s failed", target_id, exc_info=True)
    await message.answer(messages["resetpin_done"].format(user=target_id))


@router.message(Command("mainwallet"))
async def call_mainwallet(message: types.Message):
    """Show the main (sweep destination) wallet addresses (admin only)."""
    if not _is_admin(message.from_user.id):
        logger.debug("mainwallet from non-admin %s ignored", message.from_user.id)
        return
    messages = await _messages_for(message.from_user.id)
    from src.system import wallet_hd as _whd

    wallet = _whd.get_wallet()
    if wallet is None:
        return await message.answer(_wallet_unavailable_text(messages, _whd))
    lines = [messages["main_wallet_title"], ""]
    for coin, network in coin_registry.WALLET_ROUTES:
        lines.append(
            f"{coin}/{network}: <code>{wallet.main_address(coin, network)}</code>"
        )
    await message.answer("\n".join(lines))


async def _disputes_view(lang_code: str):
    """Text + keyboard listing open disputes for the admin."""
    orders = await DExecute.select_disputed_orders()
    messages = _messages["message"][lang_code]
    if not orders:
        return messages["admin_no_disputes"], None
    buttons = _messages["button"][lang_code]
    lines = []
    rows = []
    for order in orders:
        lines.append(
            f"#{order.id} • {order.count} {order.crypto} • "
            f"{order.amount_fiat} {order.currency} • "
            f"{order.seller_id} → {order.buyer_id}"
        )
        rows.append(
            [
                types.InlineKeyboardButton(
                    text=buttons["dispute_release_buyer"],
                    callback_data=f"resolveRelease_{order.id}",
                ),
                types.InlineKeyboardButton(
                    text=buttons["dispute_refund_seller"],
                    callback_data=f"resolveRefund_{order.id}",
                ),
            ]
        )
    markup = types.InlineKeyboardMarkup(inline_keyboard=rows)
    return messages["admin_disputes_title"] + "\n\n" + "\n".join(lines), markup


@router.message(Command("disputes"))
async def call_disputes(message: types.Message):
    if not _is_admin(message.from_user.id):
        logger.debug("disputes from non-admin %s ignored", message.from_user.id)
        return
    lang_code = await _lang_code_for(message.from_user.id)
    text, markup = await _disputes_view(lang_code)
    await message.answer(text, reply_markup=markup)


async def _resolve_dispute(call: types.CallbackQuery, outcome: str) -> None:
    if not _is_admin(call.from_user.id):
        logger.debug("resolve dispute from non-admin %s ignored", call.from_user.id)
        return
    lang_code = await _lang_code_for(call.from_user.id)
    messages = _messages["message"][lang_code]
    try:
        order_id = int(call.data.split("_")[1])
    except (ValueError, IndexError):
        return await call.answer(messages["order_not_found"], show_alert=True)
    order = await DExecute.resolve_dispute(order_id, outcome)
    if order is None:
        return await call.answer(messages["order_not_found"], show_alert=True)
    logger.info(
        "Admin %s resolved dispute on order %s (%s)",
        call.from_user.id,
        order_id,
        outcome,
    )
    admin_key = (
        "admin_dispute_released" if outcome == "release" else "admin_dispute_refunded"
    )
    await call.answer(messages[admin_key].format(order_id=order.id))
    notify_key = (
        "notify_dispute_released" if outcome == "release" else "notify_dispute_refunded"
    )
    await notify_order_event(order, order.buyer_id, notify_key)
    await notify_order_event(order, order.seller_id, notify_key)
    text, markup = await _disputes_view(lang_code)
    try:
        await call.message.edit_text(text, reply_markup=markup)
    except exceptions.TelegramAPIError:
        logger.debug("Disputes list refresh failed for order %s", order_id)


@router.callback_query(F.data.startswith("resolveRelease_"))
async def call_resolve_release(call: types.CallbackQuery):
    await _resolve_dispute(call, "release")


@router.callback_query(F.data.startswith("resolveRefund_"))
async def call_resolve_refund(call: types.CallbackQuery):
    await _resolve_dispute(call, "refund")
