"""On-chain deposit monitor: poll chain APIs, record, credit, notify.

Runs as a background loop next to the price/expiry loops. Each cycle
it checks every known deposit address:

- BTC (mempool.space): sum vouts paying the address per tx;
  confirmations = tip_height - block_height + 1.
- USDT/TRON (TronGrid): incoming TRC-20 transfers of the USDT
  contract; confirmations from gettransactioninfobyid blockNumber
  vs the current head block.

Detected transfers are recorded (idempotent by txid) and credited
exactly once by the DB layer once they reach the confirmation
threshold; the user gets a localized notification. All network/parse
failures are isolated per address -- a sick API never breaks the loop
or other users' deposits.
"""

import asyncio
import logging
from decimal import Decimal

import aiohttp
from aiogram.exceptions import TelegramAPIError

from loader import bot
from src.processing import data_processing as datapro
from src.settings.config import (
    DEPOSIT_CONFIRMATIONS_BTC,
    DEPOSIT_CONFIRMATIONS_TRON,
    TRONGRID_API_KEY,
)
from src.system.message_system import _messages

logger = logging.getLogger(__name__)

_POLL_SECONDS = 90
_CONCURRENCY = 5

_BTC_TIP_URL = "https://mempool.space/api/blocks/tip/height"
_BTC_TXS_URL = "https://mempool.space/api/address/{address}/txs"
_TRON_HEAD_URL = "https://api.trongrid.io/wallet/getnowblock"
_TRON_TXS_URL = "https://api.trongrid.io/v1/accounts/{address}/transactions/trc20"
_TRON_TX_INFO_URL = "https://api.trongrid.io/wallet/gettransactioninfobyid"
USDT_TRON_CONTRACT = "TR7NHqjeKQxGTCi8q8ZY4pL8otSzgjLj6t"


# -- pure parsers (unit-tested, no I/O) -----------------------------------


def parse_btc_incoming(txs, address):
    """[(txid, amount_btc, block_height|None)] for outputs paying `address`."""
    out = []
    for tx in txs or []:
        total_sat = sum(
            int(o.get("value", 0))
            for o in tx.get("vout", [])
            if o.get("scriptpubkey_address") == address
        )
        if total_sat <= 0:
            continue
        status = tx.get("status", {})
        block_height = status.get("block_height") if status.get("confirmed") else None
        out.append((tx.get("txid"), Decimal(total_sat) / Decimal(10**8), block_height))
    return out


_B58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _tron_to_hex(address: str) -> str | None:
    """Base58Check T-address -> 21-byte hex payload (with 0x41), or None."""
    num = 0
    for ch in address:
        idx = _B58_ALPHABET.find(ch)
        if idx < 0:
            return None
        num = num * 58 + idx
    raw = num.to_bytes((num.bit_length() + 7) // 8, "big")
    raw = b"\x00" * (len(address) - len(address.lstrip("1"))) + raw
    if len(raw) != 25:
        return None
    return raw[:-4].hex()


def _tron_same_address(candidate, address: str, address_hex: str | None) -> bool:
    if not candidate:
        return False
    cand = str(candidate)
    if cand == address:
        return True
    return address_hex is not None and cand.lower().removeprefix("0x") == address_hex


def parse_tron_incoming(payload, address):
    """[(txid, amount_usdt, block_number|None)] incoming USDT transfers.

    The TRC-20 list endpoint doesn't carry block numbers, so block is
    always None here; the monitor resolves confirmations per txid via
    gettransactioninfobyid. `to` may be base58 or hex depending on
    endpoint version -- both forms match.
    """
    address_hex = _tron_to_hex(address)
    out = []
    for transfer in (payload or {}).get("data", []):
        info = transfer.get("token_info") or {}
        if info.get("address") != USDT_TRON_CONTRACT:
            continue
        if not _tron_same_address(transfer.get("to"), address, address_hex):
            continue
        decimals = int(info.get("decimals", 6))
        amount = Decimal(int(transfer.get("value", 0))) / (Decimal(10) ** decimals)
        if amount <= 0:
            continue
        out.append(
            (transfer.get("txID") or transfer.get("transaction_id"), amount, None)
        )
    return out


# -- chain API helpers ------------------------------------------------------


async def _get_json(session, url, *, headers=None):
    async with session.get(
        url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)
    ) as response:
        if response.status != 200:
            logger.debug(
                "deposit api %s -> HTTP %s", url.split("/")[2], response.status
            )
            return None
        return await response.json()


