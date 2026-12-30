"""USDT on BNB Smart Chain (BSC).

BSC reuses the Ethereum derivation/signing stack: same addresses and
keys, different RPC/chain, BEP20 USDT at 18 decimals. These tests pin
that sharing plus the BSC monitor/broadcast/sweep wiring.
"""

import os
import unittest
from decimal import Decimal
from unittest import mock

os.environ.setdefault("BOT_TOKEN", "123456:" + "x" * 35)

from src.system import deposit_monitor, withdrawal_worker
from src.system.deposit_monitor import (
    BSC_TOKEN_CONTRACTS,
    USDT_BSC_CONTRACT,
    parse_erc20_incoming,
)
from src.system.sweep_worker import _broadcast_bsc

MNEMONIC = (
    "abandon abandon abandon abandon abandon abandon abandon abandon "
    "abandon abandon abandon zoo"
)
TEST_MNEMONIC = MNEMONIC
HOT = "0x1111111111111111111111111111111111111111"
USER = "0x2222222222222222222222222222222222222222"
SRC = "0x3333333333333333333333333333333333333333"
TXID = "0x" + "ab" * 32


class BscRoutingTests(unittest.TestCase):
    def test_routes_and_tariff(self):
        from src.system import coin_registry, wallet_hd

        self.assertEqual(coin_registry.deposit_networks("USDT"), ("TRON", "ETH", "BSC"))
        self.assertTrue(coin_registry.withdrawable("USDT", "BSC"))
        self.assertIn(("USDT", "BSC"), coin_registry.ROUTES)
        label = coin_registry.deposit_label("USDT", "BSC")
        self.assertIn("BEP20", label)

        from src.settings.config import WITHDRAW_DECIMALS, WITHDRAW_FEES

        self.assertEqual(WITHDRAW_FEES[("USDT", "BSC")], Decimal("0.5"))
        self.assertEqual(WITHDRAW_DECIMALS[("USDT", "BSC")], 18)

    def test_bsc_shares_eth_addresses_and_keys(self):
        from src.system import wallet_hd

        wallet = wallet_hd.HdWallet(MNEMONIC)
        self.assertEqual(
            wallet.address("USDT", "BSC", 3), wallet.address("USDT", "ETH", 3)
        )
        self.assertEqual(
            wallet.hot_address("USDT", "BSC"), wallet.hot_address("ETH", "ETH")
        )
        self.assertEqual(
            wallet.main_address("USDT", "BSC"), wallet.main_address("USDT", "ETH")
        )
        self.assertEqual(wallet.hot_privkey("BSC"), wallet.hot_privkey("ETH"))
        self.assertEqual(wallet.user_privkey("BSC", 3), wallet.user_privkey("ETH", 3))
        with self.assertRaises(ValueError):
            wallet.address("BNB", "BSC", 0)

    def test_bsc_address_validation(self):
        # Withdrawals validate destinations via the shared EVM
        # validator; BSC must be routed there, not rejected.
        from src.system import chain_signing

        addr = "0x9858effd232b4033e47d90003d41ec34ecaeda94"
        self.assertTrue(chain_signing.validate_address("BSC", addr))
        self.assertFalse(chain_signing.validate_address("BSC", "0xZZZ"))
        self.assertFalse(chain_signing.validate_address("BSC", "0x" + "00" * 20))

    def test_contract_is_bep20_usdt(self):
        self.assertEqual(
            USDT_BSC_CONTRACT, "0x55d398326f99059fF775485246999027B3197955"
        )
        self.assertEqual(BSC_TOKEN_CONTRACTS, {"USDT": USDT_BSC_CONTRACT})


