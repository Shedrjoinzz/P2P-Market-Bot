"""Sweep worker: consolidate deposit-address balances into the main wallet.

Each cycle: (1) discover deposit addresses holding at least the
per-coin minimum that can also pay their own network fee, open a
sweep row for each; (2) broadcast pending sweeps from the source
(the user's own derived key) to the main wallet (BIP44 account 2);
(3) track confirmations. USDT sweeps run before native sweeps from
the same Ethereum address so the ETH is still there to pay gas.
GRAM is the exception: TON deposits sweep straight to the HOT
wallet (account 1) instead of the main one, because withdrawals
are paid from there — the payout float stocks itself.
USDT on BSC follows the same rule (sweeps to the BSC hot
wallet) and, because BSC gas is negligible, uses the far
lower SWEEP_MIN_USDT_BSC minimum instead of SWEEP_MIN_USDT.

Failures are row-terminal only: funds stay at the source address and
the next discovery cycle retries once conditions allow (e.g. the
operator sent TRX dust to a Tron address that had none for fees).
"""

import asyncio
import base64
import logging
import time
from datetime import date
from decimal import Decimal

import aiohttp
from aiogram.exceptions import TelegramAPIError

from loader import bot
from src.database.dbase import DExecute
from src.settings.config import (
    ADMIN_IDS,
    BSC_RPC_URL,
    ETH_RPC_URL,
    SWEEP_GAS_TOPUP_BNB,
    SWEEP_GAS_TOPUP_ETH,
    SWEEP_MIN_BTC,
    SWEEP_MIN_ETH,
    SWEEP_MIN_GRAM,
    SWEEP_MIN_LTC,
    SWEEP_MIN_TRX,
    SWEEP_MIN_USDC,
    SWEEP_MIN_USDT,
    SWEEP_MIN_USDT_BSC,
    SWEEP_MIN_XAUT,
    WITHDRAW_DECIMALS,
)
from src.system import chain_signing, wallet_hd
from src.system.deposit_monitor import (
    BSC_TOKEN_CONTRACTS,
    ETH_TOKEN_CONTRACTS,
    USDT_TRON_CONTRACT,
    _get_json,
    _log_rpc_urls,
    _ton_headers,
    _tron_headers,
)
from src.system.hot_balances import HOT_NATIVE_COIN, get_ton_balance
from src.system.message_system import _messages
from src.system.withdrawal_worker import (
    _TRON_FEE_LIMIT_SUN,
    _TRON_MIN_TRX_SUN,
    _UTXO_API_BASE,
    ChainApiError,
    _outcome,
    _post_json,
    _rpc,
    _ton_hash_matches,
    _ton_seqno_and_balance,
)

logger = logging.getLogger(__name__)

_ETH_TRANSFER_GAS = 21000


async def _rpc_read(session, network, method, params):
    """Read-only JSON-RPC trying the configured endpoint, then alternates.

    Public endpoints intermittently answer 5xx/non-JSON;
    discovery reads (balances, gas price) can safely rotate
    across endpoints, unlike signed broadcasts. Raises the
    last endpoint's error when every attempt fails.
    """
    last_exc = None
    for rpc_url in _log_rpc_urls(network):
        try:
            return await _rpc(session, method, params, rpc_url)
        except Exception as exc:  # noqa: BLE001 - try the next endpoint
            last_exc = exc
    raise last_exc or ChainApiError("no RPC endpoints configured")


# Last gas-refill attempt per (network, source address): discovery
# runs every cycle and a refill tx needs a few seconds to land, so
# the cooldown keeps repeated cycles/manual presses from sending
# the same dust over and over while it is still in flight.
_gas_topup_attempted_at: dict = {}
_GAS_TOPUP_COOLDOWN_SECONDS = 180


def _gas_topup_due(network, address) -> bool:
    key = (network, address.lower())
    last = _gas_topup_attempted_at.get(key)
    if last is not None and time.time() - last < _GAS_TOPUP_COOLDOWN_SECONDS:
        return False
    _gas_topup_attempted_at[key] = time.time()
    return True


