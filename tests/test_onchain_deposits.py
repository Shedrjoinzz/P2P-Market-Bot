"""On-chain deposits: HD derivation vectors, address allocation,
exactly-once crediting, chain API payload parsers.
"""

import os
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from src.database.dbase import DExecute
from src.database.model import Models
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
# Cross-checked against bip-utils (BIP84 for LTC; BIP44 SLIP-0010
# Ed25519 + Wallet V4R2 encoder for GRAM) for the same mnemonic.
LTC_IDX0 = "ltc1qjmxnz78nmc8nq77wuxh25n2es7rzm5c2rkk4wh"
GRAM_IDX0 = "UQDxAUFadQXDd3EXGa3TLF_EF66gMc9h3_aZ0j0zXNoIYUCc"
GRAM_IDX0_RAW = "0:f101415a7505c377711719add32c5fc417aea031cf61dff699d23d335cda0861"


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

    def test_ltc_vector(self):
        seed = wallet_hd.seed_from_mnemonic(TEST_MNEMONIC)
        self.assertEqual(wallet_hd.ltc_deposit_address(seed, 0), LTC_IDX0)
        addr1 = wallet_hd.ltc_deposit_address(seed, 1)
        self.assertTrue(addr1.startswith("ltc1q"))
        self.assertNotEqual(addr1, LTC_IDX0)

    def test_gram_vector(self):
        seed = wallet_hd.seed_from_mnemonic(TEST_MNEMONIC)
        self.assertEqual(wallet_hd.ton_deposit_address(seed, 0), GRAM_IDX0)
        addr1 = wallet_hd.ton_deposit_address(seed, 1)
        self.assertTrue(addr1.startswith("UQ"))
        self.assertNotEqual(addr1, GRAM_IDX0)
        self.assertEqual(addr1, wallet_hd.ton_deposit_address(seed, 1))

    def test_slip10_official_vectors(self):
        # SLIP-0010 Ed25519 test vector 1 (seed 000102...0f).
        seed = bytes.fromhex("000102030405060708090a0b0c0d0e0f")
        master, _chain = wallet_hd._slip10_master(seed)
        self.assertEqual(
            master.hex(),
            "2b4be7f19ee27bbf30c667b642d5f4aa69fd169872f8fc3059c08ebae2eb19e7",
        )
        child = wallet_hd.derive_ton_privkey(seed, [0x80000000])
        self.assertEqual(
            child.hex(),
            "68e0fe46dfb67e368c75379acec591dad19df3cde26e63b93a8e704f1dade7a3",
        )
        self.assertEqual(
            wallet_hd.ed25519_pubkey(child).hex(),
            "8c8a13df77a28f3445213a0f432fde644acaa215fc72dcdf300d5efaa85d350c",
        )

    def test_ton_v4r2_rfc8032_vector(self):
        # RFC 8032 seed -> Wallet V4R2 address (independent vector via
        # the published V4R2 code hash/depth and wallet id).
        account_id = wallet_hd._ton_v4r2_account_id(
            wallet_hd.ed25519_pubkey(
                bytes.fromhex(
                    "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
                )
            )
        )
        self.assertEqual(
            wallet_hd.ton_user_friendly_address(account_id, 0, bounceable=True),
            "EQDNrJfJFisuFBrURjgosqcO_fh2K5foNWPzUr7PkC6Ipopv",
        )

    def test_ton_address_forms_roundtrip(self):
        parsed = wallet_hd.ton_address_to_raw(GRAM_IDX0)
        self.assertIsNotNone(parsed)
        workchain, account_id = parsed
        self.assertEqual(workchain, 0)
        self.assertEqual(f"0:{account_id.hex()}", GRAM_IDX0_RAW)
        bounceable = wallet_hd.ton_user_friendly_address(account_id, 0, bounceable=True)
        self.assertTrue(bounceable.startswith("EQ"))
        self.assertEqual(wallet_hd.ton_address_to_raw(bounceable), (0, account_id))
        self.assertIsNone(wallet_hd.ton_address_to_raw(GRAM_IDX0[:-1] + "A"))
        self.assertIsNone(wallet_hd.ton_address_to_raw("not-an-address"))

    def test_invalid_mnemonic_rejected(self):
        with self.assertRaises(ValueError):
            wallet_hd.seed_from_mnemonic("only three words")

    def test_wallet_dispatch_and_unknown_coin(self):
        wallet = wallet_hd.HdWallet(TEST_MNEMONIC)
        self.assertEqual(wallet.address("BTC", "BTC", 0), BTC_IDX0)
        self.assertEqual(wallet.address("USDT", "TRON", 0), TRON_IDX0)
        self.assertEqual(wallet.address("TRX", "TRON", 0), TRON_IDX0)
        self.assertEqual(wallet.address("ETH", "ETH", 0), ETH_IDX0)
        self.assertEqual(wallet.address("USDT", "ETH", 0), ETH_IDX0)
        # BSC shares the Ethereum derivation (same EVM address).
        self.assertEqual(wallet.address("USDT", "BSC", 0), ETH_IDX0)
        self.assertEqual(wallet.address("USDC", "ETH", 0), ETH_IDX0)
        self.assertEqual(wallet.address("XAUT", "ETH", 0), ETH_IDX0)
        self.assertEqual(wallet.address("LTC", "LTC", 0), LTC_IDX0)
        self.assertEqual(wallet.address("GRAM", "TON", 0), GRAM_IDX0)
        saved = wallet_hd._wallet
        wallet_hd._wallet = wallet
        try:
            self.assertEqual(
                wallet_hd.enabled_deposit_networks("USDT"), ("TRON", "ETH", "BSC")
            )
        finally:
            wallet_hd._wallet = saved
        with self.assertRaises(ValueError):
            wallet.address("DOGE", "DOGE", 0)
        with self.assertRaises(ValueError):
            wallet.address("BTC", "ETH", 0)
        with self.assertRaises(ValueError):
            wallet.address("TON", "TON", 0)  # network name is not a coin

    def test_no_seed_means_no_wallet(self):
        saved = wallet_hd._wallet
        wallet_hd._wallet = None
        try:
            self.assertIsNone(wallet_hd.get_wallet())
            self.assertFalse(wallet_hd.deposits_enabled())
        finally:
            wallet_hd._wallet = saved


