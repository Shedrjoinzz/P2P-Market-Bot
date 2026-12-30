"""Instant withdrawal worker: broadcast from the hot wallet, then confirm.

Lifecycle per withdrawal row (see withdrawals_repo):
  processing -> broadcast (txid) -> completed | failed (refunded)

Broadcasts happen here, not in the handler, so a slow/dead chain API
can never block (or half-complete) a user's request: the balance was
already debited atomically at creation; failures refund exactly once
through the repo's status-guarded fail path.

Failure policy:
- Insufficient hot-wallet funds -> fail+refund immediately (operator
  must fund the hot address; the user can retry afterwards).
- Chain API errors -> retry next cycles; a row still unbroadcast
  since before today is failed+refunded (stuck safety).
- Broadcast but unconfirmed for 2+ days -> failed+refunded
  (mempool-evicted / never-landed transaction).
- On-chain revert (Tron contractRet != SUCCESS, ETH receipt 0x0)
  -> failed+refunded.

Double-payout guard: the locally computed txid is persisted on the
row (status still ``processing``) *before* the signed transaction
is sent. A crash between send and the broadcast mark therefore
cannot re-send: the next cycle finds the txid and only tracks
confirmations for it.
"""

import asyncio
import base64
import json
import logging
import time
from datetime import date
from decimal import Decimal
from urllib.parse import quote

import aiohttp
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from loader import bot
from src.database.dbase import DExecute
from src.filters.filter import coin_price_in_fiat, fmt_money_2dp
from src.settings.config import (
    BSC_RPC_URL,
    DEPOSIT_CONFIRMATIONS_BTC,
    DEPOSIT_CONFIRMATIONS_ETH,
    DEPOSIT_CONFIRMATIONS_LTC,
    DEPOSIT_CONFIRMATIONS_TRON,
    ETH_RPC_URL,
    TRONGRID_API_KEY,
    WITHDRAW_DECIMALS,
)
from src.system import chain_signing, wallet_hd
from src.system.deposit_monitor import (
    BSC_TOKEN_CONTRACTS,
    ETH_TOKEN_CONTRACTS,
    USDT_TRON_CONTRACT,
    _btc_tip_height,
    _get_json,
    _ltc_tip_height,
    _ton_headers,
    _tron_block_number,
    _tron_head_number,
    _tron_headers,
)
from src.system.explorer_links import address_link, network_name, tx_url
from src.system.message_system import _messages

logger = logging.getLogger(__name__)

_POLL_SECONDS = 30
_TRON_FEE_LIMIT_SUN = 20_000_000  # 20 TRX max fee budget per transfer
_TRON_MIN_TRX_SUN = 15_000_000  # require at least this much TRX for fees


class ChainApiError(Exception):
    """Chain API unreachable/rejecting -- retryable until stuck timeout."""


class _TonUndeployed(Exception):
    """runGetMethod exit_code -13: the account has no code yet.

    Toncenter reports get-methods on an uninitialized account
    as exit_code -13 with a constant junk stack value (0x14c97)
    — the seqno is 0 and the first transfer deploys the wallet
    via state_init. Never read a number off such a payload.
    """


class BroadcastRejected(ChainApiError):
    """Chain API definitively rejected the request (HTTP 4xx).

    The signed payload was NOT accepted for broadcast, so a
    txid recorded pre-send must be cleared to allow a re-send
    on the next cycle instead of tracking a phantom tx.
    """


async def _post_json(session, url, payload, headers=None):
    async with session.post(
        url,
        json=payload,
        headers=headers,
        timeout=aiohttp.ClientTimeout(total=15),
    ) as response:
        body = await response.text()
        try:
            data = json.loads(body) if body else None
        except ValueError:
            data = None
        if response.status != 200:
            error_type = (
                BroadcastRejected if 400 <= response.status < 500 else ChainApiError
            )
            detail = data if data is not None else body[:200]
            raise error_type(f"POST {url} -> HTTP {response.status}: {detail}")
        if data is None:
            # Flaky public endpoints intermittently answer 200 with an
            # HTML/text error page; surface it as a chain API error
            # (with a snippet) instead of a raw JSONDecodeError.
            raise ChainApiError(
                f"POST {url} -> HTTP {response.status} non-JSON response: "
                f"{body[:200]!r}"
            )
        return data


