"""User-initiated withdrawals: hot wallet, signing, ledger atomicity.

Covers derivation/signing vectors, chain transaction building and
signature verification, address validation, repo lifecycle (atomic
debit, exactly-once refund, state machine), and UI wiring.
Broadcasting itself is exercised against the pure builders (no live
network in tests).
"""

import hashlib
import os
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from Crypto.Hash import keccak

from src.settings.config import WITHDRAW_FEES, WITHDRAW_MIN
from src.system import chain_signing, wallet_hd
from tests.dbsupport import AsyncDbTestCase

MNEMONIC = (
    "abandon abandon abandon abandon abandon abandon abandon "
    "abandon abandon abandon abandon about"
)
TRON_DEST = "TUEZSdKsoDHQMeZwihtdoBiN46zxhGWYdH"
BTC_DEST = "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"
ETH_DEST = "0x9858effd232b4033e47d90003d41ec34ecaeda94"
LTC_DEST = "ltc1qjmxnz78nmc8nq77wuxh25n2es7rzm5c2rkk4wh"
GRAM_DEST = "UQDxAUFadQXDd3EXGa3TLF_EF66gMc9h3_aZ0j0zXNoIYUCc"
USER_ID = 910002


def _ecdsa_verify(priv, digest, r, s):
    z = int.from_bytes(digest, "big")
    winv = pow(s, -1, wallet_hd._N)
    point = wallet_hd._point_add(
        wallet_hd._point_mul((z * winv) % wallet_hd._N),
        wallet_hd._point_mul((r * winv) % wallet_hd._N, wallet_hd._point_mul(priv)),
    )
    return point is not None and point[0] % wallet_hd._N == r


class HotWalletTests(unittest.TestCase):
    def setUp(self):
        self.wallet = wallet_hd.HdWallet(MNEMONIC)

    def test_hot_addresses_distinct_from_user_accounts(self):
        self.assertNotEqual(
            self.wallet.hot_address("BTC", "BTC"), self.wallet.address("BTC", "BTC", 0)
        )
        self.assertNotEqual(
            self.wallet.hot_address("USDT", "TRON"),
            self.wallet.address("USDT", "TRON", 0),
        )
        self.assertNotEqual(
            self.wallet.hot_address("ETH", "ETH"),
            self.wallet.address("ETH", "ETH", 0),
        )
        self.assertNotEqual(
            self.wallet.hot_address("LTC", "LTC"),
            self.wallet.address("LTC", "LTC", 0),
        )
        self.assertNotEqual(
            self.wallet.hot_address("GRAM", "TON"),
            self.wallet.address("GRAM", "TON", 0),
        )

    def test_hot_addresses_valid_and_privkeys_in_range(self):
        for coin, network in (
            ("BTC", "BTC"),
            ("LTC", "LTC"),
            ("USDT", "TRON"),
            ("ETH", "ETH"),
            ("GRAM", "TON"),
        ):
            if network == "TON":
                # GRAM keys are Ed25519 seeds, not secp256k1 scalars.
                self.assertEqual(len(self.wallet.ton_hot_privkey()), 32)
                self.assertTrue(
                    chain_signing.validate_address(
                        network, self.wallet.hot_address(coin, network)
                    )
                )
                continue
            priv = self.wallet.hot_privkey(network)
            self.assertTrue(0 < priv < wallet_hd._N)
            self.assertTrue(
                chain_signing.validate_address(
                    network, self.wallet.hot_address(coin, network)
                )
            )

    def test_user_derivation_unchanged(self):
        self.assertEqual(self.wallet.address("BTC", "BTC", 0), BTC_DEST)
        self.assertEqual(self.wallet.address("USDT", "TRON", 0), TRON_DEST)
        self.assertEqual(self.wallet.address("ETH", "ETH", 0), ETH_DEST)

    def test_account_parameter_isolation(self):
        # hot (account 1) must not collide with any user index (account 0)
        hot = self.wallet.hot_address("BTC", "BTC")
        for idx in range(5):
            self.assertNotEqual(hot, self.wallet.address("BTC", "BTC", idx))


