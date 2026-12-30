"""Live balances of the hot wallets, for the admin Wallet section.

One hot wallet per network (BTC, LTC, TRON, ETH, TON). Reads are
best-effort display data: any chain/API failure yields None for
that wallet ("failed to load") instead of breaking the panel.
Pure parsers are unit-tested; fetchers reuse the deposit monitor's
session helpers and headers (including the anonymous Toncenter
fallback when the configured API key was rejected at startup).
"""

import asyncio
import logging
from decimal import Decimal
from urllib.parse import quote

from src.settings.config import BSC_RPC_URL, ETH_RPC_URL, WITHDRAW_DECIMALS
from src.system.deposit_monitor import (
    BSC_TOKEN_CONTRACTS,
    ETH_TOKEN_CONTRACTS,
    USDT_TRON_CONTRACT,
    _get_json,
    _ton_headers,
    _tron_headers,
)

logger = logging.getLogger(__name__)

HOT_NETWORKS = ("BTC", "LTC", "TRON", "ETH", "BSC", "TON")

# Coins each hot wallet pays out (display/join only).
HOT_NETWORK_COINS = {
    "BTC": ("BTC",),
    "LTC": ("LTC",),
    "TRON": ("USDT", "TRX"),
    "ETH": ("ETH", "USDT", "USDC", "XAUT"),
    "BSC": ("USDT",),
    "TON": ("GRAM",),
}

# Native coin a wallet's alert threshold is denominated in.
HOT_NATIVE_COIN = {
    "BTC": "BTC",
    "LTC": "LTC",
    "TRON": "TRX",
    "ETH": "ETH",
    "BSC": "BNB",
    "TON": "GRAM",
}

_UTXO_API_BASE = {
    "BTC": "https://mempool.space/api",
    "LTC": "https://litecoinspace.org/api",
}


# -- pure parsers (unit-tested) ----------------------------------------------


def _utxo_total_sat(utxos) -> int:
    """Sum of an Esplora-style UTXO list ("value" in satoshis)."""
    if not isinstance(utxos, list):
        return 0
    total = 0
    for utxo in utxos:
        try:
            total += int(utxo.get("value") or 0)
        except (AttributeError, TypeError, ValueError):
            continue
    return total


def _tron_balances(account) -> tuple[Decimal, Decimal]:
    """(TRX, USDT) from a TronGrid account payload (suns / 1e-6 USDT)."""
    if not isinstance(account, dict):
        return Decimal(0), Decimal(0)
    try:
        trx = Decimal(int(account.get("balance") or 0)) / Decimal(10**6)
    except (TypeError, ValueError):
        trx = Decimal(0)
    usdt = Decimal(0)
    for entry in account.get("trc20") or []:
        if isinstance(entry, dict) and USDT_TRON_CONTRACT in entry:
            try:
                usdt = Decimal(int(entry[USDT_TRON_CONTRACT])) / Decimal(10**6)
            except (TypeError, ValueError):
                pass
            break
    return trx, usdt


def _ton_balance_from_accounts(payload) -> Decimal | None:
    """GRAM balance from a Toncenter v3 /accounts payload.

    None means the lookup itself failed (payload is None); an
    empty accounts list is a genuine zero balance.
    """
    if payload is None:
        return None
    accounts = payload.get("accounts") if isinstance(payload, dict) else payload
    if not isinstance(accounts, list) or not accounts:
        return Decimal(0)
    try:
        return Decimal(int(accounts[0].get("balance") or 0)) / Decimal(10**9)
    except (AttributeError, TypeError, ValueError):
        return None


def _eth_balance_of_data(address: str) -> str:
    """eth_call calldata for ERC-20 balanceOf(address)."""
    return "0x70a08231" + address[2:].lower().rjust(64, "0")


# -- fetchers ------------------------------------------------------------------


async def _eth_rpc(session, method, params, rpc_url=None):
    async with session.post(
        rpc_url or ETH_RPC_URL,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
        timeout=15,
    ) as response:
        data = await response.json(content_type=None)
        if response.status != 200 or not isinstance(data, dict) or "result" not in data:
            raise ValueError(f"ETH RPC {method} failed: HTTP {response.status}")
        return data["result"]