class DepositFlowTests(AsyncDbTestCase):
    def setUp(self):
        self._saved_wallet = wallet_hd._wallet
        wallet_hd._wallet = wallet_hd.HdWallet(TEST_MNEMONIC)
        self.addCleanup(setattr, wallet_hd, "_wallet", self._saved_wallet)

    async def test_address_allocation_is_per_user_and_stable(self):
        btc42 = await DExecute.get_deposit_address(42, "BTC")
        self.assertEqual(btc42, BTC_IDX0)  # first BTC index
        self.assertEqual(await DExecute.get_deposit_address(42, "BTC"), btc42)
        tron42 = await DExecute.get_deposit_address(42, "USDT", "TRON")
        self.assertEqual(tron42, TRON_IDX0)  # first TRON index (separate chain)
        # TRX shares the user's Tron address with USDT-on-TRON.
        self.assertEqual(await DExecute.get_deposit_address(42, "TRX"), TRON_IDX0)
        # USDT without a network is ambiguous now -> None (picker shown).
        self.assertIsNone(await DExecute.get_deposit_address(42, "USDT"))
        # ETH coin and USDT-on-ETH share the user's Ethereum address.
        eth42 = await DExecute.get_deposit_address(42, "ETH")
        usdt_eth42 = await DExecute.get_deposit_address(42, "USDT", "ETH")
        self.assertEqual(eth42, ETH_IDX0)
        self.assertEqual(usdt_eth42, ETH_IDX0)
        # USDC/XAUT on Ethereum share the same address too.
        self.assertEqual(await DExecute.get_deposit_address(42, "USDC"), ETH_IDX0)
        self.assertEqual(await DExecute.get_deposit_address(42, "XAUT"), ETH_IDX0)
        # LTC and GRAM get their own per-chain indices.
        self.assertEqual(await DExecute.get_deposit_address(42, "LTC"), LTC_IDX0)
        self.assertEqual(await DExecute.get_deposit_address(42, "GRAM"), GRAM_IDX0)
        ltc43 = await DExecute.get_deposit_address(43, "LTC")
        self.assertNotEqual(ltc43, LTC_IDX0)
        self.assertTrue(ltc43.startswith("ltc1q"))
        gram43 = await DExecute.get_deposit_address(43, "GRAM")
        self.assertNotEqual(gram43, GRAM_IDX0)
        self.assertTrue(gram43.startswith("UQ"))
        btc43 = await DExecute.get_deposit_address(43, "BTC")
        self.assertNotEqual(btc43, btc42)
        self.assertTrue(btc43.startswith("bc1q"))
        # Unsupported coin -> None (handler falls back to manual deposit).
        self.assertIsNone(await DExecute.get_deposit_address(42, "DOGE"))

    async def test_bsc_address_allocated_after_eth(self):
        # Regression: BSC shares the ETH derivation, so allocating
        # from BSC's own (empty) index pool re-derived index 0 -- the
        # user's ETH address -- and the insert collided on the
        # address unique constraint every time, so the deposit
        # screen dead-ended on "contact support". BSC must draw
        # from the shared EVM pool and get its own address.
        eth42 = await DExecute.get_deposit_address(42, "ETH")
        self.assertEqual(eth42, ETH_IDX0)
        bsc42 = await DExecute.get_deposit_address(42, "USDT", "BSC")
        self.assertIsNotNone(bsc42)
        self.assertNotEqual(bsc42, eth42)
        wallet = wallet_hd.get_wallet()
        self.assertEqual(bsc42, wallet.address("USDT", "BSC", 1))
        # Stable on repeat taps; USDT-ETH still shares the ETH address.
        self.assertEqual(await DExecute.get_deposit_address(42, "USDT", "BSC"), bsc42)
        self.assertEqual(await DExecute.get_deposit_address(42, "USDT", "ETH"), eth42)

    async def test_bsc_address_allocated_before_eth(self):
        # Reverse order: BSC first takes the shared pool's index 0,
        # then the ETH coin gets the next one -- both non-None and
        # distinct, and USDT-ETH still reuses the ETH-coin address.
        bsc43 = await DExecute.get_deposit_address(43, "USDT", "BSC")
        self.assertEqual(bsc43, ETH_IDX0)  # same derivation, pool index 0
        eth43 = await DExecute.get_deposit_address(43, "ETH")
        self.assertIsNotNone(eth43)
        self.assertNotEqual(eth43, bsc43)
        self.assertEqual(await DExecute.get_deposit_address(43, "USDT", "ETH"), eth43)

    async def test_credit_exactly_once(self):
        await DExecute.get_deposit_address(42, "BTC")
        row_id = await DExecute.record_deposit_tx(
            "deadbeef" * 8, "BTC", "BTC", BTC_IDX0, 42, Decimal("0.5")
        )
        self.assertIsNotNone(row_id)
        # Re-recording the same txid returns the same row (no duplicate).
        again = await DExecute.record_deposit_tx(
            "deadbeef" * 8, "BTC", "BTC", BTC_IDX0, 42, Decimal("0.5")
        )
        self.assertEqual(again, row_id)

        info = await DExecute.credit_deposit_tx(row_id)
        self.assertIsNotNone(info)
        self.assertEqual(info.amount, Decimal("0.5"))
        self.assertEqual(info.coin, "BTC")
        balance = await DExecute.select_one_balance_user(42, "BTC")
        self.assertEqual(Decimal(str(balance)), Decimal("0.5"))

        # Second credit attempt is a no-op: balance must not double.
        self.assertIsNone(await DExecute.credit_deposit_tx(row_id))
        balance = await DExecute.select_one_balance_user(42, "BTC")
        self.assertEqual(Decimal(str(balance)), Decimal("0.5"))

    async def test_disabled_wallet_returns_none(self):
        wallet_hd._wallet = None
        self.assertIsNone(await DExecute.get_deposit_address(42, "BTC"))

    async def test_deposit_picker_lists_only_routed_coins(self):
        from src.handlers.keyboards.inline_keyboards import crypto_deposit

        for coin in ("TRX", "USDC", "BNB", "SOL", "DOGE"):
            await self._insert(
                Models.Listing, name=coin, date=date(2024, 1, 1), status=True
            )
        markup = await crypto_deposit("en")
        callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
        self.assertIn("deposit_TRX", callbacks)
        self.assertIn("deposit_USDC", callbacks)
        self.assertNotIn("deposit_BNB", callbacks)
        self.assertNotIn("deposit_SOL", callbacks)
        self.assertNotIn("deposit_DOGE", callbacks)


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

    def test_parse_tron_native_incoming(self):
        hex_addr = monitor._tron_to_hex(TRON_IDX0)

        def transfer(tx_id, owner, to, amount, ctype="TransferContract"):
            return {
                "txID": tx_id,
                "raw_data": {
                    "contract": [
                        {
                            "type": ctype,
                            "parameter": {
                                "value": {
                                    "owner_address": owner,
                                    "to_address": to,
                                    "amount": amount,
                                }
                            },
                        }
                    ]
                },
            }

        payload = {
            "data": [
                transfer("native1", "TSomeoneElse", TRON_IDX0, 2500000),
                transfer("native2", "TSomeoneElse", hex_addr, 1000000),
                # Outgoing sweep from the monitored address: not a deposit.
                transfer("native3", TRON_IDX0, "TSomeoneElse", 5000000),
                transfer(
                    "native4",
                    "TSomeoneElse",
                    TRON_IDX0,
                    9000000,
                    ctype="TriggerSmartContract",
                ),
            ]
        }
        got = monitor.parse_tron_native_incoming(payload, TRON_IDX0)
        self.assertEqual(
            got,
            [
                ("native1", Decimal("2.5"), None),
                ("native2", Decimal("1"), None),
            ],
        )

    def test_parse_ltc_incoming(self):
        txs = [
            {
                "txid": "d" * 64,
                "status": {"confirmed": True, "block_height": 2500000},
                "vout": [
                    {"scriptpubkey_address": LTC_IDX0, "value": 150000000},
                    {"scriptpubkey_address": "ltc1qother", "value": 1000},
                ],
            },
            {
                "txid": "e" * 64,
                "status": {"confirmed": False},
                "vout": [{"scriptpubkey_address": LTC_IDX0, "value": 5000}],
            },
        ]
        got = monitor.parse_ltc_incoming(txs, LTC_IDX0)
        self.assertEqual(
            got,
            [
                ("d" * 64, Decimal("1.5"), 2500000),
                ("e" * 64, Decimal("0.00005"), None),
            ],
        )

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