class SigningTests(unittest.TestCase):
    def test_sign_digest_low_s_and_verifiable(self):
        for i in range(5):
            priv = 10**30 + i * 7919
            digest = hashlib.sha256(f"msg{i}".encode()).digest()
            r, s, recid = wallet_hd.sign_digest(priv, digest)
            self.assertLessEqual(s, wallet_hd._N // 2)
            self.assertIn(recid, (0, 1, 2, 3))
            self.assertTrue(_ecdsa_verify(priv, digest, r, s))


class AddressValidationTests(unittest.TestCase):
    def setUp(self):
        self.wallet = wallet_hd.HdWallet(MNEMONIC)

    def test_btc_validation(self):
        self.assertTrue(chain_signing.validate_address("BTC", BTC_DEST))
        corrupted = BTC_DEST[:-1] + ("q" if BTC_DEST[-1] != "q" else "p")
        self.assertFalse(chain_signing.validate_address("BTC", corrupted))
        self.assertFalse(chain_signing.validate_address("BTC", "bc1qinvalid"))

    def test_tron_validation(self):
        self.assertTrue(chain_signing.validate_address("TRON", TRON_DEST))
        self.assertFalse(chain_signing.validate_address("TRON", TRON_DEST[:-1] + "1"))

    def test_eth_validation(self):
        self.assertTrue(chain_signing.validate_address("ETH", ETH_DEST))
        self.assertFalse(chain_signing.validate_address("ETH", "0xZZZ"))
        self.assertFalse(chain_signing.validate_address("ETH", ETH_DEST[2:]))

    def test_ltc_validation(self):
        self.assertTrue(chain_signing.validate_address("LTC", LTC_DEST))
        legacy = wallet_hd._base58check(b"\x30" + bytes(range(20)))
        self.assertTrue(legacy.startswith("L"))
        self.assertTrue(chain_signing.validate_address("LTC", legacy))
        corrupted = LTC_DEST[:-1] + ("q" if LTC_DEST[-1] != "q" else "p")
        self.assertFalse(chain_signing.validate_address("LTC", corrupted))
        # A BTC address is not a Litecoin address (different HRP).
        self.assertFalse(chain_signing.validate_address("LTC", BTC_DEST))

    def test_ton_validation(self):
        self.assertTrue(chain_signing.validate_address("TON", GRAM_DEST))
        raw = wallet_hd.ton_address_to_raw(GRAM_DEST)
        self.assertTrue(chain_signing.validate_address("TON", f"0:{raw[1].hex()}"))
        bounceable = wallet_hd.ton_user_friendly_address(raw[1], 0, bounceable=True)
        self.assertTrue(chain_signing.validate_address("TON", bounceable))
        self.assertFalse(chain_signing.validate_address("TON", GRAM_DEST[:-1] + "A"))
        self.assertFalse(chain_signing.validate_address("TON", "UQinvalid"))

    def test_zero_addresses_rejected(self):
        # Sending to a zero hash burns the coins; never valid output.
        self.assertFalse(chain_signing.validate_address("ETH", "0x" + "00" * 20))
        self.assertFalse(chain_signing.validate_address("TON", "0:" + "00" * 32))
        self.assertFalse(
            chain_signing.validate_address(
                "BTC", wallet_hd._base58check(b"\x00" + b"\x00" * 20)
            )
        )
        self.assertFalse(
            chain_signing.validate_address(
                "LTC", wallet_hd._base58check(b"\x30" + b"\x00" * 20)
            )
        )
        self.assertFalse(
            chain_signing.validate_address(
                "TRON", wallet_hd._base58check(b"\x41" + b"\x00" * 20)
            )
        )

    def test_unknown_network_rejected(self):
        self.assertFalse(chain_signing.validate_address("DOGE", "whatever"))

    def test_btc_scriptpubkey(self):
        self.assertEqual(
            chain_signing.btc_address_to_scriptpubkey(BTC_DEST).hex(),
            "0014c0cebcd6c3d3ca8c75dc5ec62ebe55330ef910e2",
        )
        # Genesis-block P2PKH address (independently famous + valid).
        script = chain_signing.btc_address_to_scriptpubkey(
            "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"
        )
        self.assertEqual(
            script.hex(),
            "76a91462e907b15cbf27d5425399ebf6f0fb50ebb88f1888ac",
        )

    def test_ltc_scriptpubkey(self):
        _hrp, _version, program = chain_signing._bech32_decode(LTC_DEST)
        self.assertEqual(
            chain_signing.btc_address_to_scriptpubkey(LTC_DEST, "LTC").hex(),
            "0014" + program.hex(),
        )
        legacy = wallet_hd._base58check(b"\x30" + bytes(range(20)))
        self.assertEqual(
            chain_signing.btc_address_to_scriptpubkey(legacy, "LTC").hex(),
            "76a914" + bytes(range(20)).hex() + "88ac",
        )
        p2sh = wallet_hd._base58check(b"\x32" + bytes(range(20)))
        self.assertTrue(p2sh.startswith("M"))
        self.assertEqual(
            chain_signing.btc_address_to_scriptpubkey(p2sh, "LTC").hex(),
            "a914" + bytes(range(20)).hex() + "87",
        )


class BtcTxBuildingTests(unittest.TestCase):
    def test_build_and_verify(self):
        wallet = wallet_hd.HdWallet(MNEMONIC)
        priv = wallet.hot_privkey("BTC")
        built = chain_signing.build_btc_tx(
            priv,
            [
                {"txid": "aa" * 32, "vout": 0, "value": 50000},
                {"txid": "bb" * 32, "vout": 1, "value": 80000},
            ],
            BTC_DEST,
            40000,
            10,
        )
        self.assertEqual(len(built["inputs"]), 1)  # largest UTXO covers it
        self.assertGreater(built["fee_sat"], 0)
        total_in = sum(u["value"] for u in built["inputs"])
        self.assertGreaterEqual(total_in - built["fee_sat"], 40000)
        for digest, r, s in built["signatures"]:
            self.assertTrue(_ecdsa_verify(priv, digest, r, s))

    def test_insufficient_utxos(self):
        wallet = wallet_hd.HdWallet(MNEMONIC)
        with self.assertRaises(chain_signing.InsufficientFunds):
            chain_signing.build_btc_tx(
                wallet.hot_privkey("BTC"),
                [{"txid": "aa" * 32, "vout": 0, "value": 1000}],
                BTC_DEST,
                40000,
                10,
            )


class LtcTxBuildingTests(unittest.TestCase):
    def test_build_and_verify_ltc(self):
        wallet = wallet_hd.HdWallet(MNEMONIC)
        priv = wallet.hot_privkey("LTC")
        built = chain_signing.build_btc_tx(
            priv,
            [{"txid": "aa" * 32, "vout": 0, "value": 500000000}],
            LTC_DEST,
            100000000,
            10,
            dest_network="LTC",
        )
        self.assertEqual(len(built["inputs"]), 1)
        for digest, r, s in built["signatures"]:
            self.assertTrue(_ecdsa_verify(priv, digest, r, s))


class EthTxBuildingTests(unittest.TestCase):
    def test_rlp_vectors(self):
        self.assertEqual(chain_signing.rlp_encode(b"").hex(), "80")
        self.assertEqual(chain_signing.rlp_encode(b"dog").hex(), "83646f67")
        self.assertEqual(chain_signing.rlp_encode([]).hex(), "c0")
        self.assertEqual(chain_signing.rlp_encode(1024).hex(), "820400")
        self.assertEqual(chain_signing.rlp_encode(15).hex(), "0f")

    def test_eth_tx_building(self):
        wallet = wallet_hd.HdWallet(MNEMONIC)
        raw, txid = chain_signing.build_eth_tx(
            wallet.hot_privkey("ETH"),
            5,
            20_000_000_000,
            21000,
            ETH_DEST,
            10**18,
        )
        expect = "0x" + keccak.new(digest_bits=256).update(raw).digest().hex()
        self.assertEqual(txid, expect)
        self.assertGreater(len(raw), 80)

    def test_erc20_calldata(self):
        data = chain_signing.eth_transfer_data(ETH_DEST, 1234567)
        self.assertEqual(data[:4].hex(), "a9059cbb")
        self.assertEqual(
            data[4:36].hex(),
            "0000000000000000000000009858effd232b4033e47d90003d41ec34ecaeda94",
        )
        self.assertEqual(int.from_bytes(data[36:], "big"), 1234567)


class TronSigningTests(unittest.TestCase):
    def test_tron_sign(self):
        wallet = wallet_hd.HdWallet(MNEMONIC)
        priv = wallet.hot_privkey("TRON")
        raw_data = "0a020801" + "ab" * 20
        sig_hex = chain_signing.tron_sign(priv, raw_data)
        self.assertEqual(len(sig_hex), 130)
        r = int(sig_hex[:64], 16)
        s = int(sig_hex[64:128], 16)
        v = int(sig_hex[128:], 16)
        self.assertIn(v, (27, 28, 29, 30))
        digest = hashlib.sha256(bytes.fromhex(raw_data)).digest()
        self.assertTrue(_ecdsa_verify(priv, digest, r, s))

    def test_tron_hex_address(self):
        wallet = wallet_hd.HdWallet(MNEMONIC)
        hex_addr = chain_signing.tron_hex_address(wallet.hot_address("USDT", "TRON"))
        self.assertTrue(hex_addr.startswith("41"))
        self.assertEqual(len(hex_addr), 42)


class TonTransferTests(unittest.TestCase):
    """GRAM/TON V4R2 builder checked against tonsdk's independent
    WalletV4ContractR2 implementation (expected root hashes were
    produced by tonsdk for the same fixed inputs)."""

    _SEED = bytes.fromhex(
        "3ed71d9d5e57ca699c03f3c2eac6b4328c00bd6d53d31ddbca0c4c9d58da6a6c"
    )
    _FROM = "UQBgH_09kE3RiGVVsWj84CeNQdlel3xPiVkXQ4HhyECGoczN"
    _DEST = "UQDoZkmnwRDz4m4Y0NUCrkgI22GGPH9f2kWEKa4sJ6ZfU8IK"

    def test_v4r2_code_cell_hash(self):
        from src.system import chain_signing, wallet_hd

        code = chain_signing._ton_parse_boc(
            bytes.fromhex(chain_signing._TON_V4R2_CODE_BOC_HEX)
        )[0]
        self.assertEqual(
            chain_signing._ton_depth_hash(code)[1], wallet_hd._TON_V4R2_CODE_HASH
        )

    def test_transfer_matches_tonsdk_vectors(self):
        from src.system import chain_signing, wallet_hd

        self.assertEqual(wallet_hd._ton_address(self._SEED), self._FROM)
        _boc, h5 = chain_signing.build_ton_wallet_transfer(
            self._SEED, self._FROM, self._DEST, 1_500_000_000, 5, 2_000_000_000
        )
        self.assertEqual(
            h5, "5a49386928f2bb7d6d75755d766f7f1172434cf20aa67f783a8dca7fe25c5431"
        )
        _boc, h0 = chain_signing.build_ton_wallet_transfer(
            self._SEED, self._FROM, self._DEST, 1_500_000_000, 0, 2_000_000_000
        )
        self.assertEqual(
            h0, "df780f6177788f05d362eb6a6f1941ebde21456605eb40623057fca0922dd412"
        )

    def test_transfer_signature_verifies(self):
        # Independent check: pull the signature out of the BOC and
        # verify [S]B == R + [H(R||A||M)]A with pure Ed25519 math
        # (this is exactly what the wallet contract checks on-chain).
        import hashlib

        from src.system import chain_signing, wallet_hd

        boc, _hash = chain_signing.build_ton_wallet_transfer(
            self._SEED, self._FROM, self._DEST, 1_500_000_000, 5, 2_000_000_000
        )
        root = chain_signing._ton_parse_boc(boc)[0]
        sig = bytes(chain_signing._ton_padded_bytes(root.bits[277:789]))
        signing = chain_signing._TonCell()
        signing.bits = list(root.bits[789:])
        signing.refs = root.refs
        _depth, message = chain_signing._ton_depth_hash(signing)
        pub = wallet_hd.ed25519_pubkey(self._SEED)

        def decode_point(enc):
            y = int.from_bytes(enc, "little") & ((1 << 255) - 1)
            x = wallet_hd._ed25519_recover_x(y)
            if (x & 1) != (enc[31] >> 7):
                x = wallet_hd._ED25519_Q - x
            return (x, y)

        s_value = int.from_bytes(sig[32:], "little")
        k = (
            int.from_bytes(hashlib.sha512(sig[:32] + pub + message).digest(), "little")
            % chain_signing._ED25519_L
        )
        lhs = wallet_hd._ed_point_mul(wallet_hd._ED25519_B, s_value)
        rhs = wallet_hd._ed_point_add(
            decode_point(sig[:32]),
            wallet_hd._ed_point_mul(decode_point(pub), k),
        )
        self.assertEqual(lhs, rhs)


class FeeConfigTests(unittest.TestCase):
    def test_fee_config(self):
        self.assertEqual(WITHDRAW_FEES[("BTC", "BTC")], Decimal("0.0001"))
        self.assertEqual(WITHDRAW_FEES[("USDT", "TRON")], Decimal("0.1"))
        self.assertEqual(WITHDRAW_FEES[("ETH", "ETH")], Decimal("0.00042"))
        self.assertEqual(WITHDRAW_FEES[("USDT", "ETH")], Decimal("1.0"))
        self.assertEqual(WITHDRAW_FEES[("USDT", "BSC")], Decimal("0.5"))
        self.assertEqual(WITHDRAW_FEES[("LTC", "LTC")], Decimal("0.001"))
        self.assertEqual(WITHDRAW_FEES[("GRAM", "TON")], Decimal("0.05"))
        self.assertEqual(WITHDRAW_MIN["GRAM"], Decimal("1"))
        self.assertGreater(WITHDRAW_MIN["BTC"], WITHDRAW_FEES[("BTC", "BTC")])
        self.assertEqual(WITHDRAW_MIN["USDT"], Decimal("1"))
        self.assertEqual(WITHDRAW_MIN["ETH"], Decimal("0.002"))
        self.assertEqual(WITHDRAW_MIN["LTC"], Decimal("0.01"))
        self.assertGreater(WITHDRAW_MIN["LTC"], WITHDRAW_FEES[("LTC", "LTC")])
        self.assertEqual(WITHDRAW_FEES[("TRX", "TRON")], Decimal("2"))
        self.assertEqual(WITHDRAW_FEES[("USDC", "ETH")], Decimal("1"))
        self.assertEqual(WITHDRAW_FEES[("XAUT", "ETH")], Decimal("0.001"))
        self.assertEqual(WITHDRAW_MIN["TRX"], Decimal("10"))
        self.assertEqual(WITHDRAW_MIN["USDC"], Decimal("10"))
        self.assertEqual(WITHDRAW_MIN["XAUT"], Decimal("0.01"))

    def test_every_withdraw_route_is_configured(self):
        from src.settings.config import WITHDRAW_DECIMALS
        from src.system import coin_registry

        for coin, network in coin_registry.ROUTES:
            self.assertIn((coin, network), WITHDRAW_FEES)
            self.assertIn((coin, network), WITHDRAW_DECIMALS)
            self.assertIn(coin, WITHDRAW_MIN)
            self.assertIn(coin, coin_registry.WITHDRAW_COINS)
        self.assertTrue(coin_registry.withdrawable("TRX", "TRON"))
        self.assertTrue(coin_registry.withdrawable("USDC", "ETH"))
        self.assertTrue(coin_registry.withdrawable("XAUT", "ETH"))
        self.assertTrue(coin_registry.withdrawable("GRAM", "TON"))
        self.assertEqual(coin_registry.DEPOSIT_ONLY_COINS, frozenset())


class WithdrawalRepoTests(AsyncDbTestCase):
    async def _seed(self):
        from src.database.model import Models

        await self._insert(
            Models.Users,
            id_user=USER_ID,
            username="wd_user",
            date=date.today(),
            lang_code="en",
        )
        await self._set_balance("100", user=USER_ID, crypto="USDT")

    async def _balance(self):
        from src.database.dbase import DExecute

        return Decimal(str(await DExecute.select_one_balance_user(USER_ID, "USDT")))

    async def test_lifecycle_and_no_refund_after_completion(self):
        from src.database.dbase import DExecute

        await self._seed()
        fee = WITHDRAW_FEES[("USDT", "TRON")]
        wid = await DExecute.create_withdrawal(
            USER_ID, "USDT", "TRON", TRON_DEST, Decimal("10"), fee
        )
        self.assertIsNotNone(wid)
        self.assertEqual(await self._balance(), Decimal("100") - 10 - fee)

        self.assertTrue(await DExecute.mark_withdrawal_broadcast(wid, "txid123"))
        self.assertFalse(await DExecute.mark_withdrawal_broadcast(wid, "txid456"))
        self.assertTrue(await DExecute.complete_withdrawal(wid))
        self.assertFalse(await DExecute.complete_withdrawal(wid))
        self.assertIsNone(await DExecute.fail_withdrawal(wid))
        self.assertEqual(await self._balance(), Decimal("100") - 10 - fee)

    async def test_fail_refunds_exactly_once(self):
        from src.database.dbase import DExecute

        await self._seed()
        wid = await DExecute.create_withdrawal(
            USER_ID, "USDT", "TRON", TRON_DEST, Decimal("5"), Decimal("0.1")
        )
        self.assertIsNotNone(wid)
        info = await DExecute.fail_withdrawal(wid)
        self.assertIsNotNone(info)
        self.assertEqual(info.status, "processing")
        self.assertEqual(await self._balance(), Decimal("100"))
        self.assertIsNone(await DExecute.fail_withdrawal(wid))
        self.assertEqual(await self._balance(), Decimal("100"))

    async def test_record_txid_once_and_sum_today(self):
        from src.database.dbase import DExecute

        await self._seed()
        wid = await DExecute.create_withdrawal(
            USER_ID, "USDT", "TRON", TRON_DEST, Decimal("5"), Decimal("0.1")
        )
        self.assertTrue(await DExecute.record_withdrawal_txid(wid, "prepared-1"))
        # Second recorder (different txid) loses; the first txid stands.
        self.assertFalse(await DExecute.record_withdrawal_txid(wid, "prepared-2"))
        pending = await DExecute.select_pending_withdrawals()
        self.assertEqual(pending[0].txid, "prepared-1")
        self.assertEqual(
            await DExecute.sum_withdrawals_today(USER_ID, "USDT"), Decimal("5")
        )
        wid2 = await DExecute.create_withdrawal(
            USER_ID, "USDT", "TRON", TRON_DEST, Decimal("7"), Decimal("0.1")
        )
        self.assertEqual(
            await DExecute.sum_withdrawals_today(USER_ID, "USDT"), Decimal("12")
        )
        # Failed attempts do not count towards the daily cap.
        await DExecute.fail_withdrawal(wid2)
        self.assertEqual(
            await DExecute.sum_withdrawals_today(USER_ID, "USDT"), Decimal("5")
        )

    async def test_process_processing_records_txid_before_send(self):
        from types import SimpleNamespace
        from unittest import mock

        from src.database.dbase import DExecute
        from src.system import withdrawal_worker as worker

        await self._seed()
        wid = await DExecute.create_withdrawal(
            USER_ID, "USDT", "TRON", TRON_DEST, Decimal("5"), Decimal("0.1")
        )
        seen = {}

        async def fake_broadcast(session, wallet, w, on_prepared=None, on_fee=None):
            await on_prepared("prepared-tx")
            rows = await DExecute.select_pending_withdrawals()
            seen["txid_at_send"] = rows[0].txid
            seen["status_at_send"] = rows[0].status
            return "prepared-tx"

        w = (await DExecute.select_pending_withdrawals())[0]
        with (
            mock.patch.object(worker, "_broadcast", fake_broadcast),
            mock.patch.object(worker, "_notify", mock.AsyncMock()),
        ):
            await worker._process_processing(None, SimpleNamespace(), w)
        # The txid was durable before the send, still processing.
        self.assertEqual(seen["txid_at_send"], "prepared-tx")
        self.assertEqual(seen["status_at_send"], "processing")
        rows = await DExecute.select_pending_withdrawals()
        self.assertEqual(rows[0].status, "broadcast")
        self.assertEqual(rows[0].txid, "prepared-tx")

    async def test_process_processing_never_resends_prepared_txid(self):
        from types import SimpleNamespace
        from unittest import mock

        from src.database.dbase import DExecute
        from src.system import withdrawal_worker as worker

        await self._seed()
        wid = await DExecute.create_withdrawal(
            USER_ID, "USDT", "TRON", TRON_DEST, Decimal("5"), Decimal("0.1")
        )
        self.assertTrue(await DExecute.record_withdrawal_txid(wid, "prepared-tx"))
        w = (await DExecute.select_pending_withdrawals())[0]
        broadcast = mock.AsyncMock(side_effect=AssertionError("must not re-send"))
        with (
            mock.patch.object(worker, "_broadcast", broadcast),
            mock.patch.object(
                worker, "_outcome", mock.AsyncMock(return_value="completed")
            ),
            mock.patch.object(worker, "_notify", mock.AsyncMock()),
        ):
            await worker._process_processing(None, SimpleNamespace(), w)
        broadcast.assert_not_awaited()
        # Recovery marked it broadcast and tracked it to completion.
        self.assertEqual(await DExecute.select_pending_withdrawals(), [])

    async def test_clear_withdrawal_txid_only_while_processing(self):
        from src.database.dbase import DExecute

        await self._seed()
        await self._set_balance("10", user=USER_ID, crypto="GRAM")
        wid = await DExecute.create_withdrawal(
            USER_ID,
            "GRAM",
            "TON",
            "UQDoZkmnwRDz4m4Y0NUCrkgI22GGPH9f2kWEKa4sJ6ZfU8IK",
            Decimal("1"),
            Decimal("0.05"),
        )
        self.assertIsNotNone(wid)
        self.assertTrue(await DExecute.record_withdrawal_txid(wid, "prepared"))
        self.assertTrue(await DExecute.clear_withdrawal_txid(wid))
        rows = await DExecute.select_pending_withdrawals()
        self.assertIsNone(rows[0].txid)
        # After the broadcast mark, clearing is refused.
        self.assertTrue(await DExecute.record_withdrawal_txid(wid, "prepared2"))
        self.assertTrue(await DExecute.mark_withdrawal_broadcast(wid, "prepared2"))
        self.assertFalse(await DExecute.clear_withdrawal_txid(wid))

    async def test_process_processing_recovers_never_sent_ton_txid(self):
        # A pre-send txid was recorded but the broadcast was rejected
        # (the v3 sendBoc 405 incident): the wallet is still
        # undeployed, so the worker clears the txid and re-broadcasts
        # instead of tracking a transaction that never existed.
        from types import SimpleNamespace
        from unittest import mock

        from src.database.dbase import DExecute
        from src.system import withdrawal_worker as worker

        await self._seed()
        await self._set_balance("10", user=USER_ID, crypto="GRAM")
        wid = await DExecute.create_withdrawal(
            USER_ID,
            "GRAM",
            "TON",
            "UQDoZkmnwRDz4m4Y0NUCrkgI22GGPH9f2kWEKa4sJ6ZfU8IK",
            Decimal("1"),
            Decimal("0.05"),
        )
        self.assertTrue(await DExecute.record_withdrawal_txid(wid, "never-sent"))
        w = (await DExecute.select_pending_withdrawals())[0]

        async def fake_broadcast(session, wallet, w, on_prepared=None, on_fee=None):
            await on_prepared("resent-tx")
            return "resent-tx"

        wallet = SimpleNamespace(hot_address=lambda c, n: "UQHot")
        with (
            mock.patch.object(
                worker, "_ton_never_sent", mock.AsyncMock(return_value=True)
            ),
            mock.patch.object(worker, "_broadcast", fake_broadcast),
            mock.patch.object(worker, "_notify", mock.AsyncMock()),
        ):
            await worker._process_processing(None, wallet, w)
        rows = await DExecute.select_pending_withdrawals()
        self.assertEqual(rows[0].txid, "resent-tx")
        self.assertEqual(rows[0].status, "broadcast")

    async def test_process_processing_clears_txid_on_broadcast_rejected(self):
        from types import SimpleNamespace
        from unittest import mock

        from src.database.dbase import DExecute
        from src.system import withdrawal_worker as worker

        await self._seed()
        await self._set_balance("10", user=USER_ID, crypto="GRAM")
        wid = await DExecute.create_withdrawal(
            USER_ID,
            "GRAM",
            "TON",
            "UQDoZkmnwRDz4m4Y0NUCrkgI22GGPH9f2kWEKa4sJ6ZfU8IK",
            Decimal("1"),
            Decimal("0.05"),
        )
        self.assertIsNotNone(wid)
        w = (await DExecute.select_pending_withdrawals())[0]

        async def rejecting_broadcast(
            session, wallet, w, on_prepared=None, on_fee=None
        ):
            await on_prepared("rejected-tx")
            raise worker.BroadcastRejected(
                "POST https://toncenter.com/api/v2/sendBoc -> HTTP 405: {}"
            )

        with (
            mock.patch.object(worker, "_broadcast", rejecting_broadcast),
            mock.patch.object(worker, "_notify", mock.AsyncMock()),
            mock.patch.object(worker, "_fail_and_notify", mock.AsyncMock()) as fail,
        ):
            await worker._process_processing(None, SimpleNamespace(), w)
        fail.assert_not_awaited()
        rows = await DExecute.select_pending_withdrawals()
        self.assertEqual(rows[0].status, "processing")
        self.assertIsNone(rows[0].txid)

    async def test_network_fee_recording_and_stats(self):
        from src.database.dbase import DExecute

        await self._seed()
        wid = await DExecute.create_withdrawal(
            USER_ID, "USDT", "TRON", TRON_DEST, Decimal("5"), Decimal("0.1")
        )
        self.assertTrue(await DExecute.record_withdrawal_txid(wid, "tx-1"))
        self.assertTrue(await DExecute.mark_withdrawal_broadcast(wid, "tx-1"))
        self.assertTrue(
            await DExecute.set_withdrawal_network_fee(wid, Decimal("2.5"), "TRX")
        )
        self.assertTrue(await DExecute.complete_withdrawal(wid))
        # A failed-after-broadcast row: charged fee refunded, but the
        # chain fee was still spent and must show in the stats.
        wid2 = await DExecute.create_withdrawal(
            USER_ID, "USDT", "TRON", TRON_DEST, Decimal("7"), Decimal("0.1")
        )
        self.assertTrue(
            await DExecute.set_withdrawal_network_fee(wid2, Decimal("0.5"), "TRX")
        )
        await DExecute.fail_withdrawal(wid2)

        stats = await DExecute.select_withdrawal_fee_stats()
        by_status = {row.status: row for row in stats}
        self.assertEqual(set(by_status), {"completed", "failed"})
        done = by_status["completed"]
        self.assertEqual(
            (done.coin, done.network, done.fee_coin), ("USDT", "TRON", "TRX")
        )
        self.assertEqual(done.count, 1)
        self.assertEqual(done.amount_sum, Decimal("5.00000000"))
        self.assertEqual(done.charged_sum, Decimal("0.10000000"))
        self.assertEqual(done.network_sum, Decimal("2.50000000"))
        self.assertEqual(by_status["failed"].network_sum, Decimal("0.50000000"))

    def test_outcome_eth_records_actual_gas(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.system import withdrawal_worker as worker

        receipt = {
            "status": "0x1",
            "blockNumber": hex(90),
            "gasUsed": hex(21000),
            "effectiveGasPrice": hex(100),
        }
        w = SimpleNamespace(id=7, txid="0xabc", coin="USDT", network="ETH")
        with (
            mock.patch.object(
                worker, "_rpc", mock.AsyncMock(side_effect=[receipt, hex(256)])
            ),
            mock.patch.object(
                worker.DExecute,
                "set_withdrawal_network_fee",
                mock.AsyncMock(return_value=True),
            ) as set_fee,
        ):
            outcome = asyncio.run(worker._outcome_eth(None, w))
        self.assertEqual(outcome, "completed")
        set_fee.assert_awaited_once()
        args = set_fee.await_args.args
        self.assertEqual(args[0], 7)
        self.assertEqual(args[1], Decimal(21000 * 100) / Decimal(10**18))
        self.assertEqual(args[2], "ETH")

    def test_outcome_tron_records_fee(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.system import withdrawal_worker as worker

        info = {
            "ret": [{"contractRet": "SUCCESS"}],
            "blockNumber": 100,
            "fee": 2500000,
        }
        w = SimpleNamespace(id=8, txid="deadbeef", coin="USDT", network="TRON")
        with (
            mock.patch.object(worker, "_post_json", mock.AsyncMock(return_value=info)),
            mock.patch.object(
                worker, "_tron_head_number", mock.AsyncMock(return_value=1000)
            ),
            mock.patch.object(
                worker.DExecute,
                "set_withdrawal_network_fee",
                mock.AsyncMock(return_value=True),
            ) as set_fee,
        ):
            outcome = asyncio.run(worker._outcome_tron(None, w))
        self.assertEqual(outcome, "completed")
        args = set_fee.await_args.args
        self.assertEqual(args[1], Decimal("2.5"))
        self.assertEqual(args[2], "TRX")

    async def test_insufficient_balance_creates_nothing(self):
        from src.database.dbase import DExecute

        await self._seed()
        wid = await DExecute.create_withdrawal(
            USER_ID, "USDT", "TRON", TRON_DEST, Decimal("1000"), Decimal("0.1")
        )
        self.assertIsNone(wid)
        self.assertEqual(await self._balance(), Decimal("100"))


class UiWiringTests(unittest.TestCase):
    def test_withdraw_keyboards(self):
        import asyncio
        from unittest import mock

        from src.database.dbase import DExecute
        from src.handlers.keyboards.inline_keyboards import (
            withdraw_coins_keyboard,
            withdraw_networks_keyboard,
        )

        with (
            mock.patch.object(
                DExecute,
                "select_listing_crypto",
                mock.AsyncMock(return_value=["BTC", "USDT", "TRX", "GRAM", "BNB"]),
            ),
            mock.patch.object(
                DExecute,
                "select_all_balances",
                mock.AsyncMock(return_value=[("USDT", "12.5"), ("TRX", "0")]),
            ),
        ):
            markup = asyncio.run(withdraw_coins_keyboard("en", user_id=7))
        buttons = [b for row in markup.inline_keyboard for b in row]
        callbacks = {b.callback_data for b in buttons}
        texts = {b.callback_data: b.text for b in buttons}
        # every listed coin shows up; withdrawable coins missing from
        # the listing are appended; route-less coins get a lock
        self.assertLessEqual(
            {
                "withdraw_coin_BTC",
                "withdraw_coin_USDT",
                "withdraw_coin_TRX",
                "withdraw_coin_GRAM",
                "withdraw_coin_BNB",
                "withdraw_coin_LTC",
                "withdraw_coin_USDC",
                "withdraw_coin_XAUT",
            },
            callbacks,
        )
        self.assertEqual(texts["withdraw_coin_BNB"], "🔒 BNB")
        self.assertEqual(texts["withdraw_coin_GRAM"], "GRAM")
        self.assertEqual(texts["withdraw_coin_USDT"], "USDT · 12.5")
        self.assertEqual(texts["withdraw_coin_TRX"], "TRX")  # zero: no mark
        self.assertEqual(buttons[-1].callback_data, "wallet")  # Back row
        net_callbacks = {
            b.callback_data
            for row in withdraw_networks_keyboard("USDT", "en").inline_keyboard
            for b in row
        }
        self.assertEqual(
            net_callbacks,
            {
                "withdraw_net_USDT_TRON",
                "withdraw_net_USDT_ETH",
                "withdraw_net_USDT_BSC",
                "withdraw_",
            },
        )

    def test_message_handlers_run_without_injected_lang_code(self):
        # aiogram never injects a ``lang_code`` handler argument: the
        # amount/address steps used to declare one and died with a
        # TypeError before their bodies ran. They must resolve the
        # language themselves (like checks/invoices do).
        from aiogram.dispatcher.event.handler import CallableObject

        from src.handlers.user import crypto_withdraw

        for handler in (
            crypto_withdraw.withdraw_amount,
            crypto_withdraw.withdraw_address,
            crypto_withdraw.withdraw_invalid_input,
        ):
            self.assertNotIn("lang_code", CallableObject(callback=handler).params)

    def test_withdraw_amount_resolves_stored_language(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.handlers.user import crypto_withdraw

        message = SimpleNamespace(
            from_user=SimpleNamespace(id=USER_ID, language_code="de"),
            text="not-a-number",
            answer=mock.AsyncMock(),
        )
        state = SimpleNamespace(
            get_data=mock.AsyncMock(return_value={"coin": "USDT", "network": "TRON"}),
            update_data=mock.AsyncMock(),
            set_state=mock.AsyncMock(),
        )
        stored = SimpleNamespace(lang_code="ru", currency="RUB")
        with mock.patch.object(
            crypto_withdraw.DExecute,
            "select_user_all_info",
            mock.AsyncMock(return_value=stored),
        ):
            asyncio.run(crypto_withdraw.withdraw_amount(message, state))
        # Stored Russian wins over the unsupported Telegram locale.
        self.assertIn("Некорректная сумма", message.answer.await_args.args[0])
        state.set_state.assert_not_awaited()

    def test_amount_parser_and_decimals(self):
        from src.handlers.user.crypto_withdraw import (
            _fits_decimals,
            _parse_withdraw_amount,
        )

        self.assertEqual(_parse_withdraw_amount("1 000,5"), Decimal("1000.5"))
        self.assertEqual(_parse_withdraw_amount("1.234,56"), Decimal("1234.56"))
        self.assertEqual(_parse_withdraw_amount("1,234.56"), Decimal("1234.56"))
        self.assertEqual(_parse_withdraw_amount("0.1234567"), Decimal("0.1234567"))
        self.assertIsNone(_parse_withdraw_amount("abc"))
        self.assertIsNone(_parse_withdraw_amount("-5"))
        self.assertIsNone(_parse_withdraw_amount("nan"))
        self.assertTrue(_fits_decimals(Decimal("1.123456"), 6))
        self.assertFalse(_fits_decimals(Decimal("1.1234567"), 6))
        self.assertTrue(_fits_decimals(Decimal("1.2300"), 2))

    def _amount_message(self, text, balance="1000"):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.handlers.user import crypto_withdraw

        message = SimpleNamespace(
            from_user=SimpleNamespace(id=USER_ID, language_code="de"),
            text=text,
            answer=mock.AsyncMock(),
        )
        state = SimpleNamespace(
            get_data=mock.AsyncMock(return_value={"coin": "USDT", "network": "TRON"}),
            update_data=mock.AsyncMock(),
            set_state=mock.AsyncMock(),
        )
        stored = SimpleNamespace(lang_code="ru", currency="RUB")
        patches = [
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=stored),
            ),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_one_balance_user",
                mock.AsyncMock(return_value=Decimal(balance)),
            ),
        ]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        asyncio.run(crypto_withdraw.withdraw_amount(message, state))
        return message, state

    def test_withdraw_amount_balance_checked_at_entry(self):
        message, state = self._amount_message("90", balance="50")
        self.assertIn("Недостаточно средств", message.answer.await_args.args[0])
        state.set_state.assert_not_awaited()

    def test_withdraw_amount_rejects_excess_precision(self):
        # 7 decimal places do not fit USDT's 6 -- rejecting beats the
        # old silent truncation at broadcast time.
        message, state = self._amount_message("1.1234567")
        self.assertIn("Некорректная сумма", message.answer.await_args.args[0])
        state.set_state.assert_not_awaited()

    def test_withdraw_amount_limit_exceeded(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.handlers.user import crypto_withdraw

        message = SimpleNamespace(
            from_user=SimpleNamespace(id=USER_ID, language_code="de"),
            text="20",
            answer=mock.AsyncMock(),
        )
        state = SimpleNamespace(
            get_data=mock.AsyncMock(return_value={"coin": "USDT", "network": "TRON"}),
            update_data=mock.AsyncMock(),
            set_state=mock.AsyncMock(),
        )
        stored = SimpleNamespace(lang_code="ru", currency="RUB")
        with (
            mock.patch.object(
                crypto_withdraw, "WITHDRAW_MAX_PER_TX", {"USDT": Decimal("10")}
            ),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=stored),
            ),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_one_balance_user",
                mock.AsyncMock(return_value=Decimal("1000")),
            ),
        ):
            asyncio.run(crypto_withdraw.withdraw_amount(message, state))
        answer_text = message.answer.await_args.args[0]
        self.assertIn("Превышен лимит", answer_text)
        self.assertIn("10 USDT", answer_text)
        state.set_state.assert_not_awaited()

    def _entry_fakes(self, data, order):
        from types import SimpleNamespace
        from unittest import mock

        async def _answer(*args, **kwargs):
            order.append("answer")

        async def _edit(*args, **kwargs):
            order.append("edit")

        callback = SimpleNamespace(
            data=data,
            from_user=SimpleNamespace(id=USER_ID, language_code="de"),
            answer=mock.AsyncMock(side_effect=_answer),
            message=SimpleNamespace(edit_text=mock.AsyncMock(side_effect=_edit)),
        )
        state = SimpleNamespace(
            get_data=mock.AsyncMock(return_value={}),
            update_data=mock.AsyncMock(
                side_effect=lambda **kw: order.append("update_data")
            ),
            set_state=mock.AsyncMock(),
            clear=mock.AsyncMock(),
        )
        return callback, state

    def test_withdraw_entry_answers_before_any_work(self):
        # Telegram spins the pressed button until callback.answer();
        # the picker branch must answer before DB/FSM/edit work.
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.handlers.user import crypto_withdraw

        order = []
        callback, state = self._entry_fakes("withdraw_", order)
        stored = SimpleNamespace(lang_code="ru", currency="RUB")

        async def _select(*args, **kwargs):
            order.append("lang")
            return stored

        with (
            mock.patch.object(crypto_withdraw, "WITHDRAWALS_ENABLED", True),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_user_all_info",
                mock.AsyncMock(side_effect=_select),
            ),
            mock.patch.object(
                crypto_withdraw,
                "withdraw_coins_keyboard",
                mock.AsyncMock(return_value=object()),
            ),
        ):
            asyncio.run(crypto_withdraw.withdraw_entry(callback, state))
        self.assertEqual(order[0], "answer")
        self.assertLess(order.index("answer"), order.index("update_data"))
        self.assertLess(order.index("answer"), order.index("edit"))

    def test_withdraw_coin_entry_checks_balance_then_answers(self):
        # Coin selection pre-checks the balance (cheapest route):
        # sufficient -> answer, then the amount/network screen.
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.handlers.user import crypto_withdraw

        order = []
        callback, state = self._entry_fakes("withdraw_coin_USDT", order)
        stored = SimpleNamespace(lang_code="en", currency="USD")
        with (
            mock.patch.object(crypto_withdraw, "WITHDRAWALS_ENABLED", True),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=stored),
            ),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_one_balance_user",
                mock.AsyncMock(return_value=Decimal("100")),
            ),
        ):
            asyncio.run(crypto_withdraw.withdraw_entry(callback, state))
        self.assertLess(order.index("answer"), order.index("edit"))
        self.assertLess(order.index("answer"), order.index("update_data"))

    def test_withdraw_coin_unavailable_alerts(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.handlers.user import crypto_withdraw

        order = []
        callback, state = self._entry_fakes("withdraw_coin_BNB", order)
        stored = SimpleNamespace(lang_code="ru", currency="RUB")
        with (
            mock.patch.object(crypto_withdraw, "WITHDRAWALS_ENABLED", True),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=stored),
            ),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_one_balance_user",
                mock.AsyncMock(return_value=Decimal("100")),
            ),
        ):
            asyncio.run(crypto_withdraw.withdraw_entry(callback, state))
        callback.answer.assert_awaited_once()
        self.assertTrue(callback.answer.await_args.kwargs.get("show_alert"))
        self.assertIn("BNB", callback.answer.await_args.args[0])
        callback.message.edit_text.assert_not_awaited()
        state.update_data.assert_not_awaited()

    def test_withdraw_coin_insufficient_balance_alerts(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.handlers.user import crypto_withdraw

        order = []
        callback, state = self._entry_fakes("withdraw_coin_TRX", order)
        stored = SimpleNamespace(lang_code="ru", currency="RUB")
        with (
            mock.patch.object(crypto_withdraw, "WITHDRAWALS_ENABLED", True),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=stored),
            ),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_one_balance_user",
                mock.AsyncMock(return_value=Decimal("5")),
            ),
        ):
            asyncio.run(crypto_withdraw.withdraw_entry(callback, state))
        callback.answer.assert_awaited_once()
        self.assertTrue(callback.answer.await_args.kwargs.get("show_alert"))
        # TRX minimum 10 + flat fee 2 = 12 needed right at selection.
        self.assertIn("12", callback.answer.await_args.args[0])
        callback.message.edit_text.assert_not_awaited()

    def test_withdraw_net_insufficient_for_route_alerts(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.handlers.user import crypto_withdraw

        order = []
        callback, state = self._entry_fakes("withdraw_net_USDT_ETH", order)
        stored = SimpleNamespace(lang_code="en", currency="USD")
        with (
            mock.patch.object(crypto_withdraw, "WITHDRAWALS_ENABLED", True),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=stored),
            ),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_one_balance_user",
                mock.AsyncMock(return_value=Decimal("1.5")),
            ),
        ):
            asyncio.run(crypto_withdraw.withdraw_entry(callback, state))
        callback.answer.assert_awaited_once()
        self.assertTrue(callback.answer.await_args.kwargs.get("show_alert"))
        # USDT minimum 1 + ETH-route fee 1 = 2 needed for this route.
        self.assertIn("2", callback.answer.await_args.args[0])
        callback.message.edit_text.assert_not_awaited()

    def test_withdraw_entry_disabled_alerts_without_edit(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.handlers.user import crypto_withdraw

        order = []
        callback, state = self._entry_fakes("withdraw_", order)
        stored = SimpleNamespace(lang_code="ru", currency="RUB")
        with (
            mock.patch.object(crypto_withdraw, "WITHDRAWALS_ENABLED", False),
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=stored),
            ),
        ):
            asyncio.run(crypto_withdraw.withdraw_entry(callback, state))
        callback.answer.assert_awaited_once()
        self.assertTrue(callback.answer.await_args.kwargs.get("show_alert"))
        callback.message.edit_text.assert_not_awaited()

    def test_deposit_selection_answers_first(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.handlers.user import crypto_deposit
        from src.system import wallet_hd

        order = []
        callback, _state = self._entry_fakes("deposit_TRX", order)
        stored = SimpleNamespace(lang_code="en", currency="USD")
        with (
            mock.patch.object(
                crypto_deposit.DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=stored),
            ),
            mock.patch.object(
                crypto_deposit.DExecute,
                "get_deposit_address",
                mock.AsyncMock(return_value="TAddress123"),
            ),
            mock.patch.object(
                wallet_hd,
                "enabled_deposit_networks",
                return_value=("TRON",),
            ),
        ):
            asyncio.run(crypto_deposit.selection_deposit(callback))
        self.assertEqual(order[0], "answer")
        self.assertIn("edit", order)

    def test_withdraw_handlers_use_shared_router(self):
        # Regression (the dead "Вывести" button): crypto_withdraw
        # created its own Router() that was never included in the
        # dispatcher, so withdraw_ callbacks reached no handler at
        # all and Telegram spun the button forever. Every module
        # must register on loader.router.
        from loader import router as shared_router
        from src.handlers.user import crypto_withdraw

        self.assertIs(crypto_withdraw.router, shared_router)

    def test_withdraw_entry_reachable_via_dispatcher(self):
        import loader
        from src.handlers.user import crypto_withdraw

        self.assertIsNotNone(crypto_withdraw.withdraw_entry)

        def collect(router, seen, found):
            if id(router) in seen:
                return
            seen.add(id(router))
            for obs_name in ("callback_query", "message"):
                obs = getattr(router, obs_name, None)
                for h in getattr(obs, "handlers", []) or []:
                    cb = getattr(h, "callback", None) or getattr(h, "handler", None)
                    found.add((obs_name, getattr(cb, "__name__", None)))
            for sub in getattr(router, "sub_routers", []) or []:
                collect(sub, seen, found)

        found = set()
        collect(loader.dp, set(), found)
        self.assertIn(("callback_query", "withdraw_entry"), found)
        self.assertIn(("message", "withdraw_amount"), found)
        self.assertIn(("message", "withdraw_address"), found)

    def test_withdraw_amount_command_escapes_flow(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.handlers.user import crypto_withdraw

        message = SimpleNamespace(
            text="/start",
            from_user=SimpleNamespace(id=USER_ID, language_code="en"),
            answer=mock.AsyncMock(),
        )
        state = SimpleNamespace(
            get_data=mock.AsyncMock(return_value={"coin": "USDT", "network": "TRON"}),
            clear=mock.AsyncMock(),
            update_data=mock.AsyncMock(),
            set_state=mock.AsyncMock(),
        )
        stored = SimpleNamespace(lang_code="en", currency="USD")
        with (
            mock.patch.object(
                crypto_withdraw.DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=stored),
            ),
            mock.patch.object(
                crypto_withdraw,
                "withdraw_coins_keyboard",
                mock.AsyncMock(return_value=object()),
            ),
        ):
            asyncio.run(crypto_withdraw.withdraw_amount(message, state))
        state.clear.assert_awaited_once()
        state.get_data.assert_not_awaited()
        message.answer.assert_awaited_once()

    def test_broadcast_tron_native_trx(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.system import withdrawal_worker as worker

        tron_addr = "TUEZSdKsoDHQMeZwihtdoBiN46zxhGWYdH"
        wallet = SimpleNamespace(
            hot_address=lambda coin, network: tron_addr,
            hot_privkey=lambda network: 12345,
        )
        w = SimpleNamespace(
            coin="TRX", network="TRON", amount=Decimal("50"), address=tron_addr
        )
        created = {"transaction": {"raw_data_hex": "ab" * 32, "txID": "native-trx-tx"}}
        posts = []

        async def _post(session, url, payload, headers=None):
            posts.append((url, payload))
            if url.endswith("createtransaction"):
                return created
            return {"result": {"result": True}}

        prepared = mock.AsyncMock()
        with (
            mock.patch.object(
                worker,
                "_get_json",
                mock.AsyncMock(return_value={"balance": 100_000_000_000}),
            ),
            mock.patch.object(worker, "_post_json", mock.AsyncMock(side_effect=_post)),
        ):
            txid = asyncio.run(worker._broadcast(None, wallet, w, on_prepared=prepared))
        self.assertEqual(txid, "native-trx-tx")
        prepared.assert_awaited_once_with("native-trx-tx")
        self.assertTrue(posts[0][0].endswith("createtransaction"))
        self.assertEqual(posts[0][1]["amount"], 50_000_000)

    def test_broadcast_usdc_erc20(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.system import withdrawal_worker as worker

        wallet = SimpleNamespace(
            hot_address=lambda coin, network: "0x" + "11" * 20,
            hot_privkey=lambda network: 1,
        )
        w = SimpleNamespace(
            coin="USDC",
            network="ETH",
            amount=Decimal("25"),
            address="0x" + "22" * 20,
        )

        async def _rpc(session, method, params, rpc_url=None):
            return {
                "eth_getTransactionCount": "0x5",
                "eth_gasPrice": "0x3b9aca00",
                "eth_chainId": "0x1",
                "eth_getBalance": "0x3635c9adc5dea00000",
                "eth_call": "0x" + format(10**12, "064x"),
                "eth_estimateGas": "0xb4b0",
                "eth_sendRawTransaction": "0x" + "cd" * 32,
            }[method]

        prepared = mock.AsyncMock()
        fee = mock.AsyncMock()
        with mock.patch.object(worker, "_rpc", mock.AsyncMock(side_effect=_rpc)):
            txid = asyncio.run(
                worker._broadcast(None, wallet, w, on_prepared=prepared, on_fee=fee)
            )
        self.assertEqual(txid, "0x" + "cd" * 32)  # node's hash wins
        prepared.assert_awaited_once()  # local hash recorded pre-send
        self.assertTrue(prepared.await_args.args[0].startswith("0x"))
        fee.assert_awaited_once()
        self.assertEqual(fee.await_args.args[1], "ETH")

    def test_broadcast_gram_ton(self):
        import asyncio
        import base64
        from types import SimpleNamespace
        from unittest import mock

        from src.system import withdrawal_worker as worker

        wallet = SimpleNamespace(
            hot_address=lambda coin, network: "UQBgH_09kE3RiGVVsWj84CeNQdlel3xPiVkXQ4HhyECGoczN",
            ton_hot_privkey=lambda: bytes(range(32)),
        )
        w = SimpleNamespace(
            coin="GRAM",
            network="TON",
            amount=Decimal("2.5"),
            address="UQDoZkmnwRDz4m4Y0NUCrkgI22GGPH9f2kWEKa4sJ6ZfU8IK",
        )
        posts = []

        async def _get(session, url, headers=None):
            if "runGetMethod" in url:
                return {"ok": True, "result": {"stack": [["num", "0x5"]]}}
            return {"accounts": [{"balance": "100000000000", "status": "active"}]}

        async def _post(session, url, payload, headers=None):
            posts.append((url, payload))
            if "runGetMethod" in url:
                return {"exit_code": 0, "stack": [{"type": "num", "value": "0x5"}]}
            return {"@type": "ok"}

        prepared = mock.AsyncMock()
        with (
            mock.patch.object(worker, "_get_json", mock.AsyncMock(side_effect=_get)),
            mock.patch.object(worker, "_post_json", mock.AsyncMock(side_effect=_post)),
        ):
            txid = asyncio.run(worker._broadcast(None, wallet, w, on_prepared=prepared))
        send_boc = [p for p in posts if p[0].endswith("/sendBoc")]
        self.assertTrue(send_boc)
        # sendBoc exists only on Toncenter API v2 (v3 has none).
        self.assertEqual(send_boc[0][0], "https://toncenter.com/api/v2/sendBoc")
        boc = base64.b64decode(send_boc[0][1]["boc"])
        self.assertTrue(boc.startswith(b"\xb5\xee\x9c\x72"))
        prepared.assert_awaited_once_with(txid)
        self.assertEqual(len(txid), 64)

    def test_ton_account_info_shapes(self):
        from src.system.withdrawal_worker import _ton_account_info

        acct = {"status": "active", "balance": "5"}
        self.assertEqual(_ton_account_info({"accounts": [acct]}), acct)
        self.assertIsNone(_ton_account_info({"accounts": []}))
        self.assertEqual(_ton_account_info([acct]), acct)
        self.assertIsNone(_ton_account_info([]))
        self.assertEqual(_ton_account_info(acct), acct)
        self.assertIsNone(_ton_account_info(None))

    def test_parse_ton_num_stack_shapes(self):
        from src.system.withdrawal_worker import _parse_ton_num_stack

        self.assertEqual(_parse_ton_num_stack([{"type": "num", "value": "0x2a"}]), 42)
        self.assertEqual(_parse_ton_num_stack([["num", "0x5"]]), 5)
        self.assertEqual(_parse_ton_num_stack([{"type": "num", "value": "7"}]), 7)
        self.assertEqual(_parse_ton_num_stack([{"type": "num", "value": 3}]), 3)
        self.assertIsNone(_parse_ton_num_stack([]))
        self.assertIsNone(_parse_ton_num_stack(None))
        self.assertIsNone(_parse_ton_num_stack([{"type": "num", "value": "zz"}]))

    def test_ton_seqno_uninitialized_wallet_skips_getmethod(self):
        import asyncio
        from unittest import mock

        from src.system import withdrawal_worker as worker

        get_calls = []

        async def _get(session, url, headers=None):
            get_calls.append(url)
            return {"accounts": [{"status": "uninitialized", "balance": "5000000000"}]}

        with (
            mock.patch.object(worker, "_get_json", mock.AsyncMock(side_effect=_get)),
            mock.patch.object(worker, "_post_json", mock.AsyncMock()) as post,
        ):
            seqno, balance = asyncio.run(
                worker._ton_seqno_and_balance(None, "UQHotWallet")
            )
        self.assertEqual(seqno, 0)
        self.assertEqual(balance, 5_000_000_000)
        post.assert_not_called()
        self.assertFalse(any("runGetMethod" in url for url in get_calls))

    def test_ton_seqno_v3_success_without_v2(self):
        import asyncio
        from unittest import mock

        from src.system import withdrawal_worker as worker

        get_calls = []

        async def _get(session, url, headers=None):
            get_calls.append(url)
            return {"accounts": [{"status": "active", "balance": "9000000000"}]}

        async def _post(session, url, payload, headers=None):
            return {"exit_code": 0, "stack": [{"type": "num", "value": "0x2a"}]}

        with (
            mock.patch.object(worker, "_get_json", mock.AsyncMock(side_effect=_get)),
            mock.patch.object(worker, "_post_json", mock.AsyncMock(side_effect=_post)),
        ):
            seqno, balance = asyncio.run(
                worker._ton_seqno_and_balance(None, "UQHotWallet")
            )
        self.assertEqual(seqno, 42)
        self.assertEqual(balance, 9_000_000_000)
        self.assertFalse(any("api/v2" in url for url in get_calls))

    def test_ton_seqno_v2_fallback_after_v3_error(self):
        import asyncio
        from unittest import mock

        from src.system import withdrawal_worker as worker

        async def _get(session, url, headers=None):
            if "runGetMethod" in url:
                return {"ok": True, "result": {"stack": [["num", "0x7"]]}}
            return {"accounts": [{"status": "active", "balance": "9000000000"}]}

        with (
            mock.patch.object(worker, "_get_json", mock.AsyncMock(side_effect=_get)),
            mock.patch.object(
                worker,
                "_post_json",
                mock.AsyncMock(
                    side_effect=worker.ChainApiError(
                        "POST https://toncenter.com/api/v3/runGetMethod -> HTTP 429"
                    )
                ),
            ),
        ):
            seqno, balance = asyncio.run(
                worker._ton_seqno_and_balance(None, "UQHotWallet")
            )
        self.assertEqual(seqno, 7)
        self.assertEqual(balance, 9_000_000_000)

    def test_ton_seqno_minus13_exit_means_undeployed(self):
        # Toncenter answers get-methods on an uninitialized account
        # with exit_code -13 and a constant junk stack number
        # (0x14c97); that must read as seqno 0, never as the junk.
        import asyncio
        from unittest import mock

        from src.system import withdrawal_worker as worker

        async def _get(session, url, headers=None):
            return None  # accounts lookup rate-limited (HTTP 429)

        async def _post(session, url, payload, headers=None):
            return {
                "gas_used": 0,
                "exit_code": -13,
                "stack": [{"type": "num", "value": "0x14c97"}],
            }

        with (
            mock.patch.object(worker, "_get_json", mock.AsyncMock(side_effect=_get)),
            mock.patch.object(worker, "_post_json", mock.AsyncMock(side_effect=_post)),
        ):
            seqno, balance = asyncio.run(
                worker._ton_seqno_and_balance(None, "UQHotWallet")
            )
        self.assertEqual(seqno, 0)
        self.assertIsNone(balance)

    def test_ton_seqno_v2_minus13_means_undeployed(self):
        import asyncio
        from unittest import mock

        from src.system import withdrawal_worker as worker

        async def _get(session, url, headers=None):
            if "runGetMethod" in url:
                return {
                    "ok": True,
                    "result": {
                        "exit_code": -13,
                        "stack": [["num", "0x14c97"]],
                    },
                }
            return None

        with (
            mock.patch.object(worker, "_get_json", mock.AsyncMock(side_effect=_get)),
            mock.patch.object(
                worker,
                "_post_json",
                mock.AsyncMock(
                    side_effect=worker.ChainApiError(
                        "POST https://toncenter.com/api/v3/runGetMethod -> HTTP 429"
                    )
                ),
            ),
        ):
            seqno, balance = asyncio.run(
                worker._ton_seqno_and_balance(None, "UQHotWallet")
            )
        self.assertEqual(seqno, 0)
        self.assertIsNone(balance)

    def test_ton_seqno_failure_reports_http_error(self):
        import asyncio
        from unittest import mock

        from src.system import withdrawal_worker as worker

        async def _get(session, url, headers=None):
            if "runGetMethod" in url:
                return None  # HTTP error swallowed by _get_json (e.g. 429)
            return {"accounts": [{"status": "active", "balance": "9000000000"}]}

        with (
            mock.patch.object(worker, "_get_json", mock.AsyncMock(side_effect=_get)),
            mock.patch.object(
                worker,
                "_post_json",
                mock.AsyncMock(
                    side_effect=worker.ChainApiError(
                        "POST https://toncenter.com/api/v3/runGetMethod -> HTTP 429: {}"
                    )
                ),
            ),
        ):
            with self.assertRaises(worker.ChainApiError) as ctx:
                asyncio.run(worker._ton_seqno_and_balance(None, "UQHotWallet"))
        self.assertIn("429", str(ctx.exception))

    def test_post_json_4xx_is_definitive_rejection(self):
        import asyncio

        from src.system import withdrawal_worker as worker

        class _Resp:
            def __init__(self, status):
                self.status = status

            async def json(self, content_type=None):
                return {"error": "x"}

            async def text(self):
                return '{"error": "x"}'

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        class _Session:
            def __init__(self, status):
                self._status = status

            def post(self, url, json=None, headers=None, timeout=None):
                return _Resp(self._status)

        with self.assertRaises(worker.BroadcastRejected):
            asyncio.run(worker._post_json(_Session(405), "https://example.com", {}))
        with self.assertRaises(worker.ChainApiError) as ctx:
            asyncio.run(worker._post_json(_Session(500), "https://example.com", {}))
        self.assertNotIsInstance(ctx.exception, worker.BroadcastRejected)

    def test_ton_never_sent_only_when_seqno_zero(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.system import withdrawal_worker as worker

        wallet = SimpleNamespace(hot_address=lambda c, n: "UQHot")
        gram = SimpleNamespace(coin="GRAM", network="TON")
        btc = SimpleNamespace(coin="BTC", network="BTC")
        with mock.patch.object(
            worker, "_ton_seqno_and_balance", mock.AsyncMock(return_value=(0, 5))
        ):
            self.assertTrue(asyncio.run(worker._ton_never_sent(None, wallet, gram)))
            self.assertFalse(asyncio.run(worker._ton_never_sent(None, wallet, btc)))
        with mock.patch.object(
            worker, "_ton_seqno_and_balance", mock.AsyncMock(return_value=(7, 5))
        ):
            self.assertFalse(asyncio.run(worker._ton_never_sent(None, wallet, gram)))
        with mock.patch.object(
            worker,
            "_ton_seqno_and_balance",
            mock.AsyncMock(side_effect=worker.ChainApiError("boom")),
        ):
            self.assertFalse(asyncio.run(worker._ton_never_sent(None, wallet, gram)))
        self.assertFalse(asyncio.run(worker._ton_never_sent(None, None, gram)))

    def test_ton_seqno_balance_zero_when_account_absent(self):
        import asyncio
        from unittest import mock

        from src.system import withdrawal_worker as worker

        async def _get(session, url, headers=None):
            return {"accounts": []}

        async def _post(session, url, payload, headers=None):
            return {"exit_code": 0, "stack": [{"type": "num", "value": "0x3"}]}

        with (
            mock.patch.object(worker, "_get_json", mock.AsyncMock(side_effect=_get)),
            mock.patch.object(worker, "_post_json", mock.AsyncMock(side_effect=_post)),
        ):
            seqno, balance = asyncio.run(
                worker._ton_seqno_and_balance(None, "UQHotWallet")
            )
        self.assertEqual(seqno, 3)
        self.assertEqual(balance, 0)

    def test_ton_seqno_balance_unknown_on_http_failure(self):
        import asyncio
        from unittest import mock

        from src.system import withdrawal_worker as worker

        async def _get(session, url, headers=None):
            return None  # HTTP error (e.g. 429) inside _get_json

        async def _post(session, url, payload, headers=None):
            return {"exit_code": 0, "stack": [{"type": "num", "value": "0x2a"}]}

        with (
            mock.patch.object(worker, "_get_json", mock.AsyncMock(side_effect=_get)),
            mock.patch.object(worker, "_post_json", mock.AsyncMock(side_effect=_post)),
        ):
            seqno, balance = asyncio.run(
                worker._ton_seqno_and_balance(None, "UQHotWallet")
            )
        self.assertEqual(seqno, 42)
        self.assertIsNone(balance)

    def test_broadcast_ton_unknown_balance_does_not_send(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.system import withdrawal_worker as worker

        wallet = SimpleNamespace(
            hot_address=lambda coin, network: "UQHotWallet",
            ton_hot_privkey=lambda: bytes(range(32)),
        )
        w = SimpleNamespace(
            coin="GRAM",
            network="TON",
            amount=Decimal("1"),
            address="UQDoZkmnwRDz4m4Y0NUCrkgI22GGPH9f2kWEKa4sJ6ZfU8IK",
        )
        with (
            mock.patch.object(
                worker,
                "_ton_seqno_and_balance",
                mock.AsyncMock(return_value=(0, None)),
            ),
            mock.patch.object(worker, "_post_json", mock.AsyncMock()) as post,
        ):
            with self.assertRaises(worker.ChainApiError):
                asyncio.run(worker._broadcast_ton(None, wallet, w))
        post.assert_not_called()

    def test_ton_balance_v2_fallback_when_v3_accounts_fails(self):
        import asyncio
        from unittest import mock

        from src.system import withdrawal_worker as worker

        async def _get(session, url, headers=None):
            if "getAddressBalance" in url:
                return {"ok": True, "result": "2500000000"}
            return None  # v3 accounts lookup failed (HTTP 429)

        async def _post(session, url, payload, headers=None):
            return {"exit_code": 0, "stack": [{"type": "num", "value": "0x2a"}]}

        with (
            mock.patch.object(worker, "_get_json", mock.AsyncMock(side_effect=_get)),
            mock.patch.object(worker, "_post_json", mock.AsyncMock(side_effect=_post)),
        ):
            seqno, balance = asyncio.run(
                worker._ton_seqno_and_balance(None, "UQHotWallet")
            )
        self.assertEqual(seqno, 42)
        self.assertEqual(balance, 2_500_000_000)

    def test_broadcast_ton_retries_unknown_balance_once(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.system import withdrawal_worker as worker

        wallet = SimpleNamespace(
            hot_address=lambda coin, network: (
                "UQBgH_09kE3RiGVVsWj84CeNQdlel3xPiVkXQ4HhyECGoczN"
            ),
            ton_hot_privkey=lambda: bytes(range(32)),
        )
        w = SimpleNamespace(
            coin="GRAM",
            network="TON",
            amount=Decimal("1"),
            address="UQDoZkmnwRDz4m4Y0NUCrkgI22GGPH9f2kWEKa4sJ6ZfU8IK",
        )
        read = mock.AsyncMock(side_effect=[(0, None), (0, 5_000_000_000)])
        with (
            mock.patch.object(worker, "_ton_seqno_and_balance", read),
            mock.patch.object(worker, "_post_json", mock.AsyncMock()) as post,
            mock.patch.object(asyncio, "sleep", mock.AsyncMock()),
        ):
            txid = asyncio.run(worker._broadcast_ton(None, wallet, w))
        self.assertEqual(len(txid), 64)
        self.assertEqual(read.await_count, 2)
        post.assert_awaited_once()

    def test_toncenter_key_ok(self):
        import asyncio
        from unittest import mock

        from src.system import deposit_monitor

        class _Resp:
            def __init__(self, status):
                self.status = status

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

        class _Session:
            def __init__(self, status):
                self.status = status
                self.headers = "unset"

            def get(self, url, headers=None, timeout=None):
                self.headers = headers
                return _Resp(self.status)

        async def _run(status, key="abc"):
            session = _Session(status)
            with (
                mock.patch.object(deposit_monitor, "TONCENTER_API_KEY", key),
                mock.patch.object(deposit_monitor, "_ton_key_rejected", False),
            ):
                ok = await deposit_monitor.toncenter_key_ok(session)
                return ok, deposit_monitor._ton_headers(), session.headers

        # Accepted key: probe sends it, later calls keep sending it.
        ok, headers, sent = asyncio.run(_run(200))
        self.assertTrue(ok)
        self.assertEqual(headers, {"X-API-Key": "abc"})
        self.assertEqual(sent, {"X-API-Key": "abc"})
        # Definitive 401: key dropped, calls go anonymous from now on.
        ok, headers, sent = asyncio.run(_run(401))
        self.assertFalse(ok)
        self.assertIsNone(headers)
        self.assertEqual(sent, {"X-API-Key": "abc"})
        # Transient failure (5xx): reported, but the key is kept.
        ok, headers, sent = asyncio.run(_run(500))
        self.assertFalse(ok)
        self.assertEqual(headers, {"X-API-Key": "abc"})
        # No key configured: fine, and no probe request is made.
        ok, headers, sent = asyncio.run(_run(401, key=None))
        self.assertTrue(ok)
        self.assertIsNone(headers)
        self.assertEqual(sent, "unset")

    def test_toncenter_key_cleaning_and_fingerprint(self):
        from unittest import mock

        from src.settings.config import _clean_api_key
        from src.system import deposit_monitor

        self.assertIsNone(_clean_api_key(None))
        self.assertIsNone(_clean_api_key("  "))
        self.assertEqual(_clean_api_key(' "abc def" '), "abcdef")
        self.assertEqual(_clean_api_key("'abc'"), "abc")

        key = "d11a7f" + "0" * 52 + "2060cd"
        self.assertEqual(len(key), 64)
        with mock.patch.object(deposit_monitor, "TONCENTER_API_KEY", key):
            self.assertEqual(
                deposit_monitor.toncenter_key_fingerprint(),
                "len=64 d11a7f..2060cd",
            )
        with mock.patch.object(deposit_monitor, "TONCENTER_API_KEY", None):
            self.assertIsNone(deposit_monitor.toncenter_key_fingerprint())

    def test_outcome_ton_completed_pending_failed(self):
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from src.system import withdrawal_worker as worker

        wallet = SimpleNamespace(hot_address=lambda coin, network: "UQHot")
        w = SimpleNamespace(id=1, coin="GRAM", network="TON", txid="ab" * 32)

        async def _run(payload):
            with (
                mock.patch.object(
                    worker, "_get_json", mock.AsyncMock(return_value=payload)
                ),
                mock.patch.object(
                    worker, "_record_network_fee", mock.AsyncMock()
                ) as record_fee,
            ):
                outcome = await worker._outcome_ton(None, w, wallet)
            return outcome, record_fee

        found = {
            "transactions": [
                {
                    "in_msg": {"hash": "AB" * 32},
                    "total_fees": "15000000",
                    "description": {},
                }
            ]
        }
        outcome, record_fee = asyncio.run(_run(found))
        self.assertEqual(outcome, "completed")
        record_fee.assert_awaited_once()
        self.assertEqual(record_fee.await_args.args[1], Decimal("0.015"))
        self.assertEqual(record_fee.await_args.args[2], "GRAM")

        outcome, _record_fee = asyncio.run(_run({"transactions": []}))
        self.assertEqual(outcome, "pending")

        aborted = {
            "transactions": [
                {
                    "in_msg": {"hash": "ab" * 32},
                    "description": {"aborted": True},
                }
            ]
        }
        outcome, _record_fee = asyncio.run(_run(aborted))
        self.assertEqual(outcome, "failed")

    def test_env_bool_flag_spellings(self):
        import os
        from unittest import mock

        from src.settings import config

        for raw in ("true", "True", " TRUE ", "1", "yes", "on"):
            with mock.patch.dict(os.environ, {"WITHDRAWALS_ENABLED": raw}):
                self.assertTrue(config._env_bool("WITHDRAWALS_ENABLED"), raw)
        for raw in ("false", "0", "no", "off", "", "enabled"):
            with mock.patch.dict(os.environ, {"WITHDRAWALS_ENABLED": raw}):
                self.assertFalse(config._env_bool("WITHDRAWALS_ENABLED"), raw)
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(config._env_bool("WITHDRAWALS_ENABLED"))

    def test_admin_hotwallet_command_registered(self):
        from src.handlers.user.admin import router

        self.assertGreaterEqual(len(router.message.handlers), 4)


if __name__ == "__main__":
    unittest.main()
