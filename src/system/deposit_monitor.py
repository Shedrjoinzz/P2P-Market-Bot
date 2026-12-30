"""On-chain deposit monitor: poll chain APIs, record, credit, notify.

Runs as a background loop next to the price/expiry loops. Each cycle
it checks every known deposit address:

- BTC (mempool.space) / LTC (litecoinspace.org): sum vouts paying
  the address per tx; confirmations = tip_height - block_height + 1.
- USDT/TRON (TronGrid): incoming TRC-20 transfers of the USDT
  contract; confirmations from gettransactioninfobyid blockNumber
  vs the current head block.
- GRAM/TON (Toncenter v3): native transfers whose in_msg pays the
  address; TON finality is seconds-fast, so a transfer credits once
  it is at least DEPOSIT_MIN_AGE_TON_SECONDS old.

Detected transfers are recorded (idempotent by txid) and credited
exactly once by the DB layer once they reach the confirmation
threshold; the user gets a localized notification. All network/parse
failures are isolated per address -- a sick API never breaks the loop
or other users' deposits.
"""

import asyncio
import base64
import logging
import re
import time
from decimal import Decimal

import aiohttp
from aiogram.exceptions import TelegramAPIError
from Crypto.Hash import keccak

from loader import bot
from src.database.dbase import DExecute
from src.settings.config import (
    BSC_RPC_URL,
    DEPOSIT_CONFIRMATIONS_BSC,
    DEPOSIT_CONFIRMATIONS_BTC,
    DEPOSIT_CONFIRMATIONS_ETH,
    DEPOSIT_CONFIRMATIONS_LTC,
    DEPOSIT_CONFIRMATIONS_TRON,
    DEPOSIT_MIN_AGE_TON_SECONDS,
    ETH_RPC_URL,
    TONCENTER_API_KEY,
    TRONGRID_API_KEY,
    WITHDRAW_DECIMALS,
)
from src.system import wallet_hd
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
_TRON_NATIVE_TXS_URL = "https://api.trongrid.io/v1/accounts/{address}/transactions"
_ETH_BLOCKSCOUT_URL = "https://eth.blockscout.com/api/v2"
_BSC_BLOCKSCOUT_URL = "https://bsc.blockscout.com/api/v2"
_LTC_TIP_URL = "https://litecoinspace.org/api/blocks/tip/height"
_LTC_TXS_URL = "https://litecoinspace.org/api/address/{address}/txs"
_TON_TXS_URL = (
    "https://toncenter.com/api/v3/transactions?account={address}&limit=50&sort=desc"
)
USDT_ETH_CONTRACT = "0xdAC17F958D2ee523a220620699459007C13D8313"
USDC_ETH_CONTRACT = "0xA0b86991c6218b36c1d19D4a2e9Eb0cE3606eB48"
XAUT_ETH_CONTRACT = "0x68749665FF8D2d112Fa859AA293F07A622782F38"
# ERC-20 tokens credited by the Ethereum monitor, coin -> contract.
# A new token on a supported chain joins by adding its verified
# contract here (plus a deposit route in coin_registry).
ETH_TOKEN_CONTRACTS = {
    "USDT": USDT_ETH_CONTRACT,
    "USDC": USDC_ETH_CONTRACT,
    "XAUT": XAUT_ETH_CONTRACT,
}
# USDT on BNB Smart Chain (BEP20, 18 decimals — unlike ETH/TRON).
USDT_BSC_CONTRACT = "0x55d398326f99059fF775485246999027B3197955"
BSC_TOKEN_CONTRACTS = {"USDT": USDT_BSC_CONTRACT}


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


def parse_ltc_incoming(txs, address):
    """[(txid, amount_ltc, block_height|None)] -- litecoinspace.org
    returns the same Esplora-shaped payload as mempool.space."""
    return parse_btc_incoming(txs, address)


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