async def _send_native(session, wallet, network, to_address, amount_wei):
    """Send native coin from the network's hot wallet; returns txid.

    Reads rotate across endpoints (_rpc_read); the signed broadcast
    itself goes to the configured endpoint only, like other sweeps.
    """
    coin = "USDT" if network == "BSC" else "ETH"
    priv = wallet.hot_privkey(network)
    source = wallet.hot_address(coin, network)
    rpc_url = BSC_RPC_URL if network == "BSC" else None
    nonce = int(
        await _rpc_read(
            session, network, "eth_getTransactionCount", [source, "pending"]
        ),
        16,
    )
    gas_price = int(await _rpc_read(session, network, "eth_gasPrice", []), 16)
    if gas_price <= 0:
        raise ChainApiError("gas price unavailable")
    chain_id = int(await _rpc_read(session, network, "eth_chainId", []), 16) or (
        56 if network == "BSC" else 1
    )
    raw, txid = chain_signing.build_eth_tx(
        priv, nonce, gas_price, 21000, to_address, amount_wei, b"", chain_id
    )
    sent = await _rpc(session, "eth_sendRawTransaction", ["0x" + raw.hex()], rpc_url)
    return sent or txid


async def _refill_source_gas(session, wallet, network, source_address, amount):
    """Top up a gas-less sweep source from the hot wallet; True if sent.

    ``amount`` is a Decimal in the native coin (BNB/ETH). The hot
    wallet must cover the top-up plus its own transfer fee; when it
    cannot, a WARNING tells the operator to fund the HOT wallet
    (one place) instead of chasing individual deposit addresses.
    """
    if not _gas_topup_due(network, source_address):
        return False
    native = HOT_NATIVE_COIN[network]
    coin = "USDT" if network == "BSC" else "ETH"
    hot_address = wallet.hot_address(coin, network)
    amount_wei = int(amount * Decimal(10**18))
    try:
        hot_wei = int(
            await _rpc_read(
                session, network, "eth_getBalance", [hot_address, "latest"]
            ),
            16,
        )
        gas_price = int(await _rpc_read(session, network, "eth_gasPrice", []), 16)
    except Exception as exc:
        logger.warning(
            "gas refill check failed for %s %s: %r", network, source_address, exc
        )
        return False
    if hot_wei < amount_wei + 21000 * gas_price:
        logger.warning(
            "%s sweep skipped for %s: source has no %s for gas and hot "
            "wallet %s cannot refill it (hot balance %s %s) — send a "
            "little %s to the hot wallet",
            network,
            source_address,
            native,
            hot_address,
            Decimal(hot_wei) / Decimal(10**18),
            native,
            native,
        )
        return False
    try:
        txid = await _send_native(session, wallet, network, source_address, amount_wei)
    except Exception as exc:
        logger.warning(
            "gas refill from hot wallet failed for %s %s: %r",
            network,
            source_address,
            exc,
        )
        return False
    logger.info(
        "gas refill sent: %s %s from hot %s to %s (tx %s); " "sweep runs next cycle",
        amount,
        native,
        hot_address,
        source_address,
        txid,
    )
    return True


# GRAM source reserve: covers the network fee (and deploy rent
# when the personal wallet is still uninitialized).
_TON_SWEEP_RESERVE = Decimal("0.05")
_TON_SWEEP_RESERVE_NANO = 50_000_000


# -- pure balance parsers (unit-tested) -----------------------------------------


def _tron_token_balance(account: dict, contract: str) -> int:
    """Raw TRC-20 balance from a TronGrid account payload."""
    for entry in account.get("trc20", []):
        if contract in entry:
            return int(entry[contract])
    return 0


def _tron_usdt_balance(account: dict) -> int:
    """Raw USDT (6dp) balance from a TronGrid account payload."""
    return _tron_token_balance(account, USDT_TRON_CONTRACT)


def _ton_sweep_amount(balance) -> Decimal | None:
    """GRAM sweepable above the fee/deploy reserve, or None.

    None when the balance is unknown or the sweepable part is
    below SWEEP_MIN_GRAM.
    """
    if balance is None:
        return None
    amount = balance - _TON_SWEEP_RESERVE
    return amount if amount >= SWEEP_MIN_GRAM else None


def _btc_utxo_total(utxos: list) -> int:
    return sum(int(u["value"]) for u in utxos)


# -- discovery --------------------------------------------------------------------


