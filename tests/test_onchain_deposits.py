"""On-chain deposits: HD derivation vectors, address allocation,
exactly-once crediting, chain API payload parsers.
"""

import os
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from src.database.dbase import DExecute
from src.processing import data_processing as datapro
from src.system import deposit_monitor as monitor
from src.system import wallet_hd
from tests.dbsupport import AsyncDbTestCase

TEST_MNEMONIC = (
    "abandon abandon abandon abandon abandon abandon abandon "
    "abandon abandon abandon abandon about"
)

# Cross-checked against bip-utils 2.14.1 (independent implementation)
# for the canonical test mnemonic above.
BTC_IDX0 = "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"
TRON_IDX0 = "TUEZSdKsoDHQMeZwihtdoBiN46zxhGWYdH"
ETH_IDX0 = "0x9858effd232b4033e47d90003d41ec34ecaeda94"


class WalletDerivationTests(unittest.TestCase):
    def test_btc_vector(self):
        seed = wallet_hd.seed_from_mnemonic(TEST_MNEMONIC)
        self.assertEqual(wallet_hd.btc_deposit_address(seed, 0), BTC_IDX0)
        addr1 = wallet_hd.btc_deposit_address(seed, 1)
        self.assertTrue(addr1.startswith("bc1q"))
        self.assertNotEqual(addr1, BTC_IDX0)
        self.assertEqual(addr1, wallet_hd.btc_deposit_address(seed, 1))

    def test_tron_vector(self):
        seed = wallet_hd.seed_from_mnemonic(TEST_MNEMONIC)
        self.assertEqual(wallet_hd.tron_deposit_address(seed, 0), TRON_IDX0)
        addr1 = wallet_hd.tron_deposit_address(seed, 1)
        self.assertTrue(addr1.startswith("T"))
        self.assertNotEqual(addr1, TRON_IDX0)

    def test_invalid_mnemonic_rejected(self):
        with self.assertRaises(ValueError):
            wallet_hd.seed_from_mnemonic("only three words")

    def test_wallet_dispatch_and_unknown_coin(self):
        wallet = wallet_hd.HdWallet(TEST_MNEMONIC)
        self.assertEqual(wallet.address("BTC", "BTC", 0), BTC_IDX0)
        self.assertEqual(wallet.address("USDT", "TRON", 0), TRON_IDX0)
        self.assertEqual(wallet.address("ETH", "ETH", 0), ETH_IDX0)
        self.assertEqual(wallet.address("USDT", "ETH", 0), ETH_IDX0)
        saved = wallet_hd._wallet
        wallet_hd._wallet = wallet
        try:
            self.assertEqual(
                datapro.processing_deposit_networks("USDT"), ("TRON", "ETH")
            )
        finally:
            wallet_hd._wallet = saved
        with self.assertRaises(ValueError):
            wallet.address("DOGE", "DOGE", 0)
        with self.assertRaises(ValueError):
            wallet.address("BTC", "ETH", 0)

    def test_no_seed_means_no_wallet(self):
        saved = wallet_hd._wallet
        wallet_hd._wallet = None
        try:
            self.assertIsNone(wallet_hd.get_wallet())
            self.assertFalse(datapro.processing_onchain_deposits_enabled())
        finally:
            wallet_hd._wallet = saved