async def get_ton_balance(session, address) -> Decimal | None:
    """GRAM balance of any TON address (v3 accounts, v2 fallback).

    None means the lookup failed outright; a valid response
    without the account is a genuine zero balance.
    """
    payload = await _get_json(
        session,
        f"https://toncenter.com/api/v3/accounts?account={quote(address)}",
        headers=_ton_headers(),
    )
    native = _ton_balance_from_accounts(payload)
    if native is not None:
        return native
    data = await _get_json(
        session,
        "https://toncenter.com/api/v2/getAddressBalance" f"?address={quote(address)}",
        headers=_ton_headers(),
    )
    try:
        return Decimal(int(data["result"])) / Decimal(10**9)
    except (TypeError, KeyError, ValueError):
        return None


async def get_hot_balance(session, wallet, network: str) -> dict | None:
    """Balance of one hot wallet, or None when it cannot be read.

    Returns {"network", "address", "native": Decimal,
    "native_coin": str, "extra": {coin: Decimal}} where "extra"
    holds the non-native assets the same wallet pays out
    (USDT on TRON/ETH-hot, ERC-20 tokens on ETH-hot).
    """
    try:
        address = wallet.hot_address(HOT_NETWORK_COINS[network][0], network)
    except Exception:
        logger.debug("hot address lookup failed for %s", network, exc_info=True)
        return None
    try:
        if network in _UTXO_API_BASE:
            utxos = await _get_json(
                session, f"{_UTXO_API_BASE[network]}/address/{address}/utxo"
            )
            if utxos is None:
                return None
            native = Decimal(_utxo_total_sat(utxos)) / Decimal(10**8)
            extra = {}
        elif network == "TRON":
            account = await _get_json(
                session,
                f"https://api.trongrid.io/v1/accounts/{address}",
                headers=_tron_headers(),
            )
            if account is None:
                return None
            native, usdt = _tron_balances(account)
            extra = {"USDT": usdt}
        elif network == "ETH":
            wei = int(
                await _eth_rpc(session, "eth_getBalance", [address, "latest"]), 16
            )
            native = Decimal(wei) / Decimal(10**18)
            extra = {}
            for coin, contract in ETH_TOKEN_CONTRACTS.items():
                raw = await _eth_rpc(
                    session,
                    "eth_call",
                    [{"to": contract, "data": _eth_balance_of_data(address)}, "latest"],
                )
                decimals = WITHDRAW_DECIMALS.get((coin, "ETH"), 6)
                extra[coin] = Decimal(int(raw, 16)) / Decimal(10**decimals)
        elif network == "BSC":
            wei = int(
                await _eth_rpc(
                    session, "eth_getBalance", [address, "latest"], BSC_RPC_URL
                ),
                16,
            )
            native = Decimal(wei) / Decimal(10**18)
            extra = {}
            for coin, contract in BSC_TOKEN_CONTRACTS.items():
                raw = await _eth_rpc(
                    session,
                    "eth_call",
                    [{"to": contract, "data": _eth_balance_of_data(address)}, "latest"],
                    BSC_RPC_URL,
                )
                decimals = WITHDRAW_DECIMALS.get((coin, "BSC"), 18)
                extra[coin] = Decimal(int(raw, 16)) / Decimal(10**decimals)
        elif network == "TON":
            native = await get_ton_balance(session, address)
            if native is None:
                return None
            extra = {}
        else:
            return None
    except Exception:
        logger.debug("hot balance read failed for %s", network, exc_info=True)
        return None
    return {
        "network": network,
        "address": address,
        "native": native,
        "native_coin": HOT_NATIVE_COIN[network],
        "extra": extra,
    }


async def get_all_hot_balances(session, wallet) -> dict:
    """{network: balance-dict|None} for every hot wallet, in parallel."""
    results = await asyncio.gather(
        *(get_hot_balance(session, wallet, network) for network in HOT_NETWORKS),
        return_exceptions=True,
    )
    balances = {}
    for network, result in zip(HOT_NETWORKS, results, strict=True):
        balances[network] = result if isinstance(result, dict) else None
    return balances