async def _utxo_candidate(session, wallet, row, network, min_amount):
    _, _, _, address, idx = row
    base = _UTXO_API_BASE[network]
    total_sat = min_amount * 10**8
    utxos = await _get_json(session, f"{base}/address/{address}/utxo")
    if utxos is None or _btc_utxo_total(utxos) < total_sat:
        return None
    return (
        network,
        network,
        address,
        idx,
        row[0],
        Decimal(_btc_utxo_total(utxos)) / Decimal(10**8),
        wallet.main_address(network, network),
    )


async def _btc_candidate(session, wallet, row):
    return await _utxo_candidate(session, wallet, row, "BTC", SWEEP_MIN_BTC)


async def _ltc_candidate(session, wallet, row):
    return await _utxo_candidate(session, wallet, row, "LTC", SWEEP_MIN_LTC)


async def _tron_candidates(session, wallet, row):
    """(USDT candidate, native TRX candidate) for one Tron address.

    The TRX sweep is queued after token sweeps (see discovery) so the
    fee currency is still there when USDT moves; its amount leaves
    the TRX fee reserve in place.
    """
    _, _, _, address, idx = row
    account = await _get_json(
        session,
        f"https://api.trongrid.io/v1/accounts/{address}",
        headers=_tron_headers(),
    )
    if account is None:
        return None, None
    balance_sun = int(account.get("balance") or 0)
    usdt_candidate = None
    trx_candidate = None
    if balance_sun >= _TRON_MIN_TRX_SUN:
        raw = _tron_usdt_balance(account)
        if Decimal(raw) >= SWEEP_MIN_USDT * 10**6:
            usdt_candidate = (
                "USDT",
                "TRON",
                address,
                idx,
                row[0],
                Decimal(raw) / Decimal(10**6),
                wallet.main_address("USDT", "TRON"),
            )
    sweepable_sun = balance_sun - _TRON_MIN_TRX_SUN
    if Decimal(sweepable_sun) >= SWEEP_MIN_TRX * 10**6:
        trx_candidate = (
            "TRX",
            "TRON",
            address,
            idx,
            row[0],
            Decimal(sweepable_sun) / Decimal(10**6),
            wallet.main_address("TRX", "TRON"),
        )
    return usdt_candidate, trx_candidate


_SWEEP_MIN_ETH_TOKENS = {
    "USDT": SWEEP_MIN_USDT,
    "USDC": SWEEP_MIN_USDC,
    "XAUT": SWEEP_MIN_XAUT,
}


async def _eth_candidates(session, wallet, row):
    """(ERC-20 token candidates, ETH candidate) for one Ethereum address.

    All registered ETH tokens use 6 decimals (USDT/USDC/XAUT).
    """
    _, _, _, address, idx = row
    balance_hex = await _rpc_read(session, "ETH", "eth_getBalance", [address, "latest"])
    eth_balance = int(balance_hex, 16)
    token_candidates = []
    eth_candidate = None
    qualifying = []
    for coin, contract in ETH_TOKEN_CONTRACTS.items():
        raw_hex = await _rpc_read(
            session,
            "ETH",
            "eth_call",
            [
                {
                    "to": contract,
                    "data": "0x70a08231" + address[2:].lower().rjust(64, "0"),
                },
                "latest",
            ],
        )
        raw = int(raw_hex, 16)
        if Decimal(raw) / Decimal(10**6) >= _SWEEP_MIN_ETH_TOKENS[coin]:
            qualifying.append((coin, raw))
    if eth_balance > 0:
        # Token sweeps need ETH left for gas; checked again at broadcast.
        for coin, raw in qualifying:
            token_candidates.append(
                (
                    coin,
                    "ETH",
                    address,
                    idx,
                    row[0],
                    Decimal(raw) / Decimal(10**6),
                    wallet.main_address(coin, "ETH"),
                )
            )
    elif qualifying:
        # Tokens sit at a gas-less source: refill dust from the hot
        # wallet now; the sweep runs on a later cycle once it lands.
        await _refill_source_gas(session, wallet, "ETH", address, SWEEP_GAS_TOPUP_ETH)
    if Decimal(eth_balance) >= SWEEP_MIN_ETH * 10**18:
        eth_candidate = (
            "ETH",
            "ETH",
            address,
            idx,
            row[0],
            Decimal(eth_balance) / Decimal(10**18),
            wallet.main_address("ETH", "ETH"),
        )
    return token_candidates, eth_candidate


