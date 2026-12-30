"""Sweeps: main-wallet derivation, source-key signing, repo lifecycle.

Sweeps consolidate per-user deposit-address balances into the main
wallet (BIP44 account 2). Tests cover derivation isolation, the
spend-all BTC builder, balance parsers used by discovery, config
defaults, and the sweep state machine incl. in-flight dedupe.
Broadcasting is exercised against the pure builders (no live
network in tests).
"""

import os
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from src.settings.config import (
    SWEEP_GAS_TOPUP_BNB,
    SWEEP_GAS_TOPUP_ETH,
    SWEEP_INTERVAL_SECONDS,
    SWEEP_MIN_BTC,
    SWEEP_MIN_ETH,
    SWEEP_MIN_LTC,
    SWEEP_MIN_TRX,
    SWEEP_MIN_USDC,
    SWEEP_MIN_USDT,
    SWEEP_MIN_USDT_BSC,
    SWEEP_MIN_XAUT,
    SWEEPS_ENABLED,
)
from src.system import chain_signing, sweep_worker, wallet_hd
from src.system.deposit_monitor import USDT_TRON_CONTRACT
from src.system.sweep_worker import (
    _btc_utxo_total,
    _tron_token_balance,
    _tron_usdt_balance,
)
from tests.dbsupport import AsyncDbTestCase

MNEMONIC = " ".join(["abandon"] * 11 + ["about"])
MAIN_BTC = None  # filled from wallet in setUp helpers


def _ecdsa_verify(priv, digest, r, s):
    z = int.from_bytes(digest, "big")
    winv = pow(s, -1, wallet_hd._N)
    point = wallet_hd._point_add(
        wallet_hd._point_mul((z * winv) % wallet_hd._N),
        wallet_hd._point_mul((r * winv) % wallet_hd._N, wallet_hd._point_mul(priv)),
    )
    return point is not None and point[0] % wallet_hd._N == r


class MainWalletDerivationTests(unittest.TestCase):
    def setUp(self):
        self.wallet = wallet_hd.HdWallet(MNEMONIC)

    def test_main_addresses_distinct_from_user_and_hot(self):
        main_btc = self.wallet.main_address("BTC", "BTC")
        main_tron = self.wallet.main_address("USDT", "TRON")
        main_eth = self.wallet.main_address("ETH", "ETH")
        main_ltc = self.wallet.main_address("LTC", "LTC")
        main_gram = self.wallet.main_address("GRAM", "TON")
        others = {
            self.wallet.address("BTC", "BTC", 0),
            self.wallet.address("BTC", "BTC", 1),
            self.wallet.address("USDT", "TRON", 0),
            self.wallet.address("ETH", "ETH", 0),
            self.wallet.hot_address("BTC", "BTC"),
            self.wallet.hot_address("USDT", "TRON"),
            self.wallet.hot_address("ETH", "ETH"),
            self.wallet.address("LTC", "LTC", 0),
            self.wallet.hot_address("LTC", "LTC"),
            self.wallet.address("GRAM", "TON", 0),
            self.wallet.hot_address("GRAM", "TON"),
        }
        mains = {main_btc, main_tron, main_eth, main_ltc, main_gram}
        self.assertEqual(len(mains), 5)
        self.assertTrue(mains.isdisjoint(others))

    def test_main_addresses_valid(self):
        self.assertTrue(
            chain_signing.validate_address(
                "BTC", self.wallet.main_address("BTC", "BTC")
            )
        )
        self.assertTrue(
            chain_signing.validate_address(
                "TRON", self.wallet.main_address("USDT", "TRON")
            )
        )
        self.assertTrue(
            chain_signing.validate_address(
                "ETH", self.wallet.main_address("ETH", "ETH")
            )
        )
        self.assertTrue(
            chain_signing.validate_address(
                "LTC", self.wallet.main_address("LTC", "LTC")
            )
        )
        self.assertTrue(
            chain_signing.validate_address(
                "TON", self.wallet.main_address("GRAM", "TON")
            )
        )

    def test_main_privkey_matches_address(self):
        self.assertEqual(
            wallet_hd._eth_address(self.wallet.main_privkey("ETH")),
            self.wallet.main_address("ETH", "ETH"),
        )
        self.assertEqual(
            wallet_hd._btc_address(self.wallet.main_privkey("BTC")),
            self.wallet.main_address("BTC", "BTC"),
        )
        self.assertEqual(
            wallet_hd._ltc_address(self.wallet.main_privkey("LTC")),
            self.wallet.main_address("LTC", "LTC"),
        )


