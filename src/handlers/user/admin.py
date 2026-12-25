"""Admin-only coin listing management.

Commands (callers must be listed in the ADMIN_IDS env variable; anyone
else is silently ignored):
  /addcoin <SYMBOL>  - validate on Binance and list the coin (or re-enable)
  /delcoin <SYMBOL>  - delist (status=False; prices/ads stop using it)
  /coins             - list every coin with its status

A newly listed coin appears in market menus and the ad-creation crypto
picker immediately (keyboards read crypto_listing dynamically), and the
background rates loop starts fetching its prices (upsert).
"""

import logging
import re

from aiogram import types

from loader import dp
from src.processing import data_processing as datapro
from src.settings.config import ADMIN_IDS

logger = logging.getLogger(__name__)

_SYMBOL_RE = re.compile(r"^[A-Z0-9]{2,15}$")


def _is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def _parse_symbol(text: str) -> str | None:
    """Normalise a user-supplied coin symbol; None when malformed."""
    symbol = (text or "").strip().upper()
    return symbol if _SYMBOL_RE.match(symbol) else None


@dp.message_handler(commands=["addcoin"])
async def call_add_coin(message: types.Message):
    if not _is_admin(message.from_user.id):
        logger.debug("addcoin from non-admin %s ignored", message.from_user.id)
        return
    symbol = _parse_symbol(message.get_args())
    if symbol is None:
        return await message.answer(
            "Использование: /addcoin <СИМВОЛ> (например: /addcoin SOL)"
        )
    logger.info("Admin %s listing coin %s", message.from_user.id, symbol)

    existing = {
        row.name: row.status
        for row in await datapro.processing_select_all_listing_crypto()
    }
    if symbol in existing and existing[symbol]:
        return await message.answer(f"Монета {symbol} уже в листинге.")
    if symbol in existing:  # disabled earlier -> re-enable
        if await datapro.processing_update_listing_status(symbol, True):
            return await message.answer(f"✅ Монета {symbol} снова включена в листинг.")
        return await message.answer(f"Не удалось включить монету {symbol}.")

    if await datapro.processing_add_listing_crypto(symbol):
        return await message.answer(
            f"✅ Монета {symbol} добавлена в листинг. Курсы подтянутся в течение ~10 секунд."
        )
    return await message.answer(
        f"❌ Монета {symbol} не найдена на Binance (нет пары USDT/RUB) или произошла ошибка."
    )


@dp.message_handler(commands=["delcoin"])
async def call_del_coin(message: types.Message):
    if not _is_admin(message.from_user.id):
        logger.debug("delcoin from non-admin %s ignored", message.from_user.id)
        return
    symbol = _parse_symbol(message.get_args())
    if symbol is None:
        return await message.answer("Использование: /delcoin <СИМВОЛ>")
    logger.info("Admin %s delisting coin %s", message.from_user.id, symbol)
    if await datapro.processing_update_listing_status(symbol, False):
        return await message.answer(f"⏸ Монета {symbol} снята с листинга.")
    return await message.answer(f"Монета {symbol} не найдена в листинге.")


@dp.message_handler(commands=["coins"])
async def call_coins(message: types.Message):
    if not _is_admin(message.from_user.id):
        logger.debug("coins from non-admin %s ignored", message.from_user.id)
        return
    rows = await datapro.processing_select_all_listing_crypto()
    if not rows:
        return await message.answer("Листинг пуст.")
    lines = [
        f"{'✅' if row.status else '⏸'} <b>{row.name}</b> ({row.date})" for row in rows
    ]
    await message.answer("🧾 <b>Листинг монет</b>\n\n" + "\n".join(lines))