class DepositFlowTests(AsyncDbTestCase):
    def setUp(self):
        self._saved_wallet = wallet_hd._wallet
        wallet_hd._wallet = wallet_hd.HdWallet(TEST_MNEMONIC)
        self.addCleanup(setattr, wallet_hd, "_wallet", self._saved_wallet)

    async def test_address_allocation_is_per_user_and_stable(self):
        btc42 = await datapro.processing_get_deposit_address(42, "BTC")
        self.assertEqual(btc42, BTC_IDX0)  # first BTC index
        self.assertEqual(await datapro.processing_get_deposit_address(42, "BTC"), btc42)
        tron42 = await datapro.processing_get_deposit_address(42, "USDT", "TRON")
        self.assertEqual(tron42, TRON_IDX0)  # first TRON index (separate chain)
        # USDT without a network is ambiguous now -> None (picker shown).
        self.assertIsNone(await datapro.processing_get_deposit_address(42, "USDT"))
        # ETH coin and USDT-on-ETH share the user's Ethereum address.
        eth42 = await datapro.processing_get_deposit_address(42, "ETH")
        usdt_eth42 = await datapro.processing_get_deposit_address(42, "USDT", "ETH")
        self.assertEqual(eth42, ETH_IDX0)
        self.assertEqual(usdt_eth42, ETH_IDX0)
        btc43 = await datapro.processing_get_deposit_address(43, "BTC")
        self.assertNotEqual(btc43, btc42)
        self.assertTrue(btc43.startswith("bc1q"))
        # Unsupported coin -> None (handler falls back to manual deposit).
        self.assertIsNone(await datapro.processing_get_deposit_address(42, "DOGE"))

    async def test_credit_exactly_once(self):
        await datapro.processing_get_deposit_address(42, "BTC")
        row_id = await datapro.processing_record_deposit_tx(
            "deadbeef" * 8, "BTC", "BTC", BTC_IDX0, 42, Decimal("0.5")
        )
        self.assertIsNotNone(row_id)
        # Re-recording the same txid returns the same row (no duplicate).
        again = await datapro.processing_record_deposit_tx(
            "deadbeef" * 8, "BTC", "BTC", BTC_IDX0, 42, Decimal("0.5")
        )
        self.assertEqual(again, row_id)

        info = await datapro.processing_credit_deposit_tx(row_id)
        self.assertIsNotNone(info)
        self.assertEqual(info.amount, Decimal("0.5"))
        self.assertEqual(info.coin, "BTC")
        balance = await DExecute.select_one_balance_user(42, "BTC")
        self.assertEqual(Decimal(str(balance)), Decimal("0.5"))

        # Second credit attempt is a no-op: balance must not double.
        self.assertIsNone(await datapro.processing_credit_deposit_tx(row_id))
        balance = await DExecute.select_one_balance_user(42, "BTC")
        self.assertEqual(Decimal(str(balance)), Decimal("0.5"))

    async def test_disabled_wallet_returns_none(self):
        wallet_hd._wallet = None
        self.assertIsNone(await datapro.processing_get_deposit_address(42, "BTC"))


class ParserTests(unittest.TestCase):
    def test_parse_btc_incoming(self):
        txs = [
            {
                "txid": "a" * 64,
                "status": {"confirmed": True, "block_height": 800000},
                "vout": [
                    {"scriptpubkey_address": BTC_IDX0, "value": 30000},
                    {"scriptpubkey_address": "bc1qother", "value": 1000},
                    {"scriptpubkey_address": BTC_IDX0, "value": 250000},
                ],
            },
            {
                "txid": "b" * 64,
                "status": {"confirmed": False},
                "vout": [{"scriptpubkey_address": BTC_IDX0, "value": 5000}],
            },
            {
                "txid": "c" * 64,
                "status": {"confirmed": True, "block_height": 800001},
                "vout": [{"scriptpubkey_address": "bc1qother", "value": 7000}],
            },
        ]
        got = monitor.parse_btc_incoming(txs, BTC_IDX0)
        self.assertEqual(
            got,
            [
                ("a" * 64, Decimal("0.0028"), 800000),
                ("b" * 64, Decimal("0.00005"), None),
            ],
        )

    def test_parse_tron_incoming(self):
        usdt = {
            "address": monitor.USDT_TRON_CONTRACT,
            "symbol": "USDT",
            "decimals": 6,
        }
        payload = {
            "data": [
                {
                    "txID": "tx1",
                    "token_info": usdt,
                    "to": TRON_IDX0,
                    "from": "TSomeoneElse",
                    "value": "1500000",
                },
                {
                    "txID": "tx2",
                    "token_info": {"address": "T095EA7b...", "decimals": 6},
                    "to": TRON_IDX0,
                    "value": "999000000",
                },
                {
                    "txID": "tx3",
                    "token_info": usdt,
                    "to": "TSomeoneElse",
                    "value": "2000000",
                },
            ]
        }
        got = monitor.parse_tron_incoming(payload, TRON_IDX0)
        self.assertEqual(got, [("tx1", Decimal("1.5"), None)])

    def test_tron_to_hex_roundtrip(self):
        hex_addr = monitor._tron_to_hex(TRON_IDX0)
        self.assertEqual(len(hex_addr), 42)
        self.assertTrue(hex_addr.startswith("41"))
        self.assertIsNone(monitor._tron_to_hex("not-an-address"))