async def _rpc(session, method, params, rpc_url=None):
    data = await _post_json(
        session,
        rpc_url or ETH_RPC_URL,
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )
    if not isinstance(data, dict) or data.get("error") or "result" not in data:
        raise ChainApiError(f"RPC {method} failed: {data}")
    # Some public endpoints answer a zero quantity as bare "0x",
    # which int(..., 16) rejects in every consumer downstream.
    return "0x0" if data["result"] == "0x" else data["result"]


# -- broadcasts ---------------------------------------------------------------


# Esplora-shaped UTXO chain APIs (BTC and LTC share the interface).
_UTXO_API_BASE = {
    "BTC": "https://mempool.space/api",
    "LTC": "https://litecoinspace.org/api",
}


async def _broadcast_utxo(session, wallet, w, network, on_prepared=None, on_fee=None):
    base = _UTXO_API_BASE[network]
    hot = wallet.hot_address(w.coin, network)
    priv = wallet.hot_privkey(network)
    utxos = await _get_json(session, f"{base}/address/{hot}/utxo")
    fees = await _get_json(session, f"{base}/v1/fees/recommended")
    if utxos is None or fees is None:
        raise ChainApiError(f"{network} UTXO API unavailable")
    rate = int(fees.get("fastestFee") or 10)
    amount_sat = int(w.amount * 10**8)
    built = chain_signing.build_btc_tx(
        priv, utxos, w.address, amount_sat, rate, dest_network=network
    )
    if on_prepared is not None:
        await on_prepared(built["txid"])
    async with session.post(
        f"{base}/tx",
        data=built["raw_hex"],
        headers={"Content-Type": "text/plain"},
        timeout=aiohttp.ClientTimeout(total=15),
    ) as response:
        body = await response.text()
        if response.status != 200:
            raise ChainApiError(
                f"{network} broadcast HTTP {response.status}: {body[:200]}"
            )
        sent_txid = body.strip() or built["txid"]
    if on_fee is not None:
        # Exact: the builder's fee for the transaction as sent.
        await on_fee(Decimal(built["fee_sat"]) / Decimal(10**8), network)
    return sent_txid


async def _broadcast_btc(session, wallet, w, on_prepared=None, on_fee=None):
    return await _broadcast_utxo(session, wallet, w, "BTC", on_prepared, on_fee)


async def _broadcast_ltc(session, wallet, w, on_prepared=None, on_fee=None):
    return await _broadcast_utxo(session, wallet, w, "LTC", on_prepared, on_fee)


async def _broadcast_tron(session, wallet, w, on_prepared=None, on_fee=None):
    # on_fee unused here: the actual Tron fee is only known from the
    # mined tx info, which _outcome_tron records.
    hot = wallet.hot_address("USDT", "TRON")
    priv = wallet.hot_privkey("TRON")
    account = await _get_json(
        session,
        f"https://api.trongrid.io/v1/accounts/{hot}",
        headers=_tron_headers(),
    )
    if account is None:
        raise ChainApiError("TronGrid account lookup failed")
    amount_raw = int(w.amount * 10 ** WITHDRAW_DECIMALS[("USDT", "TRON")])
    usdt_balance = 0
    for entry in account.get("trc20", []):
        if USDT_TRON_CONTRACT in entry:
            usdt_balance = int(entry[USDT_TRON_CONTRACT])
    if usdt_balance < amount_raw:
        raise chain_signing.InsufficientFunds(
            f"hot TRON USDT {usdt_balance} < {amount_raw}"
        )
    if int(account.get("balance") or 0) < _TRON_MIN_TRX_SUN:
        raise chain_signing.InsufficientFunds("hot TRON TRX below fee reserve")

    trigger = await _post_json(
        session,
        "https://api.trongrid.io/wallet/triggertsmartcontract",
        {
            "owner_address": chain_signing.tron_hex_address(hot),
            "contract_address": chain_signing.tron_hex_address(USDT_TRON_CONTRACT),
            "function_selector": "transfer(address,uint256)",
            "parameter": [
                {
                    "type": "address",
                    "value": chain_signing.tron_hex_address(w.address)[2:],
                },
                {"type": "uint256", "value": str(amount_raw)},
            ],
            "fee_limit": _TRON_FEE_LIMIT_SUN,
            "call_value": 0,
            "visible": False,
        },
        headers=_tron_headers(),
    )
    tx = trigger.get("transaction") or {}
    if not (trigger.get("result") or {}).get("result") or not tx.get("raw_data_hex"):
        raise ChainApiError(f"TronGrid trigger failed: {trigger.get('result')}")
    signature = chain_signing.tron_sign(priv, tx["raw_data_hex"])
    if on_prepared is not None:
        await on_prepared(tx["txID"])
    broadcast = await _post_json(
        session,
        "https://api.trongrid.io/wallet/broadcasttransaction",
        {
            "raw_data_hex": tx["raw_data_hex"],
            "txID": tx["txID"],
            "signature": [signature],
        },
        headers=_tron_headers(),
    )
    if not (broadcast.get("result") or {}).get("result"):
        raise ChainApiError(f"Tron broadcast rejected: {broadcast}")
    return tx["txID"]


