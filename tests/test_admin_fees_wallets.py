"""Admin-editable withdraw fees and the hot-wallet admin section.

Fee overrides/thresholds live in bot_settings; the effective fee
resolver must fall back to the WITHDRAW_FEES config defaults when
unset (and when the stored value is garbage). Hot balance parsers
are pure; the panel views are rendered with mocked chain reads.
"""

import os
import sys
import unittest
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
        with mock.patch.object(
            admin_panel.hot_balances,
            "get_hot_balance",
            mock.AsyncMock(return_value=balance),
        ):
            text, markup = await admin_panel._hot_wallet_view(
                "ru", "TON", self._fake_wallet()
            )
        self.assertIn("HOTADDR", text)
        self.assertIn("MAINADDR", text)
        self.assertIn("0.5 GRAM", text)
        self.assertIn("ниже порога", text)
        self.assertIn("ap_hot:TON", _callbacks(markup))
        self.assertIn("ap_hotmin_reset:TON", _callbacks(markup))

    async def test_hot_wallet_view_unknown_balance(self):
        from src.handlers.user import admin_panel

        with mock.patch.object(
            admin_panel.hot_balances,
            "get_hot_balance",
            mock.AsyncMock(return_value=None),
        ):
            text, _ = await admin_panel._hot_wallet_view(
                "en", "BTC", self._fake_wallet()
            )
        self.assertIn("failed to load", text)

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


if __name__ == "__main__":
    unittest.main()