class BscDepositParsingTests(unittest.TestCase):
    def test_bep20_transfer_parsed_at_18_decimals(self):
        payload = {
            "items": [
                {
                    "type": "token_transfer",
                    "tx_hash": TXID,
                    "from": {"hash": USER},
                    "to": {"hash": SRC},
                    "token": {"address_hash": USDT_BSC_CONTRACT},
                    "total": {"value": str(25 * 10**18), "decimals": "18"},
                    "block_number": 100,
                }
            ]
        }
        got = parse_erc20_incoming(payload, SRC, USDT_BSC_CONTRACT)
        self.assertEqual(got, [(TXID, Decimal("25"), 100)])

    def test_other_tokens_are_ignored_on_bsc(self):
        payload = {
            "items": [
                {
                    "type": "token_transfer",
                    "tx_hash": TXID,
                    "from": {"hash": USER},
                    "to": {"hash": SRC},
                    "total": {"value": str(25 * 10**18), "decimals": "18"},
                    "token": {
                        "address_hash": "0x8ac76a51ccccc1d64a3b8f9e2c9e0a5c2b8f1234"
                    },
                    "block_number": 100,
                }
            ]
        }
        self.assertEqual(parse_erc20_incoming(payload, SRC, USDT_BSC_CONTRACT), [])


class _FakeWallet:
    def __init__(self, priv=12345):
        self.priv = priv
        self.hot_calls = []
        self.main_calls = []

    def hot_address(self, coin, network):
        self.hot_calls.append((coin, network))
        return HOT

    def main_address(self, coin, network):
        self.main_calls.append((coin, network))
        return "0x4444444444444444444444444444444444444444"

    def hot_privkey(self, network):
        return self.priv

    def user_privkey(self, network, index):
        return self.priv


class BscBroadcastTests(unittest.IsolatedAsyncioTestCase):
    async def test_bsc_withdrawal_signs_bsc_tx_to_bep20_contract(self):
        captured = {}

        async def fake_rpc(session, method, params, rpc_url=None):
            captured.setdefault(method, []).append((params, rpc_url))
            if method == "eth_getTransactionCount":
                return hex(3)
            if method == "eth_gasPrice":
                return hex(5_000_000_000)
            if method == "eth_chainId":
                return hex(56)
            if method == "eth_getBalance":
                return hex(10**18)
            if method == "eth_call":
                return hex(100 * 10**18)
            if method == "eth_estimateGas":
                return hex(50000)
            if method == "eth_sendRawTransaction":
                return hex(256)
            raise AssertionError(method)

        w = mock.Mock()
        w.coin = "USDT"
        w.network = "BSC"
        w.amount = Decimal("10.5")
        w.address = USER
        wallet = _FakeWallet()
        fees = []

        async def on_fee(amount, coin):
            fees.append((amount, coin))

        with mock.patch.object(withdrawal_worker, "_rpc", fake_rpc):
            txid = await withdrawal_worker._broadcast(
                mock.Mock(), wallet, w, None, on_fee
            )
        self.assertEqual(txid, hex(256))
        self.assertEqual(wallet.hot_calls, [("USDT", "BSC")])
        # Every RPC call went to the BSC endpoint.
        for calls in captured.values():
            self.assertTrue(all(url for _, url in calls))
        # The estimate-gas target is the BEP20 contract.
        estimate = captured["eth_estimateGas"][0][0][0]
        self.assertEqual(estimate["to"], USDT_BSC_CONTRACT)
        # Fee estimate recorded in BNB.
        self.assertTrue(fees and fees[0][1] == "BNB")
        self.assertGreater(fees[0][0], Decimal("0"))

    async def test_bsc_direct_broadcast_eth_entrypoint(self):
        async def fake_rpc(session, method, params, rpc_url=None):
            if method == "eth_getTransactionCount":
                return hex(0)
            if method == "eth_gasPrice":
                return hex(1)
            if method == "eth_chainId":
                return hex(56)
            if method == "eth_getBalance":
                return hex(10**18)
            if method == "eth_call":
                return hex(10**18)
            if method == "eth_estimateGas":
                return hex(50000)
            if method == "eth_sendRawTransaction":
                return hex(256)
            raise AssertionError(method)

        w = mock.Mock()
        w.coin = "USDT"
        w.network = "BSC"
        w.amount = Decimal("1")
        w.address = USER
        with mock.patch.object(withdrawal_worker, "_rpc", fake_rpc):
            txid = await withdrawal_worker._broadcast_eth(mock.Mock(), _FakeWallet(), w)
        self.assertEqual(txid, hex(256))