class UserPrivkeyTests(unittest.TestCase):
    def setUp(self):
        self.wallet = wallet_hd.HdWallet(MNEMONIC)

    def test_user_privkey_derives_the_deposit_address(self):
        self.assertEqual(
            wallet_hd._btc_address(self.wallet.user_privkey("BTC", 0)),
            self.wallet.address("BTC", "BTC", 0),
        )
        self.assertEqual(
            wallet_hd._tron_address(self.wallet.user_privkey("TRON", 3)),
            self.wallet.address("USDT", "TRON", 3),
        )
        self.assertEqual(
            wallet_hd._eth_address(self.wallet.user_privkey("ETH", 2)),
            self.wallet.address("ETH", "ETH", 2),
        )
        self.assertEqual(
            wallet_hd._ltc_address(self.wallet.user_privkey("LTC", 4)),
            self.wallet.address("LTC", "LTC", 4),
        )
        self.assertEqual(
            wallet_hd._ton_address(self.wallet.ton_user_privkey(3)),
            self.wallet.address("GRAM", "TON", 3),
        )


class BtcSpendAllTests(unittest.TestCase):
    def setUp(self):
        self.wallet = wallet_hd.HdWallet(MNEMONIC)
        self.priv = self.wallet.user_privkey("BTC", 0)
        self.dest = self.wallet.main_address("BTC", "BTC")

    def test_spend_all_selects_every_utxo(self):
        utxos = [
            {"txid": "aa" * 32, "vout": 0, "value": 50000},
            {"txid": "bb" * 32, "vout": 1, "value": 80000},
            {"txid": "cc" * 32, "vout": 2, "value": 30000},
        ]
        built = chain_signing.build_btc_tx(
            self.priv, utxos, self.dest, None, 10, spend_all=True
        )
        self.assertEqual(len(built["inputs"]), 3)
        self.assertEqual(len(built["signatures"]), 3)
        self.assertGreater(built["fee_sat"], 0)
        for digest, r, s in built["signatures"]:
            self.assertTrue(_ecdsa_verify(self.priv, digest, r, s))

    def test_spend_all_fee_exceeds_total(self):
        with self.assertRaises(chain_signing.InsufficientFunds):
            chain_signing.build_btc_tx(
                self.priv,
                [{"txid": "aa" * 32, "vout": 0, "value": 100}],
                self.dest,
                None,
                1000,
                spend_all=True,
            )

    def test_normal_build_unchanged(self):
        built = chain_signing.build_btc_tx(
            self.priv,
            [{"txid": "aa" * 32, "vout": 0, "value": 100000}],
            self.dest,
            40000,
            10,
        )
        self.assertEqual(len(built["inputs"]), 1)
        self.assertGreater(built["fee_sat"], 0)


class BalanceParserTests(unittest.TestCase):
    def test_tron_usdt_balance(self):
        account = {
            "balance": 123,
            "trc20": [
                {"TOTHER": "999"},
                {USDT_TRON_CONTRACT: "25000000"},
            ],
        }
        self.assertEqual(_tron_usdt_balance(account), 25_000_000)
        self.assertEqual(_tron_usdt_balance({"balance": 1}), 0)
        self.assertEqual(_tron_usdt_balance({"trc20": []}), 0)
        self.assertEqual(_tron_token_balance(account, USDT_TRON_CONTRACT), 25_000_000)
        self.assertEqual(_tron_token_balance(account, "TUnknownContract"), 0)

    def test_btc_utxo_total(self):
        self.assertEqual(
            _btc_utxo_total([{"value": 5}, {"value": 7}, {"value": 0}]), 12
        )
        self.assertEqual(_btc_utxo_total([]), 0)