async def _bsc_candidate(session, wallet, row):
    """USDT/BSC candidate: balanceOf above the BSC sweep minimum.

    BSC shares the Ethereum derivation (same addresses/keys), so
    the source key is user_privkey("BSC", idx) — balances live on
    BSC. Like GRAM, the destination is the HOT wallet (account 1):
    USDT-BSC withdrawals are paid from there, so the payout float
    stocks itself. The source must also hold BNB for gas; without
    it the sweep would only fail at broadcast. Discovery then
    refills the source with dust from the hot wallet
    (_refill_source_gas) and skips this cycle — the sweep runs once
    the refill lands — instead of queueing a doomed row that fails
    (and notifies) again every cycle.
    """
    _, _, _, address, idx = row
    contract = BSC_TOKEN_CONTRACTS["USDT"]
    raw_hex = await _rpc_read(
        session,
        "BSC",
        "eth_call",
        [
            {
                "to": contract,
                "data": "0x70a08231" + address[2:].lower().rjust(64, "0"),
            },
            "latest",
        ],
    )
    decimals = WITHDRAW_DECIMALS[("USDT", "BSC")]
    amount = Decimal(int(raw_hex, 16)) / (Decimal(10) ** decimals)
    if amount <= 0:
        return None
    if amount < SWEEP_MIN_USDT_BSC:
        logger.info(
            "BSC sweep skipped for %s: %s USDT below sweep minimum %s",
            address,
            amount,
            SWEEP_MIN_USDT_BSC,
        )
        return None
    bnb_balance = int(
        await _rpc_read(session, "BSC", "eth_getBalance", [address, "latest"]),
        16,
    )
    gas_price = int(await _rpc_read(session, "BSC", "eth_gasPrice", []), 16)
    # A BEP-20 transfer uses ~50k gas; 100k at the current price is
    # a cheap discovery-time bound (broadcast re-estimates exactly).
    if gas_price <= 0 or bnb_balance < 100_000 * gas_price:
        # No gas at the source: the hot wallet refills it with dust
        # (outcome logged there); the sweep runs on a later cycle.
        await _refill_source_gas(session, wallet, "BSC", address, SWEEP_GAS_TOPUP_BNB)
        logger.debug(
            "BSC sweep deferred for %s: %s USDT, only %s BNB for gas",
            address,
            amount,
            Decimal(bnb_balance) / Decimal(10**18),
        )
        return None
    return (
        "USDT",
        "BSC",
        address,
        idx,
        row[0],
        amount,
        wallet.hot_address("USDT", "BSC"),
    )


async def _ton_candidate(session, wallet, row):
    """GRAM candidate: sweep to the HOT wallet, not the main one.

    Withdrawals are paid from the hot wallet, so GRAM deposits are
    consolidated straight there to keep the payout float stocked
    without operator intervention (unlike other chains, whose
    sweeps land on the main wallet). The source keeps a small
    reserve to pay its own network fee (and deploy rent when the
    personal wallet is still uninitialized).
    """
    _, _, _, address, idx = row
    balance = await get_ton_balance(session, address)
    amount = _ton_sweep_amount(balance)
    if amount is None:
        if balance is None:
            logger.warning(
                "GRAM sweep skipped for %s: balance could not be read", address
            )
        elif balance > 0:
            logger.info(
                "GRAM sweep skipped for %s: %s GRAM at source, sweepable "
                "%s below minimum %s (reserve %s)",
                address,
                balance,
                balance - _TON_SWEEP_RESERVE,
                SWEEP_MIN_GRAM,
                _TON_SWEEP_RESERVE,
            )
        return None
    return (
        "GRAM",
        "TON",
        address,
        idx,
        row[0],
        amount,
        wallet.hot_address("GRAM", "TON"),
    )