async def _broadcast_tron_native(session, wallet, w, on_prepared=None, on_fee=None):
    # Native TRX transfer (same shape as the sweep worker's TRX
    # consolidation). on_fee unused: _outcome_tron records the mined
    # tx fee from TronGrid tx info, like the USDT-TRC20 path.
    hot = wallet.hot_address("TRX", "TRON")
    priv = wallet.hot_privkey("TRON")
    account = await _get_json(
        session,
        f"https://api.trongrid.io/v1/accounts/{hot}",
        headers=_tron_headers(),
    )
    if account is None:
        raise ChainApiError("TronGrid account lookup failed")
    amount_sun = int(w.amount * 10 ** WITHDRAW_DECIMALS[("TRX", "TRON")])
    if int(account.get("balance") or 0) < amount_sun + _TRON_MIN_TRX_SUN:
        raise chain_signing.InsufficientFunds("hot TRON TRX balance too low")
    created = await _post_json(
        session,
        "https://api.trongrid.io/wallet/createtransaction",
        {
            "owner_address": chain_signing.tron_hex_address(hot),
            "to_address": chain_signing.tron_hex_address(w.address),
            "amount": amount_sun,
            "visible": False,
        },
        headers=_tron_headers(),
    )
    tx = created.get("transaction") or {}
    if not tx.get("raw_data_hex"):
        raise ChainApiError(
            f"TronGrid createtransaction failed: {created.get('result')}"
        )
    signature = chain_signing.tron_sign(priv, tx["raw_data_hex"])
    if on_prepared is not None:
        await on_prepared(tx["txID"])
    broadcast = await _post_json(
        session,
        "https://api.trongrid.io/wallet/broadcasttransaction",
        {
            "raw_data_hex": tx["raw_data_hex"],
            "txID": tx["txID"],
            "signature": [signature],
        },
        headers=_tron_headers(),
    )
    if not (broadcast.get("result") or {}).get("result"):
        raise ChainApiError(f"Tron broadcast rejected: {broadcast}")
    return tx["txID"]


def _ton_account_info(payload):
    """Account dict from a Toncenter v3 /accounts payload.

    The v3 shape is ``{"accounts": [...]}``; list and bare-dict
    shapes are tolerated for robustness against API changes.
    """
    if isinstance(payload, dict):
        accounts = payload.get("accounts")
        if isinstance(accounts, list):
            return accounts[0] if accounts else None
        return payload
    if isinstance(payload, list):
        return payload[0] if payload else None
    return None


def _parse_ton_num_stack(stack):
    """First integer of a get-method stack (v3 objects or v2 pairs)."""
    if not isinstance(stack, list) or not stack:
        return None
    first = stack[0]
    value = None
    if isinstance(first, dict):
        value = first.get("value")
    elif isinstance(first, (list, tuple)) and len(first) >= 2:
        value = first[1]
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    text = str(value).strip()
    try:
        return int(text, 0)
    except ValueError:
        try:
            return int(text, 16)
        except ValueError:
            return None


async def _ton_balance_v2(session, hot):
    """Balance via Toncenter v2 getAddressBalance (fallback).

    Used when the v3 accounts lookup failed outright (typically
    HTTP 429 on the anonymous 1 RPS limit); returns nano or None.
    """
    data = await _get_json(
        session,
        f"https://toncenter.com/api/v2/getAddressBalance?address={quote(hot)}",
        headers=_ton_headers(),
    )
    try:
        return int(data["result"])
    except (TypeError, KeyError, ValueError):
        return None