def _tron_headers():
    return {"TRON-PRO-API-KEY": TRONGRID_API_KEY} if TRONGRID_API_KEY else None


async def _btc_tip_height(session):
    tip = await _get_json(session, _BTC_TIP_URL)
    return int(tip) if isinstance(tip, int) else None


async def _tron_head_number(session):
    payload = await _get_json(session, _TRON_HEAD_URL, headers=_tron_headers())
    try:
        return int(payload["block_header"]["raw_data"]["number"])
    except (KeyError, TypeError, ValueError):
        return None


async def _tron_block_number(session, txid):
    # gettransactioninfobyid is a POST read on TronGrid nodes.
    async with session.post(
        _TRON_TX_INFO_URL,
        json={"value": txid},
        headers=_tron_headers(),
        timeout=aiohttp.ClientTimeout(total=10),
    ) as response:
        if response.status != 200:
            return None
        info = await response.json()
    block = (info or {}).get("blockNumber")
    return int(block) if block is not None else None


# -- crediting + notification -----------------------------------------------


async def _credit_and_notify(deposit_tx_id):
    info = await datapro.processing_credit_deposit_tx(deposit_tx_id)
    if info is None:
        return
    try:
        user = await datapro.processing_select_all_info_user(info.id_user)
        lang_code = user.lang_code if user is not None else "en"
        text = _messages["message"][lang_code]["deposit_credited"].format(
            amount=format(info.amount.normalize(), "f"), coin=info.coin
        )
        await bot.send_message(info.id_user, text)
    except TelegramAPIError as exc:
        logger.debug("Could not notify about deposit credit: %s", exc)
    except Exception:
        logger.debug("Deposit credit notification failed", exc_info=True)


# -- per-address processing ---------------------------------------------------


async def _process_btc(session, id_user, address, tip_height):
    txs = await _get_json(session, _BTC_TXS_URL.format(address=address))
    for txid, amount, block_height in parse_btc_incoming(txs, address):
        if not txid:
            continue
        row_id = await datapro.processing_record_deposit_tx(
            txid, "BTC", "BTC", address, id_user, amount
        )
        if row_id is None or block_height is None or tip_height is None:
            continue
        if tip_height - block_height + 1 >= DEPOSIT_CONFIRMATIONS_BTC:
            await _credit_and_notify(row_id)


async def _process_tron(session, id_user, address, head_number):
    payload = await _get_json(
        session,
        _TRON_TXS_URL.format(address=address) + "?only_confirmed=false&limit=50",
        headers=_tron_headers(),
    )
    for txid, amount, _block in parse_tron_incoming(payload, address):
        if not txid:
            continue
        row_id = await datapro.processing_record_deposit_tx(
            txid, "TRON", "USDT", address, id_user, amount
        )
        if row_id is None or head_number is None:
            continue
        block_number = await _tron_block_number(session, txid)
        if block_number is None:
            continue  # not included in a block yet
        if head_number - block_number >= DEPOSIT_CONFIRMATIONS_TRON:
            await _credit_and_notify(row_id)


async def _cycle(session):
    addresses = await datapro.processing_select_all_deposit_addresses()
    if not addresses:
        return
    tip_height = head_number = None
    if any(network == "BTC" for _u, _c, network, _a in addresses):
        tip_height = await _btc_tip_height(session)
    if any(network == "TRON" for _u, _c, network, _a in addresses):
        head_number = await _tron_head_number(session)

    semaphore = asyncio.Semaphore(_CONCURRENCY)

    async def process(row):
        id_user, _coin, network, address = row
        async with semaphore:
            try:
                if network == "BTC":
                    await _process_btc(session, id_user, address, tip_height)
                elif network == "TRON":
                    await _process_tron(session, id_user, address, head_number)
            except Exception:
                logger.debug(
                    "deposit processing failed for %s %s",
                    network,
                    address,
                    exc_info=True,
                )

    await asyncio.gather(*(process(row) for row in addresses))


async def while_deposits(enabled):
    """Background loop: poll deposit addresses until disabled/cancelled."""
    logger.info("On-chain deposit monitor started")
    session = aiohttp.ClientSession()
    try:
        while enabled:
            try:
                await _cycle(session)
            except Exception:
                logger.error("deposit monitor cycle failed", exc_info=True)
            await asyncio.sleep(_POLL_SECONDS)
    finally:
        await session.close()