def parse_tron_native_incoming(payload, address):
    """[(txid, amount_trx, None)] incoming native TRX transfers.

    TronGrid's account-transactions feed carries TransferContract
    entries (amount in sun, 6 decimals); `to_address` may be base58
    or hex. Outgoing transfers from the monitored address (sweeps)
    are excluded so they never credit as deposits.
    """
    address_hex = _tron_to_hex(address)
    out = []
    for tx in (payload or {}).get("data", []):
        contracts = (tx.get("raw_data") or {}).get("contract") or []
        if not contracts:
            continue
        contract = contracts[0]
        if contract.get("type") != "TransferContract":
            continue
        value = (contract.get("parameter") or {}).get("value") or {}
        if not _tron_same_address(value.get("to_address"), address, address_hex):
            continue
        if _tron_same_address(value.get("owner_address"), address, address_hex):
            continue
        results = tx.get("ret") or []
        if results and any(
            r.get("contractRet") not in (None, "SUCCESS") for r in results
        ):
            continue
        try:
            amount_raw = int(value.get("amount") or 0)
        except (TypeError, ValueError):
            continue
        if amount_raw <= 0:
            continue
        out.append(
            (
                tx.get("txID") or tx.get("transaction_id"),
                Decimal(amount_raw) / (Decimal(10) ** 6),
                None,
            )
        )
    return out


def _hash_of(obj) -> str:
    """Lowercased address hash from a Blockscout address object/string."""
    if isinstance(obj, dict):
        return str(obj.get("hash") or "").lower()
    return str(obj or "").lower()


def parse_eth_incoming(payload, address):
    """[(txid, amount_eth, block_number|None)] native transfers TO address."""
    addr = address.lower()
    out = []
    for tx in (payload or {}).get("items", []):
        if _hash_of(tx.get("to")) != addr:
            continue
        if tx.get("status") == "error":
            continue
        value = int(tx.get("value") or 0)
        if value <= 0:
            continue
        block = tx.get("block_number")
        out.append(
            (
                tx.get("hash"),
                Decimal(value) / Decimal(10**18),
                int(block) if block is not None else None,
            )
        )
    return out


def parse_erc20_incoming(payload, address, contract):
    """[(txid, amount, block_number|None)] ERC-20 transfers TO address.

    txid carries the log index when Blockscout provides it: one tx
    can contain two transfers to the same address, and the DB unique
    key is (txid, network).
    """
    addr = address.lower()
    contract = contract.lower()
    out = []
    for transfer in (payload or {}).get("items", []):
        token = transfer.get("token") or {}
        token_addr = str(
            token.get("address_hash") or token.get("address") or ""
        ).lower()
        if token_addr != contract:
            continue
        if _hash_of(transfer.get("to")) != addr:
            continue
        total = transfer.get("total") or {}
        value = total.get("value", transfer.get("value"))
        if value is None:
            continue
        decimals = int(total.get("decimals") or token.get("decimals") or 6)
        amount = Decimal(int(value)) / (Decimal(10) ** decimals)
        if amount <= 0:
            continue
        txid = (
            transfer.get("tx_hash")
            or transfer.get("transaction_hash")
            or transfer.get("hash")
        )
        log_index = transfer.get("log_index")
        if txid and log_index is not None:
            txid = f"{txid}:{log_index}"
        block = transfer.get("block_number")
        out.append((txid, amount, int(block) if block is not None else None))
    return out


# -- TON (GRAM) parsing -------------------------------------------------------


def _ton_target_hex(address):
    """Lowercase raw account-id hex for a TON address, or None."""
    parsed = wallet_hd.ton_address_to_raw(address)
    if parsed is None or parsed[0] != 0:
        return None
    return parsed[1].hex()


def _ton_same_address(candidate, target_hex) -> bool:
    if not isinstance(candidate, str) or not candidate:
        return False
    parsed = wallet_hd.ton_address_to_raw(candidate)
    return parsed is not None and parsed[0] == 0 and parsed[1].hex() == target_hex


def _ton_tx_hash_hex(tx) -> str | None:
    """Stable txid hex from a Toncenter v3 transaction hash field."""
    raw = tx.get("hash")
    if not isinstance(raw, str) or not raw:
        return None
    if re.fullmatch(r"[0-9a-fA-F]{64}", raw):
        return raw.lower()
    try:
        decoded = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except Exception:
        return raw
    return decoded.hex() if decoded else raw