class SweepConfigTests(unittest.TestCase):
    def test_defaults(self):
        self.assertFalse(SWEEPS_ENABLED)  # env unset in the test process
        self.assertEqual(SWEEP_MIN_BTC, Decimal("0.001"))
        self.assertEqual(SWEEP_MIN_USDT, Decimal("50"))
        self.assertEqual(SWEEP_MIN_USDT_BSC, Decimal("1"))
        self.assertEqual(SWEEP_GAS_TOPUP_BNB, Decimal("0.001"))
        self.assertEqual(SWEEP_GAS_TOPUP_ETH, Decimal("0.001"))
        self.assertEqual(SWEEP_MIN_ETH, Decimal("0.02"))
        self.assertEqual(SWEEP_MIN_LTC, Decimal("0.1"))
        self.assertEqual(SWEEP_MIN_TRX, Decimal("10"))
        self.assertEqual(SWEEP_MIN_USDC, Decimal("50"))
        self.assertEqual(SWEEP_MIN_XAUT, Decimal("0.01"))
        self.assertGreater(SWEEP_INTERVAL_SECONDS, 0)


class TronEthCandidateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.wallet = wallet_hd.HdWallet(MNEMONIC)

    async def test_tron_candidates_leave_fee_reserve_for_native_sweep(self):
        addr = self.wallet.address("TRX", "TRON", 0)
        account = {
            "balance": 40_000_000,  # 40 TRX
            "trc20": [{USDT_TRON_CONTRACT: "60000000"}],  # 60 USDT
        }
        row = (42, "TRX", "TRON", addr, 0)
        with mock.patch.object(
            sweep_worker, "_get_json", mock.AsyncMock(return_value=account)
        ):
            usdt_cand, trx_cand = await sweep_worker._tron_candidates(
                None, self.wallet, row
            )
        self.assertEqual(usdt_cand[0], "USDT")
        self.assertEqual(usdt_cand[5], Decimal("60"))
        self.assertEqual(trx_cand[0], "TRX")
        # 40 TRX on-chain minus the 15 TRX fee reserve.
        self.assertEqual(trx_cand[5], Decimal("25"))
        self.assertEqual(trx_cand[6], self.wallet.main_address("TRX", "TRON"))

    async def test_tron_native_broadcast_sends_balance_minus_reserve(self):
        addr = self.wallet.address("TRX", "TRON", 0)
        dest = self.wallet.main_address("TRX", "TRON")
        sweep = SimpleNamespace(
            coin="TRX",
            network="TRON",
            from_address=addr,
            from_index=0,
            to_address=dest,
        )
        calls = []

        async def fake_post(session, url, payload, headers=None):
            calls.append((url, payload))
            if "createtransaction" in url:
                return {
                    "result": {"result": True},
                    "transaction": {"raw_data_hex": "abcd", "txID": "txtrx"},
                }
            return {"result": {"result": True}}

        with (
            mock.patch.object(
                sweep_worker,
                "_get_json",
                mock.AsyncMock(return_value={"balance": 40_000_000}),
            ),
            mock.patch.object(sweep_worker, "_post_json", fake_post),
        ):
            txid = await sweep_worker._broadcast_tron_native(None, self.wallet, sweep)
        self.assertEqual(txid, "txtrx")
        self.assertEqual(calls[0][1]["amount"], 25_000_000)

    async def test_eth_candidates_include_registered_tokens(self):
        addr = self.wallet.address("ETH", "ETH", 0)
        balances = {
            sweep_worker.ETH_TOKEN_CONTRACTS["USDT"]: 60_000_000,
            sweep_worker.ETH_TOKEN_CONTRACTS["USDC"]: 10_000_000,
            sweep_worker.ETH_TOKEN_CONTRACTS["XAUT"]: 20_000,
        }

        async def fake_rpc(session, method, params, rpc_url=None):
            if method == "eth_getBalance":
                return hex(10**18)
            return hex(balances[params[0]["to"]])

        row = (42, "ETH", "ETH", addr, 0)
        with mock.patch.object(sweep_worker, "_rpc", fake_rpc):
            token_cands, eth_cand = await sweep_worker._eth_candidates(
                None, self.wallet, row
            )
        # USDC (10) is below its 50 minimum; USDT and XAUT qualify.
        self.assertEqual([c[0] for c in token_cands], ["USDT", "XAUT"])
        self.assertEqual(token_cands[0][5], Decimal("60"))
        self.assertEqual(token_cands[1][5], Decimal("0.02"))
        self.assertEqual(eth_cand[0], "ETH")
        self.assertEqual(eth_cand[5], Decimal("1"))

    async def test_eth_candidates_refill_gas_when_source_empty(self):
        addr = self.wallet.address("ETH", "ETH", 0)
        sent = []

        async def fake_rpc(session, method, params, rpc_url=None):
            if method == "eth_getBalance":
                return hex(0) if params[0] == addr else hex(10**18)
            if method == "eth_call":
                return hex(60_000_000)  # 60 USDT at the source
            if method == "eth_gasPrice":
                return hex(20_000_000_000)
            if method == "eth_getTransactionCount":
                return hex(3)
            if method == "eth_chainId":
                return hex(1)
            if method == "eth_sendRawTransaction":
                sent.append(params)
                return hex(512)
            raise AssertionError(method)

        sweep_worker._gas_topup_attempted_at.clear()
        row = (42, "ETH", "ETH", addr, 0)
        with mock.patch.object(sweep_worker, "_rpc", fake_rpc):
            token_cands, eth_cand = await sweep_worker._eth_candidates(
                None, self.wallet, row
            )
        self.assertEqual(token_cands, [])
        self.assertIsNone(eth_cand)
        self.assertEqual(len(sent), 1)


class TonSweepTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.wallet = wallet_hd.HdWallet(MNEMONIC)

    def test_ton_sweep_amount_min_and_reserve(self):
        from src.system.sweep_worker import _ton_sweep_amount

        self.assertIsNone(_ton_sweep_amount(None))
        # 1.04 - 0.05 reserve = 0.99 < SWEEP_MIN_GRAM (1): dust stays.
        self.assertIsNone(_ton_sweep_amount(Decimal("1.04")))
        self.assertEqual(_ton_sweep_amount(Decimal("1.05")), Decimal("1"))
        self.assertEqual(_ton_sweep_amount(Decimal("100")), Decimal("99.95"))

    async def test_ton_candidate_targets_hot_wallet(self):
        addr = self.wallet.address("GRAM", "TON", 0)
        row = (42, "GRAM", "TON", addr, 0)
        with mock.patch.object(
            sweep_worker,
            "get_ton_balance",
            mock.AsyncMock(return_value=Decimal("10")),
        ):
            cand = await sweep_worker._ton_candidate(None, self.wallet, row)
        self.assertEqual(cand[0], "GRAM")
        self.assertEqual(cand[1], "TON")
        self.assertEqual(cand[5], Decimal("9.95"))
        self.assertEqual(cand[6], self.wallet.hot_address("GRAM", "TON"))

    async def test_ton_candidate_below_minimum(self):
        addr = self.wallet.address("GRAM", "TON", 0)
        row = (42, "GRAM", "TON", addr, 0)
        with mock.patch.object(
            sweep_worker,
            "get_ton_balance",
            mock.AsyncMock(return_value=Decimal("0.5")),
        ):
            with self.assertLogs("src.system.sweep_worker", level="INFO") as logs:
                cand = await sweep_worker._ton_candidate(None, self.wallet, row)
        self.assertIsNone(cand)
        self.assertTrue(any("below minimum" in line for line in logs.output))

    async def test_ton_candidate_unreadable_balance_logs_warning(self):
        addr = self.wallet.address("GRAM", "TON", 0)
        row = (42, "GRAM", "TON", addr, 0)
        with mock.patch.object(
            sweep_worker,
            "get_ton_balance",
            mock.AsyncMock(return_value=None),
        ):
            with self.assertLogs("src.system.sweep_worker", level="WARNING") as logs:
                cand = await sweep_worker._ton_candidate(None, self.wallet, row)
        self.assertIsNone(cand)
        self.assertTrue(any("could not be read" in line for line in logs.output))

    async def test_ton_broadcast_sends_to_hot_via_v2_sendboc(self):
        import base64

        source = self.wallet.address("GRAM", "TON", 0)
        hot = self.wallet.hot_address("GRAM", "TON")
        sweep = SimpleNamespace(
            coin="GRAM",
            network="TON",
            from_address=source,
            from_index=0,
            to_address=hot,
            amount=Decimal("2.95"),
        )
        calls = []

        async def fake_post(session, url, payload, headers=None):
            calls.append((url, payload))
            return {}

        with (
            mock.patch.object(
                sweep_worker,
                "_ton_seqno_and_balance",
                mock.AsyncMock(return_value=(0, 3_000_000_000)),
            ),
            mock.patch.object(sweep_worker, "_post_json", fake_post),
        ):
            txid = await sweep_worker._broadcast_ton(None, self.wallet, sweep)
        self.assertEqual(len(txid), 64)
        int(txid, 16)  # hex message hash
        self.assertEqual(calls[0][0], "https://toncenter.com/api/v2/sendBoc")
        self.assertTrue(base64.b64decode(calls[0][1]["boc"]))

    async def test_ton_broadcast_trims_amount_to_balance_minus_reserve(self):
        source = self.wallet.address("GRAM", "TON", 0)
        hot = self.wallet.hot_address("GRAM", "TON")
        sweep = SimpleNamespace(
            coin="GRAM",
            network="TON",
            from_address=source,
            from_index=0,
            to_address=hot,
            amount=Decimal("1.95"),
        )
        captured = {}

        def fake_build(
            priv_seed,
            from_address,
            to_address,
            amount_nano,
            seqno,
            valid_until,
            send_mode=3,
        ):
            captured.update(
                priv_seed=priv_seed,
                from_address=from_address,
                to_address=to_address,
                amount_nano=amount_nano,
                seqno=seqno,
            )
            return b"\x00\x01", "ab" * 32

        with (
            mock.patch.object(
                sweep_worker,
                "_ton_seqno_and_balance",
                mock.AsyncMock(return_value=(7, 1_200_000_000)),
            ),
            mock.patch.object(chain_signing, "build_ton_wallet_transfer", fake_build),
            mock.patch.object(
                sweep_worker, "_post_json", mock.AsyncMock(return_value={})
            ),
        ):
            txid = await sweep_worker._broadcast_ton(None, self.wallet, sweep)
        self.assertEqual(txid, "ab" * 32)
        # Balance 1.2 GRAM minus the 0.05 reserve, not the stale 1.95.
        self.assertEqual(captured["amount_nano"], 1_150_000_000)
        self.assertEqual(captured["seqno"], 7)
        self.assertEqual(captured["from_address"], source)
        self.assertEqual(captured["to_address"], hot)
        self.assertEqual(captured["priv_seed"], self.wallet.ton_user_privkey(0))

    async def test_ton_sweep_outcome_completed_failed_pending(self):
        txid = "ab" * 32
        sweep = SimpleNamespace(
            coin="GRAM",
            network="TON",
            from_address=self.wallet.address("GRAM", "TON", 0),
            txid=txid,
        )

        def payload(hash_value, aborted=False):
            return {
                "transactions": [
                    {
                        "in_msg": {"hash": hash_value},
                        "description": {"aborted": aborted},
                    }
                ]
            }

        with mock.patch.object(
            sweep_worker,
            "_get_json",
            mock.AsyncMock(return_value=payload("cd" * 32)),
        ):
            self.assertEqual(
                await sweep_worker._outcome_ton_sweep(None, sweep), "pending"
            )
        with mock.patch.object(
            sweep_worker,
            "_get_json",
            mock.AsyncMock(return_value=payload(txid)),
        ):
            self.assertEqual(
                await sweep_worker._outcome_ton_sweep(None, sweep), "completed"
            )
        with mock.patch.object(
            sweep_worker,
            "_get_json",
            mock.AsyncMock(return_value=payload(txid, aborted=True)),
        ):
            self.assertEqual(
                await sweep_worker._outcome_ton_sweep(None, sweep), "failed"
            )