class TonParserTests(unittest.TestCase):
    def _payload(self):
        import base64 as _b64
        import time as _time

        hash_b64 = _b64.b64encode(bytes(range(32))).decode()
        old = int(_time.time()) - 3600
        return {
            "transactions": [
                {
                    "account": GRAM_IDX0_RAW,
                    "hash": hash_b64,
                    "utime": old,
                    "description": {"aborted": False},
                    "in_msg": {
                        "source": "0:" + "ab" * 32,
                        # same account in bounceable EQ form
                        "destination": "EQDxAUFadQXDd3EXGa3TLF_EF66gMc9h3_aZ0j0zXNoIYR1Z",
                        "value": "2500000000",
                    },
                    "out_msgs": [],
                },
                {  # outgoing: destination is someone else
                    "account": GRAM_IDX0_RAW,
                    "hash": _b64.b64encode(bytes([9]) * 32).decode(),
                    "utime": old,
                    "description": {"aborted": False},
                    "in_msg": {
                        "source": "0:" + "cd" * 32,
                        "destination": "0:" + "ef" * 32,
                        "value": "1000000000",
                    },
                },
                {  # aborted without applied credit never credits
                    "account": GRAM_IDX0_RAW,
                    "hash": _b64.b64encode(bytes([8]) * 32).decode(),
                    "utime": old,
                    "description": {"aborted": True},
                    "in_msg": {
                        "source": "0:" + "ab" * 32,
                        "destination": GRAM_IDX0_RAW,
                        "value": "5000000000",
                    },
                },
                {  # zero-value inbound message is not a deposit
                    "account": GRAM_IDX0_RAW,
                    "hash": _b64.b64encode(bytes([7]) * 32).decode(),
                    "utime": old,
                    "description": {"aborted": False},
                    "in_msg": {
                        "source": "",
                        "destination": GRAM_IDX0_RAW,
                        "value": "0",
                    },
                },
            ]
        }, old

    def test_parse_ton_incoming(self):
        payload, old = self._payload()
        got = monitor.parse_ton_incoming(payload, GRAM_IDX0)
        self.assertEqual(
            got,
            [
                (
                    "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f",
                    Decimal("2.5"),
                    old,
                )
            ],
        )

    def test_parse_ton_uninit_account_first_deposit(self):
        # Regression (real Toncenter shape): the first deposit to a
        # fresh, still-uninitialized V4R2 address is reported as
        # aborted with compute skipped ("no_state"), yet credit_first
        # applied the credit -- the balance really grows (0 -> 1 GRAM).
        # Such transfers must count, for the credited amount; text
        # fields use the raw "0:UPPERHEX" form and time lives in "now".
        import base64 as _b64
        import time as _time

        old = int(_time.time()) - 3600
        uninit_tx = {
            "account": GRAM_IDX0_RAW.upper(),
            "hash": _b64.b64encode(bytes(range(32))).decode(),
            "now": old,
            "description": {
                "type": "ord",
                "aborted": True,
                "destroyed": False,
                "credit_first": True,
                "credit_ph": {"credit": "1000000000"},
                "compute_ph": {"skipped": True, "reason": "no_state"},
            },
            "in_msg": {
                "source": "0:" + "AB" * 32,
                "destination": GRAM_IDX0_RAW.upper(),
                "value": "1000000000",
            },
            "out_msgs": [],
        }
        # Aborted WITH credit but compute actually ran (deployed
        # contract that failed / bounced) still must not credit.
        bounced_tx = {
            "account": GRAM_IDX0_RAW.upper(),
            "hash": _b64.b64encode(bytes([9]) * 32).decode(),
            "now": old,
            "description": {
                "aborted": True,
                "credit_first": True,
                "credit_ph": {"credit": "5000000000"},
                "compute_ph": {"skipped": False},
            },
            "in_msg": {
                "source": "0:" + "AB" * 32,
                "destination": GRAM_IDX0_RAW.upper(),
                "value": "5000000000",
            },
            "out_msgs": [],
        }
        got = monitor.parse_ton_incoming(
            {"transactions": [uninit_tx, bounced_tx]}, GRAM_IDX0
        )
        self.assertEqual(
            got,
            [
                (
                    "000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f",
                    Decimal("1"),
                    old,
                )
            ],
        )

    def test_parse_ton_unknown_address(self):
        payload, _old = self._payload()
        self.assertEqual(monitor.parse_ton_incoming(payload, "garbage"), [])