async def _ton_seqno_v3(session, hot):
    payload = await _post_json(
        session,
        "https://toncenter.com/api/v3/runGetMethod",
        {"address": hot, "method": "seqno", "stack": []},
        headers=_ton_headers(),
    )
    if isinstance(payload, dict) and payload.get("exit_code") == -13:
        raise _TonUndeployed(hot)
    if not isinstance(payload, dict) or payload.get("exit_code") not in (0, None):
        raise ChainApiError(f"TON v3 seqno failed: {payload!r:.240}")
    seqno = _parse_ton_num_stack(payload.get("stack"))
    if seqno is None:
        raise ChainApiError(f"TON v3 seqno payload has no number: {payload!r:.240}")
    return seqno


async def _ton_seqno_and_balance(session, hot):
    """(seqno, balance_nano|None) of the V4R2 hot wallet.

    Status/balance come from Toncenter v3 accounts; an undeployed
    wallet is recognised there (seqno 0, deploy on first send)
    without executing get-methods — v2 runGetMethod cannot run on
    it and anonymous v2 access is rate-limited besides. Deployed
    wallets read seqno via the v3 runGetMethod, v2 as fallback;
    a runGetMethod exit_code of -13 (Toncenter's "not deployed")
    also means seqno 0. Failures of both endpoints surface in
    the raised ChainApiError. Balance is None only when the
    accounts lookup itself failed (e.g. HTTP 429); a valid
    response without the account means a zero balance.
    """
    info_payload = await _get_json(
        session,
        f"https://toncenter.com/api/v3/accounts?account={quote(hot)}",
        headers=_ton_headers(),
    )
    info = _ton_account_info(info_payload)
    status = info.get("status") if isinstance(info, dict) else None
    balance = None
    if isinstance(info, dict):
        try:
            balance = int(info.get("balance") or 0)
        except (TypeError, ValueError):
            balance = None
    elif info_payload is not None:
        # Valid accounts response without this account: the
        # balance is zero (None stays reserved for lookups
        # that failed outright, e.g. HTTP 429).
        balance = 0
    if balance is None and info_payload is None:
        balance = await _ton_balance_v2(session, hot)
    if status == "uninitialized":
        return 0, balance
    errors = []
    try:
        return await _ton_seqno_v3(session, hot), balance
    except _TonUndeployed:
        logger.warning(
            "TON hot wallet %s not deployed yet; seqno 0 (deploy on first send)",
            hot,
        )
        return 0, balance
    except Exception as exc:  # noqa: BLE001 - v2 fallback needs the reason
        errors.append(f"v3 runGetMethod: {exc}")
    data = None
    seqno = None
    try:
        data = await _get_json(
            session,
            "https://toncenter.com/api/v2/runGetMethod"
            f"?address={quote(hot)}&method=seqno",
            headers=_ton_headers(),
        )
        if isinstance(data, dict):
            result = data.get("result")
            if isinstance(result, dict):
                if result.get("exit_code") == -13:
                    logger.warning(
                        "TON hot wallet %s not deployed yet; seqno 0 (v2)",
                        hot,
                    )
                    return 0, balance
                if result.get("exit_code") in (0, None):
                    seqno = _parse_ton_num_stack(result.get("stack"))
                else:
                    errors.append(f"v2 exit_code={result.get('exit_code')}")
    except Exception as exc:  # noqa: BLE001 - reported in the ChainApiError below
        errors.append(f"v2 runGetMethod: {exc}")
    if seqno is None:
        raise ChainApiError(
            "could not read TON seqno ("
            + "; ".join(errors)
            + f"); v2 payload: {data!r:.240}"
        )
    return seqno, balance


async def _ton_never_sent(session, wallet, w) -> bool:
    """True when a recorded TON txid provably never executed.

    Conclusive case only: the hot wallet is still undeployed
    (seqno 0) — an executed send would have deployed it. Recovers
    rows whose pre-send txid was recorded but whose broadcast was
    rejected before the rejection-clearing existed (e.g. the v3
    sendBoc 405 incident).
    """
    if wallet is None or w.coin != "GRAM" or w.network != "TON":
        return False
    try:
        seqno, _balance = await _ton_seqno_and_balance(
            session, wallet.hot_address("GRAM", "TON")
        )
    except Exception:
        logger.debug(
            "withdrawal %s: TON never-sent check failed",
            getattr(w, "id", "?"),
            exc_info=True,
        )
        return False
    return seqno == 0