class SweepRepoTests(AsyncDbTestCase):
    FROM_ADDR = "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"
    TO_ADDR = "bc1qmainwalletplaceholderaaaaaaaaaaaaaaaaaaa"

    def _create(self, **overrides):
        from src.database.dbase import DExecute

        kwargs = dict(
            coin="BTC",
            network="BTC",
            from_address=self.FROM_ADDR,
            from_index=0,
            id_user=910003,
            to_address=self.TO_ADDR,
            amount=Decimal("0.01"),
        )
        kwargs.update(overrides)
        return DExecute.create_sweep(**kwargs)

    async def test_create_dedupes_in_flight(self):
        sid = await self._create()
        self.assertIsNotNone(sid)
        # second sweep for the same source while in flight -> None
        self.assertIsNone(await self._create())
        # different network from same address is a different sweep
        other = await self._create(
            coin="USDT", network="ETH", from_address="0x" + "ab" * 20
        )
        self.assertIsNotNone(other)

    async def test_state_machine(self):
        from src.database.dbase import DExecute

        sid = await self._create()
        self.assertTrue(await DExecute.mark_sweep_broadcast(sid, "txid1"))
        self.assertFalse(await DExecute.mark_sweep_broadcast(sid, "txid2"))
        self.assertTrue(await DExecute.complete_sweep(sid))
        self.assertFalse(await DExecute.complete_sweep(sid))
        self.assertFalse(await DExecute.fail_sweep(sid))  # terminal: no flip

    async def test_fail_allows_recreate(self):
        from src.database.dbase import DExecute

        sid = await self._create()
        self.assertTrue(await DExecute.fail_sweep(sid))
        self.assertFalse(await DExecute.fail_sweep(sid))
        sid2 = await self._create()
        self.assertIsNotNone(sid2)
        self.assertNotEqual(sid2, sid)

    async def test_pending_listing(self):
        from src.database.dbase import DExecute

        sid = await self._create()
        pending = await DExecute.select_pending_sweeps()
        ids = [s.id for s in pending]
        self.assertIn(sid, ids)
        row = next(s for s in pending if s.id == sid)
        self.assertEqual(row.status, "processing")
        self.assertEqual(row.from_address, self.FROM_ADDR)
        self.assertEqual(row.amount, Decimal("0.01"))
        await DExecute.mark_sweep_broadcast(sid, "txid9")
        await DExecute.complete_sweep(sid)
        pending_after = await DExecute.select_pending_sweeps()
        self.assertNotIn(sid, [s.id for s in pending_after])

    async def test_deposit_addresses_for_sweep(self):
        from src.database.dbase import DExecute
        from src.database.model import Models

        await self._insert(
            Models.DepositAddress,
            id_user=910003,
            coin="BTC",
            network="BTC",
            address=self.FROM_ADDR,
            derivation_index=7,
            date=date.today(),
        )
        rows = await DExecute.select_deposit_addresses_for_sweep()
        matches = [r for r in rows if r[3] == self.FROM_ADDR]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0][4], 7)
        self.assertEqual(matches[0][1], "BTC")


class UiWiringTests(unittest.TestCase):
    def test_admin_commands_registered(self):
        from src.handlers.user.admin import router

        # addcoin/delcoin/coins/hotwallet/mainwallet/disputes...
        self.assertGreaterEqual(len(router.message.handlers), 5)


if __name__ == "__main__":
    unittest.main()