class EthParserTests(unittest.TestCase):
    def test_parse_eth_incoming(self):
        payload = {
            "items": [
                {
                    "hash": "0xaaa",
                    "value": "1500000000000000000",
                    "to": {"hash": ETH_IDX0},
                    "from": {"hash": "0xSender"},
                    "block_number": 900,
                    "status": "ok",
                },
                {
                    "hash": "0xbbb",
                    "value": "999",
                    "to": {"hash": ETH_IDX0},
                    "block_number": None,
                    "status": "ok",
                },
                {
                    "hash": "0xccc",
                    "value": "1000",
                    "to": {"hash": "0xSomeoneElse"},
                    "block_number": 901,
                    "status": "ok",
                },
                {
                    "hash": "0xddd",
                    "value": "1000",
                    "to": {"hash": ETH_IDX0},
                    "block_number": 902,
                    "status": "error",
                },
            ]
        }
        got = monitor.parse_eth_incoming(payload, ETH_IDX0.upper().replace("0X", "0x"))
        self.assertEqual(
            got,
            [
                ("0xaaa", Decimal("1.5"), 900),
                ("0xbbb", Decimal("0.000000000000000999"), None),
            ],
        )

    def test_parse_erc20_incoming(self):
        payload = {
            "items": [
                {
                    "tx_hash": "0xeee",
                    "log_index": 3,
                    "total": {"value": "2500000", "decimals": "6"},
                    "token": {"address_hash": monitor.USDT_ETH_CONTRACT},
                    "to": {"hash": ETH_IDX0},
                    "block_number": 950,
                },
                {
                    "tx_hash": "0xfff",
                    "total": {"value": "777000000", "decimals": "18"},
                    "token": {"address_hash": "0xOtherToken"},
                    "to": {"hash": ETH_IDX0},
                    "block_number": 951,
                },
                {
                    "tx_hash": "0x111",
                    "total": {"value": "1000000", "decimals": "6"},
                    "token": {"address_hash": monitor.USDT_ETH_CONTRACT},
                    "to": {"hash": "0xSomeoneElse"},
                    "block_number": 952,
                },
            ]
        }
        got = monitor.parse_erc20_incoming(payload, ETH_IDX0, monitor.USDT_ETH_CONTRACT)
        self.assertEqual(got, [("0xeee:3", Decimal("2.5"), 950)])


class EthMonitorTests(AsyncDbTestCase):
    async def test_process_eth_credits_native_and_erc20(self):
        from types import SimpleNamespace
        from unittest import mock as umock

        wallet_hd._wallet = wallet_hd.HdWallet(TEST_MNEMONIC)
        addr = await datapro.processing_get_deposit_address(42, "ETH")
        self.assertEqual(addr, ETH_IDX0)

        native_payload = {
            "items": [
                {
                    "hash": "0xaaa",
                    "value": "1500000000000000000",
                    "to": {"hash": ETH_IDX0},
                    "block_number": 900,
                    "status": "ok",
                }
            ]
        }
        erc20_payload = {
            "items": [
                {
                    "tx_hash": "0xeee",
                    "log_index": 1,
                    "total": {"value": "2500000", "decimals": "6"},
                    "token": {"address_hash": monitor.USDT_ETH_CONTRACT},
                    "to": {"hash": ETH_IDX0},
                    "block_number": 950,
                }
            ]
        }

        async def fake_get_json(session, url, headers=None):
            if "token-transfers" in url:
                return erc20_payload
            return native_payload

        fake_bot = SimpleNamespace(send_message=umock.AsyncMock())
        with (
            umock.patch.object(monitor, "_get_json", fake_get_json),
            umock.patch.object(monitor, "bot", fake_bot),
        ):
            await monitor._process_eth(None, 42, ETH_IDX0, 1000)

        eth_balance = await DExecute.select_one_balance_user(42, "ETH")
        usdt_balance = await DExecute.select_one_balance_user(42, "USDT")
        self.assertEqual(Decimal(str(eth_balance)), Decimal("1.5"))
        self.assertEqual(Decimal(str(usdt_balance)), Decimal("2.5"))
        # User notified about both credits.
        self.assertEqual(fake_bot.send_message.await_count, 2)


if __name__ == "__main__":
    unittest.main()