async def _broadcast_ton(session, wallet, w, on_prepared=None, on_fee=None):
    # Native GRAM from the V4R2 hot wallet (chain_signing builder).
    # on_fee unused: _outcome_ton records the mined tx fee from the
    # Toncenter tx info, like the other chains' outcome paths.
    hot = wallet.hot_address("GRAM", "TON")
    seed = wallet.ton_hot_privkey()
    seqno, balance = await _ton_seqno_and_balance(session, hot)
    amount_nano = int(w.amount * 10**9)
    if balance is None:
        # Accounts lookup failed (typically HTTP 429 without an
        # API key): sending blind risks liteserver rejections
        # against an unfunded wallet. One retry after a pause
        # (anonymous limit is 1 RPS), then give up this cycle.
        await asyncio.sleep(1.2)
        seqno, balance = await _ton_seqno_and_balance(session, hot)
    if balance is None:
        raise ChainApiError(
            "could not read TON hot wallet balance "
            "(set TONCENTER_API_KEY to avoid anonymous rate limits)"
        )
    logger.warning(
        "GRAM hot wallet %s: seqno=%s balance=%s nano (need >= %s)",
        hot,
        seqno,
        balance,
        amount_nano + 20_000_000,
    )
    if balance < amount_nano + 20_000_000:
        raise chain_signing.InsufficientFunds("hot TON balance too low")
    boc, msg_hash = chain_signing.build_ton_wallet_transfer(
        seed, hot, w.address, amount_nano, seqno, int(time.time()) + 300
    )
    if on_prepared is not None:
        await on_prepared(msg_hash)
    await _post_json(
        session,
        "https://toncenter.com/api/v2/sendBoc",
        {"boc": base64.b64encode(boc).decode()},
        headers=_ton_headers(),
    )
    return msg_hash


async def _broadcast_eth(session, wallet, w, on_prepared=None, on_fee=None):
    # Ethereum and BNB Smart Chain share the EVM signing path;
    # only the RPC endpoint, token contracts and fee coin differ.
    is_bsc = w.network == "BSC"
    rpc_url = BSC_RPC_URL if is_bsc else ETH_RPC_URL
    contracts = BSC_TOKEN_CONTRACTS if is_bsc else ETH_TOKEN_CONTRACTS
    fee_coin = "BNB" if is_bsc else "ETH"
    hot = wallet.hot_address(w.coin, w.network)
    priv = wallet.hot_privkey(w.network)
    nonce = int(
        await _rpc(session, "eth_getTransactionCount", [hot, "pending"], rpc_url),
        16,
    )
    gas_price = int(await _rpc(session, "eth_gasPrice", [], rpc_url), 16)
    chain_id = int(await _rpc(session, "eth_chainId", [], rpc_url), 16) or 1
    eth_balance = int(
        await _rpc(session, "eth_getBalance", [hot, "latest"], rpc_url), 16
    )

    if w.coin == "ETH":
        value_wei = int(w.amount * 10**18)
        gas_limit = 21000
        if eth_balance < value_wei + gas_limit * gas_price:
            raise chain_signing.InsufficientFunds("hot ETH balance too low")
        raw, txid = chain_signing.build_eth_tx(
            priv, nonce, gas_price, gas_limit, w.address, value_wei, b"", chain_id
        )
    else:  # ERC-20 token (contract resolved by coin + network)
        contract = contracts.get(w.coin)
        if contract is None:
            raise ChainApiError(f"no ERC-20 broadcast path for {w.coin}/{w.network}")
        amount_raw = int(w.amount * 10 ** WITHDRAW_DECIMALS.get((w.coin, w.network), 6))
        balance_hex = await _rpc(
            session,
            "eth_call",
            [
                {
                    "to": contract,
                    "data": "0x70a08231" + hot[2:].lower().rjust(64, "0"),
                },
                "latest",
            ],
            rpc_url,
        )
        if int(balance_hex, 16) < amount_raw:
            raise chain_signing.InsufficientFunds(
                f"hot {w.coin}-{w.network} balance too low"
            )
        data = chain_signing.eth_transfer_data(w.address, amount_raw)
        try:
            gas_limit = int(
                await _rpc(
                    session,
                    "eth_estimateGas",
                    [{"from": hot, "to": contract, "data": "0x" + data.hex()}],
                    rpc_url,
                ),
                16,
            )
        except ChainApiError:
            gas_limit = 80000
        if eth_balance < gas_limit * gas_price:
            raise chain_signing.InsufficientFunds(f"hot {fee_coin} below gas reserve")
        raw, txid = chain_signing.build_eth_tx(
            priv, nonce, gas_price, gas_limit, contract, 0, data, chain_id
        )
    if on_prepared is not None:
        await on_prepared(txid)
    sent = await _rpc(session, "eth_sendRawTransaction", ["0x" + raw.hex()], rpc_url)
    if on_fee is not None:
        # Broadcast-time estimate; _outcome_eth refines it from the
        # mined receipt (gasUsed x effectiveGasPrice).
        await on_fee(Decimal(gas_limit * gas_price) / Decimal(10**18), fee_coin)
    return sent or txid