def parse_ton_incoming(payload, address):
    """[(txid_hex, amount_gram, utime|None)] native transfers TO address.

    A deposit is a transaction on the monitored account whose inbound
    message destination is that account and carries a positive native
    value (nanograms). Aborted transactions do not credit -- with one
    exception: the first deposit to a fresh, still-uninitialized
    wallet. Toncenter marks it aborted (compute skipped, reason
    "no_state", account not deployed yet) yet credit_first still
    applies the credit, so the balance really grows; those count,
    for the amount in credit_ph. The third element is the transaction
    unix time (TON credits by age).
    """
    target = _ton_target_hex(address)
    if target is None:
        return []
    out = []
    for tx in (payload or {}).get("transactions", []):
        account = tx.get("account")
        if account and not _ton_same_address(account, target):
            continue
        description = tx.get("description") or {}
        msg = tx.get("in_msg") or {}
        if not _ton_same_address(msg.get("destination"), target):
            continue
        try:
            value = int(msg.get("value") or 0)
        except (TypeError, ValueError):
            continue
        if value <= 0:
            continue
        amount_nano = value
        if description.get("aborted"):
            # Fresh uninitialized account: Toncenter reports aborted
            # with compute skipped ("no_state"), but the credit phase
            # already applied (credit_first + credit_ph). That is a
            # real balance increase -- count the credited amount.
            # Any other aborted tx (e.g. failed compute on a deployed
            # contract, possibly bounced) never credits.
            credit_ph = description.get("credit_ph") or {}
            compute_ph = description.get("compute_ph") or {}
            try:
                credited = int(credit_ph.get("credit") or 0)
            except (TypeError, ValueError):
                credited = 0
            if not (
                description.get("credit_first") is True
                and compute_ph.get("skipped") is True
                and credited > 0
            ):
                continue
            amount_nano = credited
        utime = tx.get("utime") or tx.get("now")
        try:
            utime = int(utime) if utime is not None else None
        except (TypeError, ValueError):
            utime = None
        txid = _ton_tx_hash_hex(tx) or f"lt:{tx.get('lt')}"
        out.append((txid, Decimal(amount_nano) / Decimal(10**9), utime))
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
        # content_type=None: several chain APIs serve JSON bodies as
        # text/plain; aiohttp would otherwise reject them outright.
        return await response.json(content_type=None)


def _tron_headers():
    return {"TRON-PRO-API-KEY": TRONGRID_API_KEY} if TRONGRID_API_KEY else None


# Set by toncenter_key_ok() when Toncenter answers HTTP 401 for
# the configured key: the key is then dropped for this process
# and TON calls go out anonymously (1 RPS) instead of every
# call failing with 401. Restarting re-probes the key.
_ton_key_rejected = False


def _ton_headers():
    if TONCENTER_API_KEY and not _ton_key_rejected:
        return {"X-API-Key": TONCENTER_API_KEY}
    return None


def toncenter_key_fingerprint() -> str | None:
    """Masked view of the configured key: length + first/last 6.

    This is exactly what @tonapibot displays (e.g.
    ``d11a7f…2060cd``, 64 chars), so a startup log line lets the
    operator compare the key the bot actually loaded against
    the one the bot issued — a truncated/mistyped paste shows
    up immediately, while the full secret is never logged.
    """
    if not TONCENTER_API_KEY:
        return None
    key = TONCENTER_API_KEY
    return f"len={len(key)} {key[:6]}..{key[-6:]}"


async def toncenter_key_ok(session) -> bool:
    """True when no key is configured or Toncenter accepts it.

    A wrong/truncated/stale key fails every TON call with
    HTTP 401 ("API key does not exist"), which otherwise
    surfaces only as endless withdrawal retries — checked
    once at startup instead. On a definitive 401 the key is
    marked rejected (see _ton_key_rejected) so later calls
    fall back to the anonymous tier; transient failures
    (429/5xx/network) keep the key for the next calls.
    """
    global _ton_key_rejected
    if not TONCENTER_API_KEY:
        return True
    try:
        async with session.get(
            "https://toncenter.com/api/v3/masterchainInfo",
            headers={"X-API-Key": TONCENTER_API_KEY},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as response:
            if response.status == 200:
                return True
            if response.status == 401:
                _ton_key_rejected = True
            return False
    except Exception:
        return False


async def _get_text(session, url, *, headers=None):
    async with session.get(
        url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)
    ) as response:
        if response.status != 200:
            logger.debug(
                "deposit api %s -> HTTP %s", url.split("/")[2], response.status
            )
            return None
        return await response.text()