async def _discover_and_create(session, wallet):
    rows = await DExecute.select_deposit_addresses_for_sweep()
    seen = set()
    candidates = []
    native_candidates = []
    for row in rows:
        _id_user, _coin, network, address, _idx = row
        if (network, address) in seen:
            continue
        seen.add((network, address))
        try:
            if network == "BTC":
                cand = await _btc_candidate(session, wallet, row)
                if cand:
                    candidates.append(cand)
            elif network == "LTC":
                cand = await _ltc_candidate(session, wallet, row)
                if cand:
                    candidates.append(cand)
            elif network == "TRON":
                usdt_cand, trx_cand = await _tron_candidates(session, wallet, row)
                if usdt_cand:
                    candidates.append(usdt_cand)
                if trx_cand:
                    native_candidates.append(trx_cand)
            elif network == "ETH":
                token_cands, eth_cand = await _eth_candidates(session, wallet, row)
                candidates.extend(token_cands)
                if eth_cand:
                    native_candidates.append(eth_cand)
            elif network == "TON":
                cand = await _ton_candidate(session, wallet, row)
                if cand:
                    candidates.append(cand)
            elif network == "BSC":
                cand = await _bsc_candidate(session, wallet, row)
                if cand:
                    candidates.append(cand)
        except Exception as exc:
            logger.warning("sweep discovery failed for %s: %r", address, exc)
    queued = 0
    for cand in candidates + native_candidates:
        coin, network, address, idx, id_user, amount, dest = cand
        sweep_id = await DExecute.create_sweep(
            coin, network, address, idx, id_user, dest, amount
        )
        if sweep_id is not None:
            queued += 1
            logger.info(
                "sweep %s queued: %s %s from %s (user %s)",
                sweep_id,
                amount,
                coin,
                address,
                id_user,
            )
    logger.info(
        "sweep discovery done: %s addresses scanned, %s queued", len(seen), queued
    )
    return queued


# -- broadcasts ---------------------------------------------------------------------


async def _broadcast_utxo(session, wallet, s, network):
    base = _UTXO_API_BASE[network]
    priv = wallet.user_privkey(network, s.from_index)
    utxos = await _get_json(session, f"{base}/address/{s.from_address}/utxo")
    fees = await _get_json(session, f"{base}/v1/fees/recommended")
    if utxos is None or fees is None:
        raise chain_signing.InsufficientFunds(f"{network} UTXO API unavailable")
    rate = int(fees.get("fastestFee") or 10)
    built = chain_signing.build_btc_tx(
        priv, utxos, s.to_address, None, rate, spend_all=True, dest_network=network
    )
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
        return body.strip() or built["txid"]


async def _broadcast_btc(session, wallet, s):
    return await _broadcast_utxo(session, wallet, s, "BTC")


async def _broadcast_ltc(session, wallet, s):
    return await _broadcast_utxo(session, wallet, s, "LTC")