async def _broadcast(session, wallet, w, on_prepared=None, on_fee=None):
    if (w.coin, w.network) == ("BTC", "BTC"):
        return await _broadcast_btc(session, wallet, w, on_prepared, on_fee)
    if (w.coin, w.network) == ("LTC", "LTC"):
        return await _broadcast_ltc(session, wallet, w, on_prepared, on_fee)
    if (w.coin, w.network) == ("USDT", "TRON"):
        return await _broadcast_tron(session, wallet, w, on_prepared, on_fee)
    if (w.coin, w.network) == ("TRX", "TRON"):
        return await _broadcast_tron_native(session, wallet, w, on_prepared, on_fee)
    if (w.coin, w.network) == ("GRAM", "TON"):
        return await _broadcast_ton(session, wallet, w, on_prepared, on_fee)
    if (w.coin, w.network) == ("USDT", "BSC"):
        return await _broadcast_eth(session, wallet, w, on_prepared, on_fee)
    if w.network == "ETH" and (w.coin == "ETH" or w.coin in ETH_TOKEN_CONTRACTS):
        return await _broadcast_eth(session, wallet, w, on_prepared, on_fee)
    raise ChainApiError(f"no broadcast path for {w.coin}/{w.network}")


async def _record_network_fee(w, amount, fee_coin):
    """Persist the measured chain fee (monitoring only).

    Best-effort by design: a DB hiccup here must never fail a payout
    that already reached the network.
    """
    try:
        await DExecute.set_withdrawal_network_fee(w.id, amount, fee_coin)
    except Exception:
        logger.warning(
            "could not record network fee for withdrawal %s", w.id, exc_info=True
        )


# -- confirmations -------------------------------------------------------------


async def _outcome_utxo(session, w, network, tip_height_coro, confirmations):
    base = _UTXO_API_BASE[network]
    tx = await _get_json(session, f"{base}/tx/{w.txid}")
    if tx is None:
        return "pending"  # API hiccup or evicted; stuck rule applies by date
    status = tx.get("status", {})
    if not status.get("confirmed"):
        return "pending"
    tip = await tip_height_coro(session)
    if tip is None:
        return "pending"
    return (
        "completed"
        if tip - int(status["block_height"]) + 1 >= confirmations
        else "pending"
    )


async def _outcome_btc(session, w):
    return await _outcome_utxo(
        session, w, "BTC", _btc_tip_height, DEPOSIT_CONFIRMATIONS_BTC
    )


async def _outcome_ltc(session, w):
    return await _outcome_utxo(
        session, w, "LTC", _ltc_tip_height, DEPOSIT_CONFIRMATIONS_LTC
    )


async def _outcome_tron(session, w):
    info = await _post_json(
        session,
        "https://api.trongrid.io/wallet/gettransactioninfobyid",
        {"value": w.txid},
        headers=_tron_headers(),
    )
    fee_raw = info.get("fee")
    if fee_raw is not None:
        try:
            await _record_network_fee(w, Decimal(int(fee_raw)) / Decimal(10**6), "TRX")
        except (TypeError, ValueError):
            pass
    ret = (info.get("ret") or [{}])[0].get("contractRet")
    if ret and ret != "SUCCESS":
        return "failed"
    block = info.get("blockNumber")
    if block is None:
        return "pending"
    head = await _tron_head_number(session)
    if head is None:
        return "pending"
    return "completed" if head - int(block) >= DEPOSIT_CONFIRMATIONS_TRON else "pending"