async def _get_int_text(session, url):
    """Plain-integer response body (e.g. Esplora tip-height endpoints,
    which return ``text/plain`` -- NOT JSON)."""
    text = await _get_text(session, url)
    if text is None:
        return None
    # Older/plain bodies may still arrive as a bare JSON number.
    if isinstance(text, (int, float)):
        return int(text)
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return None


async def _btc_tip_height(session):
    # mempool.space /blocks/tip/height returns text/plain, not JSON;
    # response.json() raises ContentTypeError on current aiohttp.
    return await _get_int_text(session, _BTC_TIP_URL)


async def _ltc_tip_height(session):
    return await _get_int_text(session, _LTC_TIP_URL)


async def _eth_head_number(session, network="ETH"):
    """Latest block number via JSON-RPC (eth_blockNumber).

    Tries the configured RPC URL first, then the built-in
    alternates (_log_rpc_urls): public endpoints intermittently
    answer 5xx/non-JSON, and a missing head stalls both credit
    confirmation counts and the RPC-log deposit fallback.
    """
    for rpc_url in _log_rpc_urls(network):
        try:
            async with session.post(
                rpc_url,
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "eth_blockNumber",
                    "params": [],
                },
                timeout=aiohttp.ClientTimeout(total=10),
            ) as response:
                if response.status != 200:
                    continue
                data = await response.json(content_type=None)
        except Exception:
            logger.debug("eth_blockNumber failed for %s", rpc_url, exc_info=True)
            continue
        try:
            return int(data["result"], 16)
        except (KeyError, TypeError, ValueError):
            continue
    return None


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
    info = await DExecute.credit_deposit_tx(deposit_tx_id)
    if info is None:
        return
    try:
        user = await DExecute.select_user_all_info(info.id_user)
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
        row_id = await DExecute.record_deposit_tx(
            txid, "BTC", "BTC", address, id_user, amount
        )
        if row_id is None or block_height is None or tip_height is None:
            continue
        if tip_height - block_height + 1 >= DEPOSIT_CONFIRMATIONS_BTC:
            await _credit_and_notify(row_id)


async def _process_ltc(session, id_user, address, tip_height):
    txs = await _get_json(session, _LTC_TXS_URL.format(address=address))
    for txid, amount, block_height in parse_ltc_incoming(txs, address):
        if not txid:
            continue
        row_id = await DExecute.record_deposit_tx(
            txid, "LTC", "LTC", address, id_user, amount
        )
        if row_id is None or block_height is None or tip_height is None:
            continue
        if tip_height - block_height + 1 >= DEPOSIT_CONFIRMATIONS_LTC:
            await _credit_and_notify(row_id)


async def _process_ton(session, id_user, address):
    payload = await _get_json(
        session, _TON_TXS_URL.format(address=address), headers=_ton_headers()
    )
    for txid, amount, utime in parse_ton_incoming(payload, address):
        if not txid:
            continue
        row_id = await DExecute.record_deposit_tx(
            txid, "TON", "GRAM", address, id_user, amount
        )
        if row_id is None or utime is None:
            continue
        if time.time() - utime >= DEPOSIT_MIN_AGE_TON_SECONDS:
            await _credit_and_notify(row_id)


async def _process_tron(session, id_user, address, head_number):
    """Credit USDT (TRC-20) and native TRX arriving at one Tron address."""

    async def credit_if_ready(txid, coin, amount):
        if not txid:
            return
        row_id = await DExecute.record_deposit_tx(
            txid, "TRON", coin, address, id_user, amount
        )
        if row_id is None or head_number is None:
            return
        block_number = await _tron_block_number(session, txid)
        if block_number is None:
            return  # not included in a block yet
        if head_number - block_number >= DEPOSIT_CONFIRMATIONS_TRON:
            await _credit_and_notify(row_id)

    payload = await _get_json(
        session,
        _TRON_TXS_URL.format(address=address) + "?only_confirmed=false&limit=50",
        headers=_tron_headers(),
    )
    for txid, amount, _block in parse_tron_incoming(payload, address):
        await credit_if_ready(txid, "USDT", amount)

    native_payload = await _get_json(
        session,
        _TRON_NATIVE_TXS_URL.format(address=address) + "?only_confirmed=false&limit=50",
        headers=_tron_headers(),
    )
    for txid, amount, _block in parse_tron_native_incoming(native_payload, address):
        await credit_if_ready(txid, "TRX", amount)