class TipHeightTests(unittest.IsolatedAsyncioTestCase):
    """Regression: Esplora tip-height endpoints return text/plain
    integers, not JSON. Parsing them via response.json() raises
    ContentTypeError on current aiohttp and kills the whole deposit
    monitor cycle before any address is processed."""

    class _FakeResponse:
        def __init__(self, body, status=200):
            self._body = body
            self.status = status

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def text(self):
            return self._body

        async def json(self, content_type=None):
            raise AssertionError("tip height must not be parsed as JSON")

    class _FakeSession:
        def __init__(self, body, status=200):
            self._body = body
            self._status = status
            self.urls = []

        def get(self, url, headers=None, timeout=None):
            self.urls.append(url)
            return TipHeightTests._FakeResponse(self._body, self._status)

    async def test_btc_tip_height_parses_plain_text(self):
        session = self._FakeSession("912345\n")
        self.assertEqual(await monitor._btc_tip_height(session), 912345)
        self.assertIn("mempool.space", session.urls[0])

    async def test_ltc_tip_height_parses_plain_text(self):
        session = self._FakeSession("2900000")
        self.assertEqual(await monitor._ltc_tip_height(session), 2900000)
        self.assertIn("litecoinspace.org", session.urls[0])

    async def test_tip_height_garbage_or_http_error_is_none(self):
        self.assertIsNone(
            await monitor._btc_tip_height(self._FakeSession("not-a-number"))
        )
        self.assertIsNone(
            await monitor._ltc_tip_height(self._FakeSession("x", status=503))
        )


