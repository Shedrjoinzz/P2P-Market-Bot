"""Admin-editable withdraw fees and the hot-wallet admin section.

Fee overrides/thresholds live in bot_settings; the effective fee
resolver must fall back to the WITHDRAW_FEES config defaults when
unset (and when the stored value is garbage). Hot balance parsers
are pure; the panel views are rendered with mocked chain reads.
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

from src.database.dbase import DExecute
from src.database.model import Models
from tests.dbsupport import AsyncDbTestCase


class WithdrawFeeOverrideTests(AsyncDbTestCase):
    async def test_default_falls_back_to_config(self):
        self.assertEqual(
            await DExecute.get_withdraw_fee("GRAM", "TON"), Decimal("0.05")
        )
        self.assertIsNone(await DExecute.get_withdraw_fee_override("GRAM", "TON"))

    async def test_override_set_and_clear(self):
        await DExecute.set_withdraw_fee_override("GRAM", "TON", Decimal("0.2"))
        self.assertEqual(
            await DExecute.get_withdraw_fee_override("GRAM", "TON"), Decimal("0.2")
        )
        self.assertEqual(await DExecute.get_withdraw_fee("GRAM", "TON"), Decimal("0.2"))
        await DExecute.clear_withdraw_fee_override("GRAM", "TON")
        self.assertIsNone(await DExecute.get_withdraw_fee_override("GRAM", "TON"))
        self.assertEqual(
            await DExecute.get_withdraw_fee("GRAM", "TON"), Decimal("0.05")
        )

    async def test_zero_fee_override_is_respected(self):
        await DExecute.set_withdraw_fee_override("BTC", "BTC", Decimal(0))
        self.assertEqual(await DExecute.get_withdraw_fee("BTC", "BTC"), Decimal(0))

    async def test_garbage_stored_value_falls_back_to_config(self):
        await self._insert(
            Models.BotSettings, key="withdraw_fee:LTC:LTC", value="not-a-number"
        )
        self.assertIsNone(await DExecute.get_withdraw_fee_override("LTC", "LTC"))
        self.assertEqual(
            await DExecute.get_withdraw_fee("LTC", "LTC"), Decimal("0.001")
        )

    async def test_unknown_route_has_no_fee(self):
        self.assertIsNone(await DExecute.get_withdraw_fee("NOPE", "NOWHERE"))

    async def test_balance_and_pending_withdrawal_sums(self):
        await self._insert(
            Models.CryptoBalance,
            id_user=1,
            crypto="GRAM",
            balance=Decimal("10.5"),
        )
        await self._insert(
            Models.CryptoBalance,
            id_user=2,
            crypto="GRAM",
            balance=Decimal("2.5"),
        )
        await self._insert(
            Models.CryptoBalance,
            id_user=1,
            crypto="USDT",
            balance=Decimal("7"),
        )
        for status, amount in (
            ("processing", "3"),
            ("broadcast", "1.5"),
            ("completed", "100"),
            ("failed", "50"),
        ):
            await self._insert(
                Models.Withdrawals,
                id_user=1,
                coin="GRAM",
                network="TON",
                address="UQDxAUFadQXDd3EXGa3TLF_EF66gMc9h3_aZ0j0zXNoIYUCc",
                amount=Decimal(amount),
                fee=Decimal("0.05"),
                status=status,
                date=date(2024, 1, 1),
            )
        balances = await DExecute.sum_balances_by_crypto()
        self.assertEqual(balances["GRAM"], Decimal("13"))
        self.assertEqual(balances["USDT"], Decimal("7"))
        pending = await DExecute.sum_pending_withdrawals_by_coin()
        self.assertEqual(pending["GRAM"], Decimal("4.5"))

    async def test_hot_min_balance_roundtrip(self):
        self.assertIsNone(await DExecute.get_hot_min_balance("TON"))
        await DExecute.set_hot_min_balance("TON", Decimal("2.5"))
        self.assertEqual(await DExecute.get_hot_min_balance("TON"), Decimal("2.5"))
        await DExecute.set_hot_min_balance("TON", None)
        self.assertIsNone(await DExecute.get_hot_min_balance("TON"))


class HotBalanceParserTests(unittest.TestCase):
    def test_utxo_total(self):
        from src.system.hot_balances import _utxo_total_sat

        self.assertEqual(_utxo_total_sat([{"value": 5}, {"value": 7}, {}]), 12)
        self.assertEqual(_utxo_total_sat(None), 0)
        self.assertEqual(_utxo_total_sat({"error": 1}), 0)

    def test_tron_balances(self):
        from src.system.deposit_monitor import USDT_TRON_CONTRACT
        from src.system.hot_balances import _tron_balances

        trx, usdt = _tron_balances(
            {
                "balance": 1500000,
                "trc20": [{USDT_TRON_CONTRACT: "25000000"}, {"OTHER": "9"}],
            }
        )
        self.assertEqual((trx, usdt), (Decimal("1.5"), Decimal("25")))
        self.assertEqual(_tron_balances(None), (Decimal(0), Decimal(0)))

    def test_ton_balance_from_accounts(self):
        from src.system.hot_balances import _ton_balance_from_accounts

        self.assertIsNone(_ton_balance_from_accounts(None))
        self.assertEqual(_ton_balance_from_accounts({"accounts": []}), Decimal(0))
        self.assertEqual(
            _ton_balance_from_accounts({"accounts": [{"balance": "1500000000"}]}),
            Decimal("1.5"),
        )

    def test_eth_balance_of_data(self):
        from src.system.hot_balances import _eth_balance_of_data

        self.assertEqual(
            _eth_balance_of_data("0xAbC"), "0x70a08231" + "abc".rjust(64, "0")
        )


def _callbacks(markup):
    return [
        button.callback_data
        for row in markup.inline_keyboard
        for button in row
        if button.callback_data
    ]


class AdminFeesViewTests(AsyncDbTestCase):
    async def test_settings_view_has_fees_button(self):
        from src.handlers.user.admin_panel import _settings_view

        _, markup = await _settings_view("en")
        self.assertIn("ap_fees", _callbacks(markup))

    async def test_fees_view_lists_config_defaults(self):
        from src.handlers.user.admin_panel import _fees_view

        text, markup = await _fees_view("en")
        labels = " ".join(
            button.text
            for row in markup.inline_keyboard
            for button in row
            if button.text
        )
        self.assertIn("GRAM/TON: 0.05 GRAM", labels)
        self.assertIn("ap_fee:GRAM:TON", _callbacks(markup))
        self.assertIn("ap_fee:BTC:BTC", _callbacks(markup))

    async def test_fee_view_shows_source_and_override(self):
        from src.handlers.user.admin_panel import _fee_view

        text, markup = await _fee_view("ru", "GRAM", "TON")
        self.assertIn("0.05 GRAM", text)
        self.assertIn("конфиг", text)
        self.assertNotIn("ap_fee_reset:GRAM:TON", _callbacks(markup))

        await DExecute.set_withdraw_fee_override("GRAM", "TON", Decimal("0.2"))
        text, markup = await _fee_view("ru", "GRAM", "TON")
        self.assertIn("0.2 GRAM", text)
        self.assertIn("админке", text)
        self.assertIn("ap_fee_reset:GRAM:TON", _callbacks(markup))
        self.assertIn("ap_fee_set:GRAM:TON", _callbacks(markup))


class AdminHotWalletViewTests(AsyncDbTestCase):
    def _fake_wallet(self):
        return SimpleNamespace(
            hot_address=lambda coin, network: "HOTADDR",
            main_address=lambda coin, network: "MAINADDR",
        )

    async def test_hot_wallet_view_balance_and_low_warning(self):
        from src.handlers.user import admin_panel

        balance = {
            "network": "TON",
            "address": "HOTADDR",
            "native": Decimal("0.5"),
            "native_coin": "GRAM",
            "extra": {},
        }
        await DExecute.set_hot_min_balance("TON", Decimal("1"))
        all_balances = {
            network: (balance if network == "TON" else None)
            for network in admin_panel.hot_balances.HOT_NETWORKS
        }
        with mock.patch.object(
            admin_panel.hot_balances,
            "get_all_hot_balances",
            mock.AsyncMock(return_value=all_balances),
        ):
            text, markup = await admin_panel._hot_wallet_view(
                "ru", "TON", self._fake_wallet()
            )
        self.assertIn("HOTADDR", text)
        self.assertIn("MAINADDR", text)
        self.assertIn("0.5 GRAM", text)
        self.assertIn("ниже порога", text)
        # Accounting: nothing owed in the empty test DB, so the
        # whole physical balance is operator-available.
        self.assertIn("Должны пользователям", text)
        self.assertIn("Можно вывести с этого кошелька: 0.5 GRAM", text)
        self.assertIn("ap_hot:TON", _callbacks(markup))
        self.assertIn("ap_hotmin_reset:TON", _callbacks(markup))
        self.assertIn("ap_payout:TON", _callbacks(markup))

    async def test_hot_wallet_view_unknown_balance(self):
        from src.handlers.user import admin_panel

        all_balances = {
            network: None for network in admin_panel.hot_balances.HOT_NETWORKS
        }
        with mock.patch.object(
            admin_panel.hot_balances,
            "get_all_hot_balances",
            mock.AsyncMock(return_value=all_balances),
        ):
            text, _ = await admin_panel._hot_wallet_view(
                "en", "BTC", self._fake_wallet()
            )
        self.assertIn("failed to load", text)
        self.assertIn("could not calculate", text)

    async def test_wallets_list_buttons_and_warning(self):
        from src.handlers.user import admin_panel
        from src.system import wallet_hd

        balances = {network: None for network in admin_panel.hot_balances.HOT_NETWORKS}
        balances["TON"] = {
            "network": "TON",
            "address": "HOTADDR",
            "native": Decimal("0.5"),
            "native_coin": "GRAM",
            "extra": {},
        }
        balances["BSC"] = {
            "network": "BSC",
            "address": "HOTADDR",
            "native": Decimal("0"),
            "native_coin": "BNB",
            "extra": {"USDT": Decimal("3")},
        }
        await DExecute.set_hot_min_balance("TON", Decimal("1"))
        with (
            mock.patch.object(
                admin_panel.hot_balances,
                "get_all_hot_balances",
                mock.AsyncMock(return_value=balances),
            ),
            mock.patch.object(wallet_hd, "get_wallet", lambda: self._fake_wallet()),
        ):
            text, markup = await admin_panel._wallets_view("ru")
        self.assertIn("Горячие кошельки", text)
        callbacks = _callbacks(markup)
        for network in ("BTC", "LTC", "TRON", "ETH", "TON"):
            self.assertIn(f"ap_hot:{network}", callbacks)
        self.assertIn("ap_sweep_now", callbacks)
        labels = [
            button.text
            for row in markup.inline_keyboard
            for button in row
            if button.callback_data == "ap_hot:TON"
        ]
        self.assertEqual(len(labels), 1)
        self.assertIn("⚠️", labels[0])
        self.assertIn("0.5 GRAM", labels[0])
        bsc_labels = [
            button.text
            for row in markup.inline_keyboard
            for button in row
            if button.callback_data == "ap_hot:BSC"
        ]
        # Swept USDT must be visible on the BSC list button,
        # not hidden behind a bare "0 BNB" native balance.
        self.assertIn("3 USDT", bsc_labels[0])


class HotBalanceRpcRotationTests(unittest.IsolatedAsyncioTestCase):
    async def test_eth_rpc_rotates_past_non_json_endpoint(self):
        from src.system import hot_balances

        calls = []

        class _Resp:
            def __init__(self, status, body):
                self.status = status
                self._body = body

            async def text(self):
                return self._body

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        class _Session:
            def post(self, url, json=None, timeout=None):
                calls.append(url)
                if len(calls) == 1:
                    return _Resp(502, "bad gateway")
                return _Resp(200, '{"result": "0x10"}')

        got = await hot_balances._eth_rpc(
            _Session(), "eth_getBalance", ["0xabc", "latest"], "BSC"
        )
        self.assertEqual(got, "0x10")
        self.assertGreaterEqual(len(calls), 2)

    async def test_eth_rpc_normalizes_bare_zero_quantity(self):
        from src.system import hot_balances

        class _Resp:
            status = 200

            async def text(self):
                return '{"result": "0x"}'

            async def __aenter__(self):
                return self

            async def __aexit__(self, *exc):
                return False

        class _Session:
            def post(self, url, json=None, timeout=None):
                return _Resp()

        got = await hot_balances._eth_rpc(
            _Session(), "eth_getBalance", ["0xabc", "latest"], "ETH"
        )
        self.assertEqual(got, "0x0")


class SweepsSettingsTests(AsyncDbTestCase):
    async def test_defaults_follow_env_config(self):
        from src.settings.config import SWEEP_INTERVAL_SECONDS, SWEEPS_ENABLED

        self.assertEqual(await DExecute.get_sweeps_enabled(), SWEEPS_ENABLED)
        self.assertEqual(
            await DExecute.get_sweep_interval_seconds(), SWEEP_INTERVAL_SECONDS
        )

    async def test_panel_override_on_off_and_interval(self):
        await DExecute.set_sweeps_enabled(True)
        self.assertTrue(await DExecute.get_sweeps_enabled())
        await DExecute.set_sweeps_enabled(False)
        self.assertFalse(await DExecute.get_sweeps_enabled())

        await DExecute.set_sweep_interval_seconds(300)
        self.assertEqual(await DExecute.get_sweep_interval_seconds(), 300)

    async def test_garbage_interval_falls_back_to_default(self):
        from src.settings.config import SWEEP_INTERVAL_SECONDS

        await self._insert(
            Models.BotSettings, key="sweep_interval_seconds", value="soon"
        )
        self.assertEqual(
            await DExecute.get_sweep_interval_seconds(), SWEEP_INTERVAL_SECONDS
        )

    async def test_out_of_range_interval_falls_back_to_default(self):
        from src.settings.config import SWEEP_INTERVAL_SECONDS

        await self._insert(Models.BotSettings, key="sweep_interval_seconds", value="5")
        self.assertEqual(
            await DExecute.get_sweep_interval_seconds(), SWEEP_INTERVAL_SECONDS
        )


class AdminSweepsViewTests(AsyncDbTestCase):
    async def test_settings_view_has_sweep_controls(self):
        from src.handlers.user.admin_panel import _settings_view

        _, markup = await _settings_view("en")
        callbacks = _callbacks(markup)
        self.assertIn("ap_sweeps_toggle", callbacks)
        self.assertIn("ap_sweep_interval", callbacks)

    async def test_settings_view_shows_interval_override(self):
        from src.handlers.user.admin_panel import _settings_view

        await DExecute.set_sweep_interval_seconds(300)
        await DExecute.set_sweeps_enabled(True)
        text, _ = await _settings_view("en")
        self.assertIn("300", text)
        self.assertIn("enabled", text)


def _fake_balance(network, native, native_coin, extra=None):
    return {
        "network": network,
        "address": "A",
        "native": Decimal(str(native)),
        "native_coin": native_coin,
        "extra": {k: Decimal(str(v)) for k, v in (extra or {}).items()},
    }


class HotAccountingTests(unittest.TestCase):
    def _balances(self):
        from src.system import hot_balances

        balances = {network: None for network in hot_balances.HOT_NETWORKS}
        balances["TON"] = _fake_balance("TON", 150, "GRAM")
        balances["TRON"] = _fake_balance("TRON", 5, "TRX", {"USDT": 100})
        balances["ETH"] = _fake_balance("ETH", 3, "ETH", {"USDT": 50})
        balances["BSC"] = _fake_balance("BSC", 1, "BNB", {"USDT": 50})
        balances["BTC"] = _fake_balance("BTC", 2, "BTC")
        balances["LTC"] = _fake_balance("LTC", 40, "LTC")
        return balances

    def test_surplus_is_physical_minus_owed_and_pending(self):
        from src.system.hot_balances import hot_accounting

        acc = hot_accounting(
            self._balances(), {"GRAM": Decimal("100")}, {"GRAM": Decimal("10")}
        )
        gram = acc[("GRAM", "TON")]
        self.assertEqual(gram["owed"], Decimal("110"))
        self.assertEqual(gram["physical_total"], Decimal("150"))
        self.assertEqual(gram["available"], Decimal("40"))

    def test_multi_network_coin_surplus_is_coin_level(self):
        from src.system.hot_balances import hot_accounting

        # USDT physical total 200 across TRON/ETH/BSC, owed 180:
        # surplus 20, capped per wallet by what sits there.
        acc = hot_accounting(self._balances(), {"USDT": Decimal("180")}, {})
        self.assertEqual(acc[("USDT", "TRON")]["physical_total"], Decimal("200"))
        self.assertEqual(acc[("USDT", "TRON")]["available"], Decimal("20"))
        self.assertEqual(acc[("USDT", "ETH")]["available"], Decimal("20"))
        self.assertEqual(acc[("USDT", "BSC")]["available"], Decimal("20"))

    def test_negative_surplus_floors_at_zero(self):
        from src.system.hot_balances import hot_accounting

        acc = hot_accounting(self._balances(), {"ETH": Decimal("10")}, {})
        self.assertEqual(acc[("ETH", "ETH")]["available"], Decimal("0"))

    def test_unread_wallet_makes_coin_unknown(self):
        from src.system.hot_balances import hot_accounting

        balances = self._balances()
        balances["BSC"] = None
        acc = hot_accounting(balances, {}, {})
        self.assertIsNone(acc[("USDT", "TRON")]["available"])
        self.assertIsNone(acc[("USDT", "BSC")]["available"])
        # Unrelated single-network coins stay computable.
        self.assertEqual(acc[("GRAM", "TON")]["available"], Decimal("150"))


GRAM_DEST = "UQDxAUFadQXDd3EXGa3TLF_EF66gMc9h3_aZ0j0zXNoIYUCc"
TRON_DEST = "TUEZSdKsoDHQMeZwihtdoBiN46zxhGWYdH"
ETH_DEST = "0x9858effd232b4033e47d90003d41ec34ecaeda94"
ADMIN_ID = 970010


class HotPayoutFlowTests(AsyncDbTestCase):
    """Admin hot-wallet payout: address -> amount -> confirm -> broadcast."""

    def setUp(self):
        from aiogram.fsm.context import FSMContext
        from aiogram.fsm.storage.base import StorageKey
        from aiogram.fsm.storage.memory import MemoryStorage

        from src.handlers.user import admin_panel

        self.panel = admin_panel
        self.ctx = FSMContext(
            storage=MemoryStorage(),
            key=StorageKey(bot_id=1, chat_id=ADMIN_ID, user_id=ADMIN_ID),
        )
        self._patches = [
            mock.patch.object(admin_panel, "_is_admin", lambda uid: True),
            mock.patch.object(
                DExecute,
                "select_user_all_info",
                mock.AsyncMock(return_value=SimpleNamespace(lang_code="en")),
            ),
            mock.patch.object(
                admin_panel,
                "_hot_accounting",
                new=mock.AsyncMock(side_effect=self._fake_accounting),
            ),
            mock.patch.object(
                admin_panel.wallet_hd,
                "get_wallet",
                lambda: SimpleNamespace(),
            ),
        ]
        for patcher in self._patches:
            patcher.start()

    def tearDown(self):
        for patcher in reversed(self._patches):
            patcher.stop()

    async def _fake_accounting(self, wallet):
        big = Decimal("1000000000")
        return {
            (coin, network): {
                "physical_network": big,
                "physical_total": big,
                "owed": Decimal(0),
                "available": big,
            }
            for network, coins in self.panel.hot_balances.HOT_NETWORK_COINS.items()
            for coin in coins
        }

    def _call(self, data):
        return SimpleNamespace(
            from_user=SimpleNamespace(id=ADMIN_ID),
            data=data,
            message=SimpleNamespace(edit_text=mock.AsyncMock()),
            answer=mock.AsyncMock(),
        )

    def _message(self, text):
        return SimpleNamespace(
            text=text,
            from_user=SimpleNamespace(id=ADMIN_ID),
            answer=mock.AsyncMock(),
        )

    async def _drive_to_confirm(self, start_data, address, amount, coin_call=None):
        await self.panel.panel_payout_start(self._call(start_data), self.ctx)
        if coin_call is not None:
            await self.panel.panel_payout_coin(self._call(coin_call), self.ctx)
        await self.panel.panel_payout_address(self._message(address), self.ctx)
        amount_message = self._message(amount)
        await self.panel.panel_payout_amount(amount_message, self.ctx)
        return amount_message

    async def test_ton_payout_flow_sends_via_broadcast(self):
        broadcast = mock.AsyncMock(return_value="TXID123")
        await self._drive_to_confirm("ap_payout:TON", GRAM_DEST, "1.5")
        self.assertEqual(
            await self.ctx.get_state(), self.panel.AdminPanel.payout_confirm.state
        )
        call = self._call("ap_payout_send")
        with (
            mock.patch.object(self.panel.withdrawal_worker, "_broadcast", broadcast),
            mock.patch.object(
                self.panel.wallet_hd, "get_wallet", lambda: SimpleNamespace()
            ),
        ):
            await self.panel.panel_payout_send(call, self.ctx)
        broadcast.assert_awaited_once()
        payout = broadcast.await_args.args[2]
        self.assertEqual(payout.coin, "GRAM")
        self.assertEqual(payout.network, "TON")
        self.assertEqual(payout.amount, Decimal("1.5"))
        self.assertEqual(payout.address, GRAM_DEST)
        self.assertIsNone(await self.ctx.get_state())
        self.assertIn("TXID123", call.message.edit_text.await_args.args[0])

    async def test_tron_coin_picker_and_amount_precision(self):
        picker = self._call("ap_payout:TRON")
        await self.panel.panel_payout_start(picker, self.ctx)
        markup = picker.message.edit_text.await_args.kwargs["reply_markup"]
        self.assertIn("ap_payout_coin:TRON:USDT", _callbacks(markup))
        self.assertIn("ap_payout_coin:TRON:TRX", _callbacks(markup))

        await self.panel.panel_payout_coin(
            self._call("ap_payout_coin:TRON:USDT"), self.ctx
        )
        self.assertEqual(
            await self.ctx.get_state(), self.panel.AdminPanel.payout_address.state
        )
        await self.panel.panel_payout_address(self._message(TRON_DEST), self.ctx)
        self.assertEqual(
            await self.ctx.get_state(), self.panel.AdminPanel.payout_amount.state
        )
        # USDT-TRON allows 6 decimals: 7 places must be rejected in-place.
        bad = self._message("1.1234567")
        await self.panel.panel_payout_amount(bad, self.ctx)
        self.assertIn("Invalid USDT amount", bad.answer.await_args.args[0])
        self.assertEqual(
            await self.ctx.get_state(), self.panel.AdminPanel.payout_amount.state
        )
        good = self._message("2")
        await self.panel.panel_payout_amount(good, self.ctx)
        self.assertEqual(
            await self.ctx.get_state(), self.panel.AdminPanel.payout_confirm.state
        )

    async def test_invalid_bsc_address_keeps_state_then_valid_accepted(self):
        await self.panel.panel_payout_start(self._call("ap_payout:BSC"), self.ctx)
        self.assertEqual(
            await self.ctx.get_state(), self.panel.AdminPanel.payout_address.state
        )
        bad = self._message("0xZZZ")
        await self.panel.panel_payout_address(bad, self.ctx)
        self.assertIn("Invalid destination address", bad.answer.await_args.args[0])
        self.assertEqual(
            await self.ctx.get_state(), self.panel.AdminPanel.payout_address.state
        )
        await self.panel.panel_payout_address(self._message(ETH_DEST), self.ctx)
        self.assertEqual(
            await self.ctx.get_state(), self.panel.AdminPanel.payout_amount.state
        )

    async def test_send_failure_reports_error_and_clears_state(self):
        broadcast = mock.AsyncMock(side_effect=RuntimeError("hot TON balance too low"))
        await self._drive_to_confirm("ap_payout:TON", GRAM_DEST, "99")
        call = self._call("ap_payout_send")
        with (
            mock.patch.object(self.panel.withdrawal_worker, "_broadcast", broadcast),
            mock.patch.object(
                self.panel.wallet_hd, "get_wallet", lambda: SimpleNamespace()
            ),
        ):
            await self.panel.panel_payout_send(call, self.ctx)
        text = call.message.edit_text.await_args.args[0]
        self.assertIn("payout failed", text)
        self.assertIn("hot TON balance too low", text)
        self.assertIsNone(await self.ctx.get_state())

    async def test_amount_above_available_rejected(self):
        small = {
            ("GRAM", "TON"): {
                "physical_network": Decimal("5"),
                "physical_total": Decimal("5"),
                "owed": Decimal("4"),
                "available": Decimal("1"),
            }
        }
        with mock.patch.object(
            self.panel, "_hot_accounting", mock.AsyncMock(return_value=small)
        ):
            await self.panel.panel_payout_start(self._call("ap_payout:TON"), self.ctx)
            await self.panel.panel_payout_address(self._message(GRAM_DEST), self.ctx)
            too_much = self._message("2")
            await self.panel.panel_payout_amount(too_much, self.ctx)
            self.assertIn("More than available", too_much.answer.await_args.args[0])
            self.assertEqual(
                await self.ctx.get_state(),
                self.panel.AdminPanel.payout_amount.state,
            )
            await self.panel.panel_payout_amount(self._message("1"), self.ctx)
            self.assertEqual(
                await self.ctx.get_state(),
                self.panel.AdminPanel.payout_confirm.state,
            )

    async def test_send_rechecks_available_before_broadcast(self):
        broadcast = mock.AsyncMock(return_value="TXID123")
        await self._drive_to_confirm("ap_payout:TON", GRAM_DEST, "1.5")
        small = {
            ("GRAM", "TON"): {
                "physical_network": Decimal("5"),
                "physical_total": Decimal("5"),
                "owed": Decimal("4"),
                "available": Decimal("1"),
            }
        }
        call = self._call("ap_payout_send")
        with (
            mock.patch.object(
                self.panel, "_hot_accounting", mock.AsyncMock(return_value=small)
            ),
            mock.patch.object(self.panel.withdrawal_worker, "_broadcast", broadcast),
        ):
            await self.panel.panel_payout_send(call, self.ctx)
        broadcast.assert_not_awaited()
        self.assertIn("More than available", call.message.edit_text.await_args.args[0])
        self.assertIsNone(await self.ctx.get_state())


if __name__ == "__main__":
    unittest.main()