# -- RPC log fallback (Blockscout unavailable) -------------------------------
#
# Blockscout instances are separate indexers: BSC's can lag BscScan
# by a lot, 404 fresh addresses, or rate-limit this host. When the
# token-transfers fetch fails, fall back to eth_getLogs for the
# token contracts' Transfer events to the deposit address. A
# per-(network, contract, address) cursor advances over scanned
# blocks (in memory), so steady-state fallback cycles only fetch
# new ranges; the first scan covers a lookback window. Txids use
# the same "<hash>:<log_index>" shape as the Blockscout parser, so
# a transfer seen via both sources records identically.

_TRANSFER_TOPIC = (
    "0x"
    + keccak.new(digest_bits=256)
    .update(b"Transfer(address,address,uint256)")
    .hexdigest()
)
_LOG_CHUNK_BLOCKS = 2000
_LOG_MIN_CHUNK_BLOCKS = 250
_LOG_LOOKBACK_BLOCKS = {"ETH": 20000, "BSC": 60000}
_LOG_FIRST_SCAN_MAX_BLOCKS = 9000
_log_scan_cursors: dict = {}
_log_scan_lock = asyncio.Lock()


def _parse_transfer_logs(logs, coin, decimals, address):
    """[(coin, txid, amount, block)] from eth_getLogs Transfer entries."""
    addr = address.lower()
    out = []
    for log in logs or []:
        topics = log.get("topics") or []
        if len(topics) < 3 or str(topics[0]).lower() != _TRANSFER_TOPIC:
            continue
        if ("0x" + str(topics[2])[-40:].lower()) != addr:
            continue
        try:
            value = int(log.get("data") or "0x0", 16)
            block = int(log.get("blockNumber") or "0x0", 16)
            log_index = int(log.get("logIndex") or "0x0", 16)
        except (TypeError, ValueError):
            continue
        amount = Decimal(value) / (Decimal(10) ** decimals)
        txid = log.get("transactionHash") or ""
        if amount <= 0 or not txid:
            continue
        out.append((coin, f"{txid}:{log_index}", amount, block))
    return out


# Built-in log-scan endpoints tried after the configured RPC URL:
# free public endpoints differ in eth_getLogs limits, so the scan
# moves on to the next one when a chunk is rejected.
_LOG_FALLBACK_RPC_URLS = {
    "ETH": ("https://eth.llamarpc.com", "https://ethereum-rpc.publicnode.com"),
    "BSC": ("https://bsc-dataseed.binance.org", "https://binance.llamarpc.com"),
}


def _log_rpc_urls(network):
    """Configured RPC URL first, then built-in alternates, deduped."""
    primary = BSC_RPC_URL if network == "BSC" else ETH_RPC_URL
    urls = []
    for url in (primary, *_LOG_FALLBACK_RPC_URLS.get(network, ())):
        url = (url or "").strip()
        if url and url not in urls:
            urls.append(url)
    return urls