async def _outcome_eth(session, w, rpc_url=None, fee_coin="ETH"):
    receipt = await _rpc(session, "eth_getTransactionReceipt", [w.txid], rpc_url)
    if not receipt:
        return "pending"
    gas_used = receipt.get("gasUsed")
    gas_price = receipt.get("effectiveGasPrice") or receipt.get("gasPrice")
    if gas_used is not None and gas_price is not None:
        try:
            fee_wei = int(gas_used, 16) * int(gas_price, 16)
        except (TypeError, ValueError):
            fee_wei = 0
        if fee_wei:
            await _record_network_fee(w, Decimal(fee_wei) / Decimal(10**18), fee_coin)
    if receipt.get("status") == "0x0":
        return "failed"
    block = receipt.get("blockNumber")
    if block is None:
        return "pending"
    head_resp = await _rpc(session, "eth_blockNumber", [], rpc_url)
    head = int(head_resp, 16)
    return (
        "completed" if head - int(block, 16) >= DEPOSIT_CONFIRMATIONS_ETH else "pending"
    )


def _ton_hash_matches(candidate, expected_hex):
    if not candidate:
        return False
    text = str(candidate).strip()
    if text.lower() == expected_hex.lower():
        return True
    try:
        decoded = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except Exception:
        return False
    return decoded.hex() == expected_hex.lower()


async def _outcome_ton(session, w, wallet):
    """Track the external (V4R2) message by hash on the hot account:
    found + not aborted -> completed (fee from total_fees), aborted
    -> failed (contract rejected: seqno untouched, refund), absent
    -> still pending."""
    if wallet is None:
        return "pending"
    hot = wallet.hot_address("GRAM", "TON")
    data = await _get_json(
        session,
        f"https://toncenter.com/api/v3/transactions?account={hot}&limit=20&sort=desc",
        headers=_ton_headers(),
    )
    txs = data.get("transactions") or [] if isinstance(data, dict) else []
    for tx in txs:
        msg = tx.get("in_msg") or {}
        if not _ton_hash_matches(msg.get("hash"), w.txid or ""):
            continue
        if (tx.get("description") or {}).get("aborted"):
            return "failed"
        try:
            fee_nano = int(tx.get("total_fees") or 0)
        except (TypeError, ValueError):
            fee_nano = 0
        if fee_nano:
            await _record_network_fee(w, Decimal(fee_nano) / Decimal(10**9), "GRAM")
        return "completed"
    return "pending"


async def _outcome(session, w, wallet=None):
    if w.network == "BTC":
        return await _outcome_btc(session, w)
    if w.network == "LTC":
        return await _outcome_ltc(session, w)
    if w.network == "TRON":
        return await _outcome_tron(session, w)
    if w.network == "ETH":
        return await _outcome_eth(session, w)
    if w.network == "BSC":
        return await _outcome_eth(session, w, BSC_RPC_URL, "BNB")
    if w.network == "TON":
        return await _outcome_ton(session, w, wallet)
    return "pending"


# -- notifications ----------------------------------------------------------


async def _notify(w, key, url=None, **fmt):
    try:
        user = await DExecute.select_user_all_info(w.id_user)
        lang_code = user.lang_code if user is not None else "en"
        text = _messages["message"][lang_code][key].format(**fmt)
        markup = None
        if url:
            markup = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=_messages["button"][lang_code][
                                "open_transaction_button"
                            ],
                            url=url,
                        )
                    ]
                ]
            )
        await bot.send_message(w.id_user, text, reply_markup=markup)
    except TelegramAPIError as exc:
        logger.debug("Could not notify about withdrawal %s: %s", w.id, exc)
    except Exception:
        logger.debug("Withdrawal notification failed", exc_info=True)


async def _amount_fiat_phrase(w) -> str:
    """'15.59 GRAM (1,306.32 RUB)' in the user's local currency."""
    base = f"{_fmt_amount(w.amount)} {w.coin}"
    user = await DExecute.select_user_all_info(w.id_user)
    if user is None:
        return base
    currency = str(getattr(user, "currency", None) or "USD").upper()
    rates = {
        symbol: price
        for symbol, price in (await DExecute.select_all_crypto_rates() or [])
    }
    price = coin_price_in_fiat(w.coin, currency, rates)
    if price is None:
        return base
    return f"{base} ({fmt_money_2dp(Decimal(str(w.amount)) * price)} {currency})"


def _fmt_amount(amount):
    return format(amount.normalize(), "f")


async def _fail_and_notify(w, reason):
    info = await DExecute.fail_withdrawal(w.id)
    if info is None:
        return
    logger.error("withdrawal %s failed (%s); refunded user %s", w.id, reason, w.id_user)
    await _notify(
        w,
        "withdraw_failed",
        amount=_fmt_amount(w.amount),
        coin=w.coin,
        total=_fmt_amount(w.amount + w.fee),
    )