class BscSweepTests(unittest.IsolatedAsyncioTestCase):
    async def test_sweep_dispatch_reaches_bsc_broadcast(self):
        sent = {}

        async def fake_rpc(session, method, params, rpc_url=None):
            sent[method] = params
            if method == "eth_getTransactionCount":
                return hex(1)
            if method == "eth_gasPrice":
                return hex(5_000_000_000)
            if method == "eth_chainId":
                return hex(56)
            if method == "eth_getBalance":
                return hex(10**17)
            if method == "eth_call":
                return hex(40 * 10**18)
            if method == "eth_estimateGas":
                return hex(50000)
            if method == "eth_sendRawTransaction":
                return hex(512)
            raise AssertionError(method)

        from src.system import sweep_worker

        s = mock.Mock()
        s.coin = "USDT"
        s.network = "BSC"
        s.from_address = SRC
        s.from_index = 7
        s.to_address = "0x4444444444444444444444444444444444444444"
        wallet = _FakeWallet()
        with mock.patch.object(sweep_worker, "_rpc", fake_rpc):
            txid = await _broadcast_bsc(mock.Mock(), wallet, s)
        self.assertEqual(txid, hex(512))
        estimate = sent["eth_estimateGas"][0]
        self.assertEqual(estimate["to"], USDT_BSC_CONTRACT)
        self.assertEqual(estimate["from"], SRC)

    async def test_bsc_candidate_targets_hot_and_uses_low_minimum(self):
        async def fake_rpc(session, method, params, rpc_url=None):
            if method == "eth_call":
                # 3 USDT: below the 50 USDT TRON/ETH sweep minimum,
                # above the cheap-gas BSC minimum.
                return hex(3 * 10**18)
            if method == "eth_getBalance":
                return hex(10**16)  # 0.01 BNB for gas
            if method == "eth_gasPrice":
                return hex(10**9)
            raise AssertionError(method)

        from src.system import sweep_worker

        wallet = _FakeWallet()
        row = (42, "USDT", "BSC", SRC, 7)
        with mock.patch.object(sweep_worker, "_rpc", fake_rpc):
            cand = await sweep_worker._bsc_candidate(mock.Mock(), wallet, row)
        self.assertIsNotNone(cand)
        self.assertEqual(cand[0], "USDT")
        self.assertEqual(cand[1], "BSC")
        self.assertEqual(cand[5], Decimal("3"))
        # Like GRAM, USDT-BSC sweeps stock the HOT payout wallet.
        self.assertEqual(cand[6], HOT)
        self.assertEqual(wallet.hot_calls, [("USDT", "BSC")])
        self.assertEqual(wallet.main_calls, [])

    async def test_bsc_candidate_skipped_without_bnb_for_gas(self):
        async def fake_rpc(session, method, params, rpc_url=None):
            if method == "eth_call":
                return hex(3 * 10**18)
            if method == "eth_getBalance":
                return hex(0)
            if method == "eth_gasPrice":
                return hex(10**9)
            raise AssertionError(method)

        from src.system import sweep_worker

        wallet = _FakeWallet()
        row = (42, "USDT", "BSC", SRC, 7)
        sweep_worker._gas_topup_attempted_at.clear()
        with mock.patch.object(sweep_worker, "_rpc", fake_rpc):
            with self.assertLogs("src.system.sweep_worker", level="WARNING") as logs:
                cand = await sweep_worker._bsc_candidate(mock.Mock(), wallet, row)
        self.assertIsNone(cand)
        self.assertTrue(any("send a little BNB" in line for line in logs.output))

    async def test_bsc_candidate_refills_gas_from_hot_when_source_empty(self):
        sent = []

        async def fake_rpc(session, method, params, rpc_url=None):
            if method == "eth_call":
                return hex(3 * 10**18)
            if method == "eth_getBalance":
                # Source empty; hot wallet funded with 0.1 BNB.
                return hex(0) if params[0] == SRC else hex(10**17)
            if method == "eth_gasPrice":
                return hex(10**9)
            if method == "eth_getTransactionCount":
                return hex(1)
            if method == "eth_chainId":
                return hex(56)
            if method == "eth_sendRawTransaction":
                sent.append(params)
                return hex(512)
            raise AssertionError(method)

        from src.system import sweep_worker

        sweep_worker._gas_topup_attempted_at.clear()
        wallet = _FakeWallet()
        row = (42, "USDT", "BSC", SRC, 7)
        with mock.patch.object(sweep_worker, "_rpc", fake_rpc):
            cand = await sweep_worker._bsc_candidate(mock.Mock(), wallet, row)
        # Deferred this cycle; the refill dust is on its way from hot.
        self.assertIsNone(cand)
        self.assertEqual(len(sent), 1)
        self.assertEqual(wallet.hot_calls, [("USDT", "BSC"), ("USDT", "BSC")])
        # Cooldown: an immediate second discovery sends no more dust.
        with mock.patch.object(sweep_worker, "_rpc", fake_rpc):
            await sweep_worker._bsc_candidate(mock.Mock(), wallet, row)
        self.assertEqual(len(sent), 1)


class BscMonitorDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_process_bsc_uses_blockscout_and_credits(self):
        calls = []

        async def fake_get(session, url):
            calls.append(url)
            return {
                "items": [
                    {
                        "type": "token_transfer",
                        "tx_hash": TXID,
                        "from": {"hash": USER},
                        "to": {"hash": SRC},
                        "token": {"address_hash": USDT_BSC_CONTRACT},
                        "total": {"value": str(7 * 10**18), "decimals": "18"},
                        "block_number": 100,
                    }
                ]
            }

        credited = []

        async def fake_credit(row_id):
            credited.append(row_id)

        with (
            mock.patch.object(deposit_monitor, "_get_json", fake_get),
            mock.patch.object(
                deposit_monitor.DExecute,
                "record_deposit_tx",
                new=mock.AsyncMock(return_value=99),
            ) as record,
            mock.patch.object(deposit_monitor, "_credit_and_notify", fake_credit),
        ):
            await deposit_monitor._process_bsc(mock.Mock(), 42, SRC, head_number=200)
        self.assertTrue(calls and "bsc.blockscout.com" in calls[0])
        self.assertTrue(calls[0].endswith("/token-transfers?page_size=50&type=ERC-20"))
        record.assert_awaited_once_with(TXID, "BSC", "USDT", SRC, 42, Decimal("7"))
        self.assertEqual(credited, [99])

    async def test_process_bsc_fetch_failure_warns_and_skips(self):
        async def fake_get(session, url):
            return None

        with (
            mock.patch.object(deposit_monitor, "_get_json", fake_get),
            mock.patch.object(
                deposit_monitor,
                "_token_items_via_logs",
                mock.AsyncMock(return_value=None),
            ),
        ):
            with self.assertLogs("src.system.deposit_monitor", level="WARNING") as logs:
                await deposit_monitor._process_bsc(
                    mock.Mock(), 42, SRC, head_number=200
                )
        self.assertTrue(any("BSC deposit fetch failed" in line for line in logs.output))

    def test_log_rpc_urls_primary_first_deduped(self):
        from src.settings.config import BSC_RPC_URL

        urls = deposit_monitor._log_rpc_urls("BSC")
        self.assertEqual(urls[0], BSC_RPC_URL)
        self.assertIn("https://bsc-dataseed.binance.org", urls)
        self.assertEqual(len(urls), len(set(urls)))
        eth_urls = deposit_monitor._log_rpc_urls("ETH")
        self.assertIn("https://eth.llamarpc.com", eth_urls)

    def test_parse_transfer_logs(self):
        self.assertTrue(deposit_monitor._TRANSFER_TOPIC.startswith("0xddf252ad"))
        to_topic = "0x" + "0" * 24 + SRC[2:].lower()
        from_topic = "0x" + "0" * 24 + USER[2:].lower()
        logs = [
            {
                "topics": [
                    deposit_monitor._TRANSFER_TOPIC,
                    from_topic,
                    to_topic,
                ],
                "data": hex(3 * 10**18),
                "transactionHash": TXID,
                "blockNumber": hex(100),
                "logIndex": hex(0),
            },
            {  # different recipient: filtered out
                "topics": [
                    deposit_monitor._TRANSFER_TOPIC,
                    from_topic,
                    "0x" + "0" * 24 + USER[2:].lower(),
                ],
                "data": hex(9 * 10**18),
                "transactionHash": TXID,
                "blockNumber": hex(100),
                "logIndex": hex(1),
            },
        ]
        got = deposit_monitor._parse_transfer_logs(logs, "USDT", 18, SRC)
        self.assertEqual(got, [("USDT", f"{TXID}:0", Decimal("3"), 100)])

    async def test_log_scan_halves_chunk_on_range_rejection(self):
        async def fake_get_logs(
            session, network, contract, address, from_block, to_block
        ):
            if to_block - from_block + 1 > 1000:
                return None, "range too large"
            return [], ""

        deposit_monitor._log_scan_cursors.clear()
        with mock.patch.object(deposit_monitor, "_eth_get_logs", fake_get_logs):
            got = await deposit_monitor._token_items_via_logs(
                mock.Mock(), "BSC", "USDT", USDT_BSC_CONTRACT, SRC, 10000
            )
        self.assertEqual(got, [])
        key = ("BSC", USDT_BSC_CONTRACT.lower(), SRC.lower())
        self.assertEqual(deposit_monitor._log_scan_cursors[key], 10000)

    async def test_first_scan_stays_within_recent_window(self):
        ranges = []

        async def fake_get_logs(
            session, network, contract, address, from_block, to_block
        ):
            ranges.append((from_block, to_block))
            return [], ""

        deposit_monitor._log_scan_cursors.clear()
        with mock.patch.object(deposit_monitor, "_eth_get_logs", fake_get_logs):
            got = await deposit_monitor._token_items_via_logs(
                mock.Mock(), "BSC", "USDT", USDT_BSC_CONTRACT, SRC, 100000
            )
        self.assertEqual(got, [])
        # BSC lookback is 60000, but a first scan must not start
        # more than 9000 blocks behind head (public endpoints
        # refuse ranges starting too far behind the tip).
        self.assertEqual(ranges[0][0], 100000 - 9000 + 1)

    async def test_eth_get_logs_aggregates_endpoint_errors(self):
        async def fake_once(session, rpc_url, contract, address, fb, tb):
            return None, f"boom from {rpc_url}"

        with mock.patch.object(deposit_monitor, "_eth_get_logs_once", fake_once):
            logs, error = await deposit_monitor._eth_get_logs(
                mock.Mock(), "BSC", USDT_BSC_CONTRACT, SRC, 1, 2
            )
        self.assertIsNone(logs)
        self.assertIn("bsc-rpc.publicnode.com", error)
        self.assertIn("bsc-dataseed.binance.org", error)
        self.assertIn("binance.llamarpc.com", error)

    async def test_bsc_fallback_via_logs_credits_when_blockscout_down(self):
        async def fake_get(session, url):
            return None

        credited = []

        async def fake_credit(row_id):
            credited.append(row_id)

        with (
            mock.patch.object(deposit_monitor, "_get_json", fake_get),
            mock.patch.object(
                deposit_monitor,
                "_token_items_via_logs",
                mock.AsyncMock(return_value=[("USDT", f"{TXID}:0", Decimal("3"), 100)]),
            ),
            mock.patch.object(
                deposit_monitor.DExecute,
                "record_deposit_tx",
                new=mock.AsyncMock(return_value=77),
            ) as record,
            mock.patch.object(deposit_monitor, "_credit_and_notify", fake_credit),
        ):
            await deposit_monitor._process_bsc(mock.Mock(), 42, SRC, head_number=200)
        record.assert_awaited_once_with(
            f"{TXID}:0", "BSC", "USDT", SRC, 42, Decimal("3")
        )
        self.assertEqual(credited, [77])

    async def test_process_bsc_waits_for_confirmations(self):
        async def fake_get(session, url):
            return {
                "items": [
                    {
                        "type": "token_transfer",
                        "tx_hash": TXID,
                        "from": {"hash": USER},
                        "to": {"hash": SRC},
                        "token": {"address_hash": USDT_BSC_CONTRACT},
                        "total": {"value": str(7 * 10**18), "decimals": "18"},
                        "block_number": 100,
                    }
                ]
            }

        credited = []

        async def fake_credit(row_id):
            credited.append(row_id)

        with (
            mock.patch.object(deposit_monitor, "_get_json", fake_get),
            mock.patch.object(
                deposit_monitor.DExecute,
                "record_deposit_tx",
                new=mock.AsyncMock(return_value=5),
            ),
            mock.patch.object(deposit_monitor, "_credit_and_notify", fake_credit),
        ):
            await deposit_monitor._process_bsc(mock.Mock(), 42, SRC, head_number=105)
        self.assertEqual(credited, [])