class EthMonitorTests(AsyncDbTestCase):
    async def test_process_eth_credits_native_and_erc20(self):
        from types import SimpleNamespace
        from unittest import mock as umock

        wallet_hd._wallet = wallet_hd.HdWallet(TEST_MNEMONIC)
        addr = await DExecute.get_deposit_address(42, "ETH")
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
                },
                {
                    "tx_hash": "0xusdc",
                    "log_index": 2,
                    "total": {"value": "3500000", "decimals": "6"},
                    "token": {"address_hash": monitor.USDC_ETH_CONTRACT},
                    "to": {"hash": ETH_IDX0},
                    "block_number": 960,
                },
                {
                    "tx_hash": "0xxaut",
                    "log_index": 3,
                    "total": {"value": "1500000", "decimals": "6"},
                    "token": {"address_hash": monitor.XAUT_ETH_CONTRACT},
                    "to": {"hash": ETH_IDX0},
                    "block_number": 970,
                },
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
        usdc_balance = await DExecute.select_one_balance_user(42, "USDC")
        xaut_balance = await DExecute.select_one_balance_user(42, "XAUT")
        self.assertEqual(Decimal(str(eth_balance)), Decimal("1.5"))
        self.assertEqual(Decimal(str(usdt_balance)), Decimal("2.5"))
        self.assertEqual(Decimal(str(usdc_balance)), Decimal("3.5"))
        self.assertEqual(Decimal(str(xaut_balance)), Decimal("1.5"))
        # User notified about every credit.
        self.assertEqual(fake_bot.send_message.await_count, 4)