async def _broadcast_tron_native(session, wallet, s):
    """Sweep native TRX, leaving the fee reserve at the source."""
    priv = wallet.user_privkey("TRON", s.from_index)
    account = await _get_json(
        session,
        f"https://api.trongrid.io/v1/accounts/{s.from_address}",
        headers=_tron_headers(),
    )
    if account is None:
        raise chain_signing.InsufficientFunds("TronGrid account lookup failed")
    amount_sun = int(account.get("balance") or 0) - _TRON_MIN_TRX_SUN
    if amount_sun <= 0:
        raise chain_signing.InsufficientFunds("source TRX below fee reserve")
    created = await _post_json(
        session,
        "https://api.trongrid.io/wallet/createtransaction",
        {
            "owner_address": chain_signing.tron_hex_address(s.from_address),
            "to_address": chain_signing.tron_hex_address(s.to_address),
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


async def _broadcast_tron(session, wallet, s):
    priv = wallet.user_privkey("TRON", s.from_index)
    account = await _get_json(
        session,
        f"https://api.trongrid.io/v1/accounts/{s.from_address}",
        headers=_tron_headers(),
    )
    if account is None:
        raise chain_signing.InsufficientFunds("TronGrid account lookup failed")
    raw = _tron_usdt_balance(account)
    if raw <= 0:
        raise chain_signing.InsufficientFunds("source USDT balance is zero")
    if int(account.get("balance") or 0) < _TRON_MIN_TRX_SUN:
        raise chain_signing.InsufficientFunds("source TRX below fee reserve")
    trigger = await _post_json(
        session,
        "https://api.trongrid.io/wallet/triggertsmartcontract",
        {
            "owner_address": chain_signing.tron_hex_address(s.from_address),
            "contract_address": chain_signing.tron_hex_address(USDT_TRON_CONTRACT),
            "function_selector": "transfer(address,uint256)",
            "parameter": [
                {
                    "type": "address",
                    "value": chain_signing.tron_hex_address(s.to_address)[2:],
                },
                {"type": "uint256", "value": str(raw)},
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


async def _broadcast_eth(session, wallet, s):
    priv = wallet.user_privkey("ETH", s.from_index)
    source = s.from_address
    nonce = int(await _rpc(session, "eth_getTransactionCount", [source, "pending"]), 16)
    gas_price = int(await _rpc(session, "eth_gasPrice", []), 16)
    chain_id = int(await _rpc(session, "eth_chainId", []), 16) or 1
    eth_balance = int(await _rpc(session, "eth_getBalance", [source, "latest"]), 16)

    if s.coin == "ETH":
        value_wei = eth_balance - _ETH_TRANSFER_GAS * gas_price
        if value_wei <= 0:
            raise chain_signing.InsufficientFunds("ETH balance does not cover gas")
        raw, txid = chain_signing.build_eth_tx(
            priv,
            nonce,
            gas_price,
            _ETH_TRANSFER_GAS,
            s.to_address,
            value_wei,
            b"",
            chain_id,
        )
    else:  # ERC-20 token on Ethereum
        contract = ETH_TOKEN_CONTRACTS.get(s.coin)
        if contract is None:
            raise chain_signing.InsufficientFunds(
                f"no ERC-20 sweep path for {s.coin}/ETH"
            )
        balance_hex = await _rpc(
            session,
            "eth_call",
            [
                {
                    "to": contract,
                    "data": "0x70a08231" + source[2:].lower().rjust(64, "0"),
                },
                "latest",
            ],
        )
        amount_raw = int(balance_hex, 16)
        if amount_raw <= 0:
            raise chain_signing.InsufficientFunds(
                f"source {s.coin}-ETH balance is zero"
            )
        data = chain_signing.eth_transfer_data(s.to_address, amount_raw)
        try:
            gas_limit = int(
                await _rpc(
                    session,
                    "eth_estimateGas",
                    [
                        {
                            "from": source,
                            "to": contract,
                            "data": "0x" + data.hex(),
                        }
                    ],
                ),
                16,
            )
        except Exception:
            gas_limit = 80000
        if eth_balance < gas_limit * gas_price:
            raise chain_signing.InsufficientFunds("source ETH below gas reserve")
        raw, txid = chain_signing.build_eth_tx(
            priv, nonce, gas_price, gas_limit, contract, 0, data, chain_id
        )
    sent = await _rpc(session, "eth_sendRawTransaction", ["0x" + raw.hex()])
    return sent or txid


async def _broadcast_ton(session, wallet, s):
    """Sweep GRAM from a user deposit wallet to the hot wallet."""
    seqno, balance = await _ton_seqno_and_balance(session, s.from_address)
    if balance is None:
        # Anonymous-tier hiccup (HTTP 429): one retry after a pause.
        await asyncio.sleep(1.2)
        seqno, balance = await _ton_seqno_and_balance(session, s.from_address)
    if balance is None:
        raise ChainApiError("could not read TON source balance")
    amount_nano = int(s.amount * 10**9)
    if balance < amount_nano + _TON_SWEEP_RESERVE_NANO:
        amount_nano = balance - _TON_SWEEP_RESERVE_NANO
    if amount_nano <= 0:
        raise chain_signing.InsufficientFunds("source GRAM below fee reserve")
    priv = wallet.ton_user_privkey(s.from_index)
    boc, msg_hash = chain_signing.build_ton_wallet_transfer(
        priv,
        s.from_address,
        s.to_address,
        amount_nano,
        seqno,
        int(time.time()) + 300,
    )
    await _post_json(
        session,
        "https://toncenter.com/api/v2/sendBoc",
        {"boc": base64.b64encode(boc).decode()},
        headers=_ton_headers(),
    )
    return msg_hash


async def _broadcast_bsc(session, wallet, s):
    """Sweep a BEP20 token on BNB Smart Chain to the hot wallet."""
    priv = wallet.user_privkey("BSC", s.from_index)
    source = s.from_address
    nonce = int(
        await _rpc(
            session, "eth_getTransactionCount", [source, "pending"], BSC_RPC_URL
        ),
        16,
    )
    gas_price = int(await _rpc(session, "eth_gasPrice", [], BSC_RPC_URL), 16)
    chain_id = int(await _rpc(session, "eth_chainId", [], BSC_RPC_URL), 16) or 56
    bnb_balance = int(
        await _rpc(session, "eth_getBalance", [source, "latest"], BSC_RPC_URL), 16
    )
    contract = BSC_TOKEN_CONTRACTS.get(s.coin)
    if contract is None:
        raise chain_signing.InsufficientFunds(f"no ERC-20 sweep path for {s.coin}/BSC")
    balance_hex = await _rpc(
        session,
        "eth_call",
        [
            {
                "to": contract,
                "data": "0x70a08231" + source[2:].lower().rjust(64, "0"),
            },
            "latest",
        ],
        BSC_RPC_URL,
    )
    amount_raw = int(balance_hex, 16)
    if amount_raw <= 0:
        raise chain_signing.InsufficientFunds(f"source {s.coin}-BSC balance is zero")
    data = chain_signing.eth_transfer_data(s.to_address, amount_raw)
    try:
        gas_limit = int(
            await _rpc(
                session,
                "eth_estimateGas",
                [{"from": source, "to": contract, "data": "0x" + data.hex()}],
                BSC_RPC_URL,
            ),
            16,
        )
    except Exception:
        gas_limit = 80000
    if bnb_balance < gas_limit * gas_price:
        raise chain_signing.InsufficientFunds("source BNB below gas reserve")
    raw, txid = chain_signing.build_eth_tx(
        priv, nonce, gas_price, gas_limit, contract, 0, data, chain_id
    )
    sent = await _rpc(
        session, "eth_sendRawTransaction", ["0x" + raw.hex()], BSC_RPC_URL
    )
    return sent or txid


async def _broadcast(session, wallet, s):
    if (s.coin, s.network) == ("BTC", "BTC"):
        return await _broadcast_btc(session, wallet, s)
    if (s.coin, s.network) == ("LTC", "LTC"):
        return await _broadcast_ltc(session, wallet, s)
    if (s.coin, s.network) == ("USDT", "TRON"):
        return await _broadcast_tron(session, wallet, s)
    if (s.coin, s.network) == ("TRX", "TRON"):
        return await _broadcast_tron_native(session, wallet, s)
    if (s.coin, s.network) == ("GRAM", "TON"):
        return await _broadcast_ton(session, wallet, s)
    if (s.coin, s.network) == ("USDT", "BSC"):
        return await _broadcast_bsc(session, wallet, s)
    if s.network == "ETH" and s.coin in ("ETH", "USDT", "USDC", "XAUT"):
        return await _broadcast_eth(session, wallet, s)
    raise chain_signing.InsufficientFunds(f"no sweep path for {s.coin}/{s.network}")


# -- notifications ----------------------------------------------------------


async def _notify_admins(s, reason):
    for admin_id in ADMIN_IDS:
        try:
            user = await DExecute.select_user_all_info(admin_id)
            lang_code = user.lang_code if user is not None else "en"
            text = _messages["message"][lang_code]["sweep_failed"].format(
                coin=s.coin,
                network=s.network,
                address=s.from_address,
                reason=reason,
            )
            await bot.send_message(admin_id, text)
        except TelegramAPIError as exc:
            logger.debug(
                "Could not notify admin %s about sweep %s: %s", admin_id, s.id, exc
            )
        except Exception:
            logger.debug("Sweep admin notification failed", exc_info=True)


async def _fail_and_notify(s, reason):
    if await DExecute.fail_sweep(s.id):
        logger.error(
            "sweep %s failed (%s): %s %s from %s stays at source",
            s.id,
            reason,
            s.amount,
            s.coin,
            s.from_address,
        )
        await _notify_admins(s, reason)


# -- per-row processing ---------------------------------------------------------


async def _process_processing(session, wallet, s):
    """Broadcast one queued sweep; returns broadcast|failed|retry|already."""
    try:
        txid = await _broadcast(session, wallet, s)
    except chain_signing.InsufficientFunds as exc:
        await _fail_and_notify(s, f"insufficient source funds: {exc}")
        return "failed"
    except Exception as exc:
        if s.date < date.today():
            await _fail_and_notify(s, f"stuck unbroadcast: {exc!r}")
            return "failed"
        logger.warning("sweep %s broadcast failed (retry later): %r", s.id, exc)
        return "retry"
    if await DExecute.mark_sweep_broadcast(s.id, txid):
        logger.info("sweep %s broadcast: %s %s txid=%s", s.id, s.amount, s.coin, txid)
        return "broadcast"
    return "already"


async def _outcome_ton_sweep(session, s):
    """Track a GRAM sweep by message hash on the SOURCE account.

    (The withdrawal outcome helper tracks the hot account and
    records fees against withdrawal rows — neither applies here,
    so sweeps track their own source-funded transfer.)
    """
    data = await _get_json(
        session,
        "https://toncenter.com/api/v3/transactions"
        f"?account={s.from_address}&limit=20&sort=desc",
        headers=_ton_headers(),
    )
    txs = data.get("transactions") or [] if isinstance(data, dict) else []
    for tx in txs:
        msg = tx.get("in_msg") or {}
        if not _ton_hash_matches(msg.get("hash"), s.txid or ""):
            continue
        if (tx.get("description") or {}).get("aborted"):
            return "failed"
        return "completed"
    return "pending"


async def _process_broadcast(session, s):
    """Track one broadcast sweep; returns completed|failed|pending|already."""
    try:
        if (s.coin, s.network) == ("GRAM", "TON"):
            outcome = await _outcome_ton_sweep(session, s)
        else:
            outcome = await _outcome(session, s)
    except Exception as exc:
        logger.debug("sweep %s outcome check failed: %r", s.id, exc)
        return "pending"
    if outcome == "completed":
        if await DExecute.complete_sweep(s.id):
            logger.info(
                "sweep %s completed: %s %s -> %s",
                s.id,
                s.amount,
                s.coin,
                s.to_address,
            )
            return "completed"
        return "already"
    if outcome == "failed":
        await _fail_and_notify(s, "on-chain execution failed")
        return "failed"
    if (date.today() - s.date).days >= 2:
        await _fail_and_notify(s, "broadcast unconfirmed for 2+ days")
        return "failed"
    return "pending"


async def _cycle(session):
    """One discovery + processing pass; returns outcome counts.

    Keys: queued (new sweep rows created), broadcast (sent this
    cycle), completed (previously broadcast rows confirmed),
    failed (rows terminally failed this cycle). The admin panel's
    manual sweep reports them to the operator; the background
    loop just logs them.
    """
    wallet = wallet_hd.get_wallet()
    stats = {"queued": 0, "broadcast": 0, "completed": 0, "failed": 0}
    if wallet is None:
        return stats
    stats["queued"] = await _discover_and_create(session, wallet)
    pending = await DExecute.select_pending_sweeps()
    for s in pending:
        try:
            if s.status == "processing":
                outcome = await _process_processing(session, wallet, s)
            elif s.status == "broadcast":
                outcome = await _process_broadcast(session, s)
            else:
                continue
        except Exception:
            logger.error("sweep %s processing crashed", s.id, exc_info=True)
            continue
        if outcome in stats:
            stats[outcome] += 1
    logger.info("sweep cycle done: %s", stats)
    return stats


async def while_sweeps(enabled=True):
    """Background loop: consolidate deposit balances to hot/main.

    On/off and interval are resolved from bot_settings on
    every cycle (admin panel overrides), falling back to the
    env defaults; while disabled the loop re-checks at most
    once a minute so toggling on in the panel takes effect
    promptly without a restart.
    """
    logger.info(
        "Sweep worker started (interval %ss, re-resolved per cycle)",
        await DExecute.get_sweep_interval_seconds(),
    )
    session = aiohttp.ClientSession()
    try:
        while enabled:
            sweeps_on = await DExecute.get_sweeps_enabled()
            interval = await DExecute.get_sweep_interval_seconds()
            if sweeps_on:
                try:
                    await _cycle(session)
                except Exception:
                    logger.error("sweep worker cycle failed", exc_info=True)
            await asyncio.sleep(interval if sweeps_on else min(interval, 60))
    finally:
        await session.close()