class _FakeResponse:
    def __init__(self, status, body="", payload=None):
        self.status = status
        self._body = body
        self._payload = payload

    async def text(self):
        return self._body

    async def json(self, content_type=None):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class RpcResilienceTests(unittest.IsolatedAsyncioTestCase):
    async def test_post_json_non_json_body_is_chain_api_error(self):
        class FakeSession:
            def __init__(self, response):
                self._response = response

            def post(self, url, json=None, headers=None, timeout=None):
                return self._response

        session = FakeSession(_FakeResponse(200, "<html>bad gateway</html>"))
        with self.assertRaises(withdrawal_worker.ChainApiError) as ctx:
            await withdrawal_worker._post_json(session, "https://rpc.example", {})
        self.assertIn("non-JSON", str(ctx.exception))
        # A 5xx with a text body keeps the snippet and stays a
        # (retryable) ChainApiError, not BroadcastRejected.
        session = FakeSession(_FakeResponse(502, "upstream error"))
        with self.assertRaises(withdrawal_worker.ChainApiError) as ctx:
            await withdrawal_worker._post_json(session, "https://rpc.example", {})
        self.assertIn("502", str(ctx.exception))
        self.assertIn("upstream error", str(ctx.exception))

    async def test_rpc_normalizes_bare_zero_quantity(self):
        async def fake_post(session, url, payload, headers=None):
            return {"result": "0x"}

        with mock.patch.object(withdrawal_worker, "_post_json", fake_post):
            got = await withdrawal_worker._rpc(
                None, "eth_getBalance", ["0xabc", "latest"]
            )
        self.assertEqual(got, "0x0")
        self.assertEqual(int(got, 16), 0)

    async def test_head_number_rotates_endpoints(self):
        calls = []

        class FakeSession:
            def post(self, url, json=None, timeout=None):
                calls.append(url)
                if len(calls) == 1:
                    return _FakeResponse(502, "bad gateway")
                return _FakeResponse(200, payload={"result": "0x10"})

        got = await deposit_monitor._eth_head_number(FakeSession(), "BSC")
        self.assertEqual(got, 16)
        self.assertGreaterEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