class TronMonitorTests(AsyncDbTestCase):
    async def test_process_tron_credits_usdt_and_native_trx(self):
        from types import SimpleNamespace
        from unittest import mock as umock

        saved = wallet_hd._wallet
        wallet_hd._wallet = wallet_hd.HdWallet(TEST_MNEMONIC)
        self.addCleanup(setattr, wallet_hd, "_wallet", saved)
        addr = await DExecute.get_deposit_address(42, "TRX")
        self.assertEqual(addr, TRON_IDX0)

        trc20_payload = {
            "data": [
                {
                    "txID": "txusdt",
                    "token_info": {
                        "address": monitor.USDT_TRON_CONTRACT,
                        "decimals": 6,
                    },
                    "to": TRON_IDX0,
                    "value": "1500000",
                }
            ]
        }
        native_payload = {
            "data": [
                {
                    "txID": "txtrx",
                    "raw_data": {
                        "contract": [
                            {
                                "type": "TransferContract",
                                "parameter": {
                                    "value": {
                                        "owner_address": "TSomeoneElse",
                                        "to_address": TRON_IDX0,
                                        "amount": 2500000,
                                    }
                                },
                            }
                        ]
                    },
                }
            ]
        }

        async def fake_get_json(session, url, headers=None):
            if "transactions/trc20" in url:
                return trc20_payload
            return native_payload

        fake_bot = SimpleNamespace(send_message=umock.AsyncMock())
        with (
            umock.patch.object(monitor, "_get_json", fake_get_json),
            umock.patch.object(
                monitor, "_tron_block_number", umock.AsyncMock(return_value=100)
            ),
            umock.patch.object(monitor, "bot", fake_bot),
        ):
            await monitor._process_tron(None, 42, TRON_IDX0, 1000)

        usdt_balance = await DExecute.select_one_balance_user(42, "USDT")
        trx_balance = await DExecute.select_one_balance_user(42, "TRX")
        self.assertEqual(Decimal(str(usdt_balance)), Decimal("1.5"))
        self.assertEqual(Decimal(str(trx_balance)), Decimal("2.5"))
        self.assertEqual(fake_bot.send_message.await_count, 2)