async def _eth_get_logs_once(session, rpc_url, contract, address, from_block, to_block):
    """One eth_getLogs attempt; (logs|None, error-details-for-the-log)."""
    params = [
        {
            "address": contract,
            "fromBlock": hex(from_block),
            "toBlock": hex(to_block),
            "topics": [
                _TRANSFER_TOPIC,
                None,
                "0x" + address.lower()[2:].rjust(64, "0"),
            ],
        }
    ]
    try:
        async with session.post(
            rpc_url,
            json={"jsonrpc": "2.0", "id": 1, "method": "eth_getLogs", "params": params},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as response:
            if response.status != 200:
                return None, f"HTTP {response.status} from {rpc_url}"
            data = await response.json()
    except Exception as exc:  # noqa: BLE001 - reported in the warning below
        return None, f"{rpc_url}: {exc!r:.200}"
    if not isinstance(data, dict) or not isinstance(data.get("result"), list):
        return (
            None,
            f"RPC error from {rpc_url}: {str(data.get('error') if isinstance(data, dict) else data)[:200]}",
        )
    return data["result"], ""


async def _eth_get_logs(session, network, contract, address, from_block, to_block):
    """(logs|None, combined-error) for a range, trying each endpoint in turn.

    The error aggregates every endpoint's own failure (the primary
    endpoint's matters most; a dead last-resort endpoint must not
    mask it in the operator log).
    """
    errors = []
    for rpc_url in _log_rpc_urls(network):
        logs, error = await _eth_get_logs_once(
            session, rpc_url, contract, address, from_block, to_block
        )
        if logs is not None:
            return logs, ""
        errors.append(error[:160])
    return None, " | ".join(errors)[:500] or "no RPC endpoints configured"


async def _token_items_via_logs(session, network, coin, contract, address, head_number):
    """Recent transfers of one token via RPC logs; None if any scan fails."""
    decimals = WITHDRAW_DECIMALS.get((coin, network))
    if decimals is None or head_number is None:
        return None
    key = (network, contract.lower(), address.lower())
    items = []
    # Serialize scans across addresses: parallel initial lookback
    # scans (dozens of chunk requests each) trip free-endpoint
    # rate limits, which then reject every chunk.
    async with _log_scan_lock:
        cursor = _log_scan_cursors.get(key)
        if cursor is None:
            # First scan after startup/outage: stay within a recent
            # window behind head -- several public endpoints refuse
            # eth_getLogs ranges starting too far behind the tip.
            lookback = min(
                _LOG_LOOKBACK_BLOCKS.get(network, 20000),
                _LOG_FIRST_SCAN_MAX_BLOCKS,
            )
            start = max(0, head_number - lookback + 1)
        else:
            start = cursor + 1
        block = start
        chunk = _LOG_CHUNK_BLOCKS
        while block <= head_number:
            end = min(head_number, block + chunk - 1)
            logs, error = await _eth_get_logs(
                session, network, contract, address, block, end
            )
            if logs is None:
                # Public endpoints cap eth_getLogs ranges (and the
                # cap varies): halve the range and retry the same
                # block instead of abandoning the whole scan.
                if chunk > _LOG_MIN_CHUNK_BLOCKS:
                    chunk = max(_LOG_MIN_CHUNK_BLOCKS, chunk // 2)
                    continue
                logger.warning(
                    "eth_getLogs failed for %s %s blocks %s-%s: %s",
                    network,
                    address,
                    block,
                    end,
                    error,
                )
                return None
            items.extend(_parse_transfer_logs(logs, coin, decimals, address))
            block = end + 1
        _log_scan_cursors[key] = head_number
    return items


async def _token_items_or_none(session, network, contracts, address, head_number):
    """RPC-log items for every contract, or None if any scan fails."""
    if head_number is None:
        return None
    items = []
    for coin, contract in contracts.items():
        got = await _token_items_via_logs(
            session, network, coin, contract, address, head_number
        )
        if got is None:
            return None
        items.extend(got)
    return items


async def _record_token_items(items, network, id_user, address, head_number, required):
    for coin, txid, amount, block in items:
        if not txid:
            continue
        row_id = await DExecute.record_deposit_tx(
            txid, network, coin, address, id_user, amount
        )
        if (
            row_id is not None
            and block is not None
            and head_number is not None
            and head_number - block >= required
        ):
            await _credit_and_notify(row_id)


async def _process_eth(session, id_user, address, head_number):
    """Native ETH + USDT(ERC-20) transfers to one Ethereum address."""
    base = f"{_ETH_BLOCKSCOUT_URL}/addresses/{address}"
    native = await _get_json(session, base + "/transactions?page_size=50")
    for txid, amount, block in parse_eth_incoming(native, address):
        if not txid:
            continue
        row_id = await DExecute.record_deposit_tx(
            txid, "ETH", "ETH", address, id_user, amount
        )
        if (
            row_id is not None
            and block is not None
            and head_number is not None
            and head_number - block >= DEPOSIT_CONFIRMATIONS_ETH
        ):
            await _credit_and_notify(row_id)
    transfers = await _get_json(
        session, base + "/token-transfers?page_size=50&type=ERC-20"
    )
    if transfers is None:
        # Blockscout unavailable: fall back to RPC Transfer logs.
        items = await _token_items_or_none(
            session, "ETH", ETH_TOKEN_CONTRACTS, address, head_number
        )
        if items is None:
            logger.warning(
                "ETH token deposit fetch failed for %s (Blockscout API); "
                "retrying next cycle",
                address,
            )
            return
    else:
        items = [
            (coin, txid, amount, block)
            for coin, contract in ETH_TOKEN_CONTRACTS.items()
            for txid, amount, block in parse_erc20_incoming(
                transfers, address, contract
            )
        ]
    await _record_token_items(
        items, "ETH", id_user, address, head_number, DEPOSIT_CONFIRMATIONS_ETH
    )


async def _process_bsc(session, id_user, address, head_number):
    """USDT (BEP20) transfers to one BNB Smart Chain address.

    Blockscout BSC serves the same /api/v2 token-transfers schema
    as Ethereum Blockscout, so the ERC-20 parser (which reads the
    token decimals from the payload — 18 for BSC USDT) is reused.
    """
    base = f"{_BSC_BLOCKSCOUT_URL}/addresses/{address}"
    transfers = await _get_json(
        session, base + "/token-transfers?page_size=50&type=ERC-20"
    )
    if transfers is None:
        # Blockscout BSC is a separate indexer from BscScan and can
        # lag, rate-limit, or 404 fresh addresses (non-200 -> None):
        # fall back to recent RPC Transfer logs on the BSC endpoint.
        # Either source answering on a later cycle picks the
        # transfer up and credits it.
        items = await _token_items_or_none(
            session, "BSC", BSC_TOKEN_CONTRACTS, address, head_number
        )
        if items is None:
            logger.warning(
                "BSC deposit fetch failed for %s (Blockscout API); "
                "retrying next cycle",
                address,
            )
            return
    else:
        items = [
            (coin, txid, amount, block)
            for coin, contract in BSC_TOKEN_CONTRACTS.items()
            for txid, amount, block in parse_erc20_incoming(
                transfers, address, contract
            )
        ]
    await _record_token_items(
        items, "BSC", id_user, address, head_number, DEPOSIT_CONFIRMATIONS_BSC
    )


async def _cycle(session):
    rows = await DExecute.select_all_deposit_addresses()
    if not rows:
        return
    # One check per unique (network, address): ETH-coin and
    # USDT-on-ETH rows share a single Ethereum address per user.
    unique = {}
    for id_user, _coin, network, address in rows:
        unique.setdefault((network, address), id_user)
    tip_height = ltc_tip = tron_head = eth_head = bsc_head = None
    networks = {network for network, _addr in unique}
    if "BTC" in networks:
        tip_height = await _btc_tip_height(session)
    if "LTC" in networks:
        ltc_tip = await _ltc_tip_height(session)
    if "TRON" in networks:
        tron_head = await _tron_head_number(session)
    if "ETH" in networks:
        eth_head = await _eth_head_number(session, "ETH")
    if "BSC" in networks:
        bsc_head = await _eth_head_number(session, "BSC")
        if bsc_head is None:
            logger.warning(
                "BSC head unavailable via all RPC endpoints; "
                "BSC deposits will not credit until one recovers"
            )

    semaphore = asyncio.Semaphore(_CONCURRENCY)

    async def process(network, address, id_user):
        async with semaphore:
            try:
                if network == "BTC":
                    await _process_btc(session, id_user, address, tip_height)
                elif network == "LTC":
                    await _process_ltc(session, id_user, address, ltc_tip)
                elif network == "TON":
                    await _process_ton(session, id_user, address)
                elif network == "TRON":
                    await _process_tron(session, id_user, address, tron_head)
                elif network == "ETH":
                    await _process_eth(session, id_user, address, eth_head)
                elif network == "BSC":
                    await _process_bsc(session, id_user, address, bsc_head)
            except Exception:
                logger.debug(
                    "deposit processing failed for %s %s",
                    network,
                    address,
                    exc_info=True,
                )

    await asyncio.gather(
        *(process(network, address, uid) for (network, address), uid in unique.items())
    )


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