# -- per-row processing ---------------------------------------------------------


async def _process_processing(session, wallet, w):
    if w.txid:
        if await _ton_never_sent(session, wallet, w):
            # The recorded txid provably never executed (TON
            # wallet still undeployed): forget it and re-send
            # below instead of tracking a phantom transaction.
            logger.warning(
                "withdrawal %s: recorded txid was never broadcast "
                "(TON wallet still undeployed); clearing to re-send",
                w.id,
            )
            await DExecute.clear_withdrawal_txid(w.id)
        else:
            # A previous cycle persisted the txid but died before
            # the broadcast mark (crash between send and mark).
            # Re-sending could pay out twice -- only track this
            # transaction now.
            await DExecute.mark_withdrawal_broadcast(w.id, w.txid)
            await _process_broadcast(session, w, wallet)
            return

    async def _record_txid(txid):
        if not await DExecute.record_withdrawal_txid(w.id, txid):
            raise ChainApiError(f"withdrawal {w.id}: could not persist txid")

    async def _record_fee(amount, fee_coin):
        await _record_network_fee(w, amount, fee_coin)

    try:
        txid = await _broadcast(
            session, wallet, w, on_prepared=_record_txid, on_fee=_record_fee
        )
    except chain_signing.InsufficientFunds as exc:
        await _fail_and_notify(w, f"insufficient hot funds: {exc}")
        return
    except BroadcastRejected as exc:
        # Definitive HTTP 4xx: the payload was not accepted, so
        # the pre-send txid must not strand the row in tracking.
        await DExecute.clear_withdrawal_txid(w.id)
        if w.date < date.today():
            await _fail_and_notify(w, f"stuck unbroadcast: {exc!r}")
        else:
            logger.warning(
                "withdrawal %s broadcast rejected (retry later): %r", w.id, exc
            )
        return
    except Exception as exc:
        if w.date < date.today():
            await _fail_and_notify(w, f"stuck unbroadcast: {exc!r}")
        else:
            logger.warning(
                "withdrawal %s broadcast failed (retry later): %r", w.id, exc
            )
        return
    if await DExecute.mark_withdrawal_broadcast(w.id, txid):
        user = await DExecute.select_user_all_info(w.id_user)
        lang_code = user.lang_code if user is not None else "en"
        link = tx_url(w.network, txid)
        await _notify(
            w,
            "withdraw_broadcast",
            url=link,
            amount_fiat=await _amount_fiat_phrase(w),
            tx_url=link or "",
            address_link=address_link(w.network, w.address),
            network_name=network_name(w.network, lang_code),
        )


async def _process_broadcast(session, w, wallet=None):
    try:
        outcome = await _outcome(session, w, wallet)
    except Exception as exc:
        logger.debug("withdrawal %s outcome check failed: %r", w.id, exc)
        return
    if outcome == "completed":
        if await DExecute.complete_withdrawal(w.id):
            user = await DExecute.select_user_all_info(w.id_user)
            lang_code = user.lang_code if user is not None else "en"
            await _notify(
                w,
                "withdraw_completed",
                url=tx_url(w.network, getattr(w, "txid", None)),
                amount_fiat=await _amount_fiat_phrase(w),
                network_name=network_name(w.network, lang_code),
            )
    elif outcome == "failed":
        await _fail_and_notify(w, "on-chain execution failed")
    elif (date.today() - w.date).days >= 2:
        await _fail_and_notify(w, "broadcast unconfirmed for 2+ days")


async def _cycle(session):
    wallet = wallet_hd.get_wallet()
    if wallet is None:
        return
    pending = await DExecute.select_pending_withdrawals()
    for w in pending:
        try:
            if w.status == "processing":
                await _process_processing(session, wallet, w)
            elif w.status == "broadcast":
                await _process_broadcast(session, w, wallet)
        except Exception:
            logger.error("withdrawal %s processing crashed", w.id, exc_info=True)


async def while_withdrawals(enabled):
    """Background loop: broadcast payouts and track confirmations."""
    logger.info("Withdrawal worker started")
    session = aiohttp.ClientSession()
    try:
        while enabled:
            try:
                await _cycle(session)
            except Exception:
                logger.error("withdrawal worker cycle failed", exc_info=True)
            await asyncio.sleep(_POLL_SECONDS)
    finally:
        await session.close()