class LtcTonMonitorTests(AsyncDbTestCase):
    async def test_process_ltc_credits_after_confirmations(self):
        from types import SimpleNamespace
        from unittest import mock as umock

        wallet_hd._wallet = wallet_hd.HdWallet(TEST_MNEMONIC)
        addr = await DExecute.get_deposit_address(42, "LTC")
        self.assertEqual(addr, LTC_IDX0)
        payload = [
            {
                "txid": "f" * 64,
                "status": {"confirmed": True, "block_height": 100},
                "vout": [{"scriptpubkey_address": LTC_IDX0, "value": 150000000}],
            }
        ]

        async def fake_get_json(session, url, headers=None):
            return payload

        fake_bot = SimpleNamespace(send_message=umock.AsyncMock())
        with (
            umock.patch.object(monitor, "_get_json", fake_get_json),
            umock.patch.object(monitor, "bot", fake_bot),
        ):
            # 100 + 12 <= tip 200 -> credits.
            await monitor._process_ltc(None, 42, LTC_IDX0, 200)
            # tip 105 -> only 6 confirmations, but already credited:
            # processing again must not double-credit.
            await monitor._process_ltc(None, 42, LTC_IDX0, 105)

        balance = await DExecute.select_one_balance_user(42, "LTC")
        self.assertEqual(Decimal(str(balance)), Decimal("1.5"))
        self.assertEqual(fake_bot.send_message.await_count, 1)

    async def test_process_ton_credits_old_deposit_only(self):
        import base64 as b64
        import time as _time
        from types import SimpleNamespace
        from unittest import mock as umock

        wallet_hd._wallet = wallet_hd.HdWallet(TEST_MNEMONIC)
        addr = await DExecute.get_deposit_address(42, "GRAM")
        self.assertEqual(addr, GRAM_IDX0)

        def entry(byte_val, utime, value):
            return {
                "account": GRAM_IDX0_RAW,
                "hash": b64.b64encode(bytes([byte_val]) * 32).decode(),
                "utime": utime,
                "description": {"aborted": False},
                "in_msg": {
                    "source": "0:" + "ab" * 32,
                    "destination": GRAM_IDX0_RAW,
                    "value": value,
                },
            }

        now = int(_time.time())
        payload = {
            "transactions": [
                entry(1, now - 3600, "2500000000"),  # old enough -> credit
                entry(2, now, "1000000000"),  # too fresh -> stays pending
            ]
        }

        async def fake_get_json(session, url, headers=None):
            return payload

        fake_bot = SimpleNamespace(send_message=umock.AsyncMock())
        with (
            umock.patch.object(monitor, "_get_json", fake_get_json),
            umock.patch.object(monitor, "bot", fake_bot),
        ):
            await monitor._process_ton(None, 42, GRAM_IDX0)

        balance = await DExecute.select_one_balance_user(42, "GRAM")
        self.assertEqual(Decimal(str(balance)), Decimal("2.5"))
        self.assertEqual(fake_bot.send_message.await_count, 1)

    async def test_process_ton_credits_uninit_first_deposit(self):
        # End-to-end regression: a first GRAM deposit to a fresh
        # (uninitialized) address arrives aborted/no_state in the
        # Toncenter payload but must still credit the user.
        import base64 as b64
        import time as _time
        from types import SimpleNamespace
        from unittest import mock as umock

        wallet_hd._wallet = wallet_hd.HdWallet(TEST_MNEMONIC)
        addr = await DExecute.get_deposit_address(42, "GRAM")
        self.assertEqual(addr, GRAM_IDX0)

        payload = {
            "transactions": [
                {
                    "account": GRAM_IDX0_RAW.upper(),
                    "hash": b64.b64encode(bytes([3]) * 32).decode(),
                    "now": int(_time.time()) - 3600,
                    "description": {
                        "aborted": True,
                        "credit_first": True,
                        "credit_ph": {"credit": "1000000000"},
                        "compute_ph": {"skipped": True, "reason": "no_state"},
                    },
                    "in_msg": {
                        "source": "0:" + "AB" * 32,
                        "destination": GRAM_IDX0_RAW.upper(),
                        "value": "1000000000",
                    },
                }
            ]
        }

        async def fake_get_json(session, url, headers=None):
            return payload

        fake_bot = SimpleNamespace(send_message=umock.AsyncMock())
        with (
            umock.patch.object(monitor, "_get_json", fake_get_json),
            umock.patch.object(monitor, "bot", fake_bot),
        ):
            await monitor._process_ton(None, 42, GRAM_IDX0)

        balance = await DExecute.select_one_balance_user(42, "GRAM")
        self.assertEqual(Decimal(str(balance)), Decimal("1"))
        self.assertEqual(fake_bot.send_message.await_count, 1)


if __name__ == "__main__":
    unittest.main()
