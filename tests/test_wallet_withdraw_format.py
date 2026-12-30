"""Wallet screen layout, fiat pricing helpers, explorer links and the
redesigned withdrawal notifications."""

import asyncio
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

from src.database.dbase import DExecute
from src.database.model import Models
from src.filters.filter import coin_price_in_fiat, fmt_money_2dp
from src.handlers.user.crypto_deposit import _network_words
from src.handlers.user.wallet import build_wallet_rows
from src.system.explorer_links import (
    address_link,
    address_url,
    short_address,
    tx_url,
)
from src.system.message_system import _messages
from tests.dbsupport import AsyncDbTestCase


class WalletRowsTests(unittest.TestCase):
    def test_rows_match_reference_layout(self):
        rates = {
            "GRAMRUB": Decimal("83.8"),
            "USDTRUB": Decimal("80"),
            "BTCRUB": Decimal("5200000"),
        }
        rows = build_wallet_rows(
            "RUB",
            [("GRAM", Decimal("15.84")), ("USDT", Decimal("0.001"))],
            ["GRAM", "USDT", "BTC", "LTC"],
            rates,
        )
        self.assertIn(
            '<a href="https://ton.org/">Gram</a>: 15.84 GRAM (1,327.39 RUB)',
            rows,
        )
        self.assertIn(
            '<a href="https://tether.to/">Tether</a>: 0.001 USDT (0.08 RUB)',
            rows,
        )
        # Zero balances render without a fiat equivalent.
        self.assertIn(
            '<a href="https://bitcoin.org/">Bitcoin</a>: 0 BTC\n', rows + "\n"
        )
        self.assertIn('<a href="https://litecoin.org/">Litecoin</a>: 0 LTC', rows)
        # Portfolio total expressed in BTC.
        self.assertIn("≈ 0.00025528 BTC (1,327.47 RUB)", rows)

    def test_unknown_coin_falls_back_to_ticker(self):
        rows = build_wallet_rows("USD", [("SOL", Decimal("2"))], ["SOL"], {})
        self.assertIn('<a href="https://solana.com/">Solana</a>: 2 SOL', rows)
        self.assertNotIn("≈", rows)

    def test_active_only_hides_zero_balances(self):
        rows = build_wallet_rows(
            "RUB",
            [("GRAM", Decimal("15.84")), ("BTC", Decimal("0"))],
            ["GRAM", "BTC", "LTC"],
            {"GRAMRUB": Decimal("83.8")},
            active_only=True,
        )
        self.assertIn("15.84 GRAM", rows)
        self.assertNotIn("Bitcoin", rows)
        self.assertNotIn("Litecoin", rows)

    def test_active_only_is_empty_when_nothing_is_held(self):
        rows = build_wallet_rows(
            "USD", [("SOL", Decimal("0"))], ["SOL"], {}, active_only=True
        )
        self.assertEqual(rows, "")

    def test_wallet_keyboard_toggle_callbacks(self):
        from src.handlers.keyboards.inline_keyboards import selection_wallet

        active_markup = asyncio.run(selection_wallet("en"))
        active_callbacks = [
            b.callback_data for row in active_markup.inline_keyboard for b in row
        ]
        self.assertIn("wallet_show_all", active_callbacks)

        all_markup = asyncio.run(selection_wallet("en", show_zero_balances=True))
        all_callbacks = [
            b.callback_data for row in all_markup.inline_keyboard for b in row
        ]
        self.assertIn("wallet_active_only", all_callbacks)

    def test_wallet_send_receive_buttons(self):
        from src.handlers.keyboards.inline_keyboards import selection_wallet

        markup = asyncio.run(selection_wallet("en"))
        labels = [b.text for row in markup.inline_keyboard for b in row]
        callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
        self.assertEqual(labels[0], "Send ↗️")
        self.assertEqual(callbacks[0], "withdraw_")
        self.assertEqual(labels[1], "Receive ⬇️")
        self.assertEqual(callbacks[1], "deposit")
        # Send and Receive sit side by side in the first row.
        self.assertEqual(
            [b.callback_data for b in markup.inline_keyboard[0]],
            ["withdraw_", "deposit"],
        )
        self.assertEqual(len(markup.inline_keyboard), 4)

        ru_markup = asyncio.run(selection_wallet("ru"))
        ru_labels = [b.text for row in ru_markup.inline_keyboard for b in row]
        self.assertEqual(ru_labels[0], "Отправить ↗️")
        self.assertEqual(ru_labels[1], "Получить ⬇️")


class FiatPricingTests(unittest.TestCase):
    def test_coin_price_routes(self):
        rates = {
            "BTCUSDT": Decimal("67000"),
            "USDTRUB": Decimal("92"),
            "USDTKZT": Decimal("450"),
            "GRAMRUB": Decimal("83.8"),
        }
        self.assertEqual(coin_price_in_fiat("USDT", "USD", rates), Decimal("1"))
        self.assertEqual(coin_price_in_fiat("GRAM", "RUB", rates), Decimal("83.8"))
        # KZT has only the USDT pair: USD price converted through it.
        self.assertEqual(
            coin_price_in_fiat("BTC", "KZT", rates), Decimal("67000") * Decimal("450")
        )
        self.assertIsNone(coin_price_in_fiat("BTC", "EUR", rates))
        self.assertIsNone(coin_price_in_fiat("BTC", None, rates))

    def test_fmt_money_2dp(self):
        self.assertEqual(fmt_money_2dp(Decimal("1326.2")), "1,326.20")
        self.assertEqual(fmt_money_2dp(Decimal("0.08")), "0.08")
        self.assertEqual(fmt_money_2dp(Decimal("46589.79")), "46,589.79")


class ExplorerLinkTests(unittest.TestCase):
    def test_short_address(self):
        self.assertEqual(
            short_address("UQDcZODCFwlLm6_6Rp-d2NB0GdAJlcGLKW6gQsD7TNWGdW2x"),
            "UQDcZOD…GdW2x",
        )
        self.assertEqual(short_address("short"), "short")

    def test_urls_and_link(self):
        addr = "UQDcZODCFwlLm6_6Rp-d2NB0GdAJlcGLKW6gQsD7TNWGdW2x"
        self.assertEqual(
            address_url("TON", addr), f"https://tonscan.org/address/{addr}"
        )
        self.assertEqual(tx_url("LTC", "abc"), "https://litecoinspace.org/tx/abc")
        self.assertIsNone(address_url("UNKNOWN", addr))
        link = address_link("TON", addr)
        self.assertIn(f'href="https://tonscan.org/address/{addr}"', link)
        self.assertIn("UQDcZOD…GdW2x", link)


class WithdrawTemplateTests(unittest.TestCase):
    def test_templates_format_in_all_locales(self):
        for loc, messages in _messages["message"].items():
            self.assertIn("network_ton_name", messages, loc)
            created = messages["withdraw_created"].format(
                amount_fiat="15.59 GRAM (1,306.32 RUB)",
                address_link='<a href="https://tonscan.org/address/x">UQDcZOD…GdW2x</a>',
                network_name=messages["network_ton_name"],
            )
            self.assertIn("15.59 GRAM (1,306.32 RUB)", created, loc)
            broadcast = messages["withdraw_broadcast"].format(
                amount_fiat="15.59 GRAM (1,306.22 RUB)",
                tx_url="https://tonscan.org/transaction/deadbeef",
                address_link="addr",
                network_name=messages["network_ton_name"],
            )
            self.assertIn("1,306.22 RUB", broadcast, loc)
            self.assertIn("tonscan.org/transaction/deadbeef", broadcast, loc)
            completed = messages["withdraw_completed"].format(
                amount_fiat="15.59 GRAM (1,306.22 RUB)",
                network_name=messages["network_ton_name"],
            )
            self.assertIn("15.59 GRAM", completed, loc)
        self.assertEqual(_messages["message"]["ru"]["network_ton_name"], "Тон")
        for loc, buttons in _messages["button"].items():
            self.assertIn("open_transaction_button", buttons, loc)


class DepositAddressTemplateTests(unittest.TestCase):
    def test_network_words(self):
        self.assertEqual(_network_words("USDT", "TRON"), ("TRON – TRC20", "TRON"))
        self.assertEqual(
            _network_words("USDT", "ETH"), ("Ethereum – ERC20", "Ethereum")
        )
        self.assertEqual(
            _network_words("USDC", "ETH"), ("Ethereum – ERC20", "Ethereum")
        )
        self.assertEqual(_network_words("TRX", "TRON"), ("TRON", "TRON"))
        self.assertEqual(_network_words("BTC", "BTC"), ("Bitcoin", "Bitcoin"))
        self.assertEqual(_network_words("GRAM", "TON"), ("TON (Gram)", "TON"))

    def test_coin_and_network_highlighted_separately(self):
        network_label, network_short = _network_words("USDT", "TRON")
        rendered = _messages["message"]["ru"]["deposit_onchain_address"].format(
            coin="USDT",
            network=network_short,
            network_label=network_label,
            address="TZ9K69oG5TvM1jqA76BjwRdpoKMpqx9K6J",
        )
        self.assertEqual(
            rendered,
            "Используйте адрес ниже для пополнения баланса.\n\n"
            "Монета: <b>USDT</b>\n"
            "Сеть: <b>TRON – TRC20</b> ‼️\n\n"
            "<code>TZ9K69oG5TvM1jqA76BjwRdpoKMpqx9K6J</code>\n\n"
            "⚠️ <i>Отправляйте только <b>USDT</b> через сеть "
            "<b>TRON</b>, иначе монеты будут утеряны.</i>",
        )

    def test_template_formats_in_all_locales(self):
        for loc, messages in _messages["message"].items():
            rendered = messages["deposit_onchain_address"].format(
                coin="USDT",
                network="TRON",
                network_label="TRON – TRC20",
                address="TAddress123",
            )
            self.assertIn("<b>USDT</b>", rendered, loc)
            self.assertIn("<b>TRON – TRC20</b>", rendered, loc)
            self.assertIn("<b>TRON</b>", rendered, loc)
            self.assertIn("<code>TAddress123</code>", rendered, loc)
            self.assertIn("‼️", rendered, loc)
            self.assertIn("⚠️ <i>", rendered, loc)
            self.assertTrue(rendered.endswith("</i>"), loc)


class WalletVisibilityPreferenceTests(AsyncDbTestCase):
    USER_ID = 777001

    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self._insert(
            Models.Users,
            id_user=self.USER_ID,
            name="Ivan",
            lastname=None,
            username="ivan_wallet",
            date=date(2024, 1, 1),
            lang_code="ru",
            currency="RUB",
        )
        for coin in ("GRAM", "BTC", "LTC"):
            await self._insert(
                Models.Listing, name=coin, date=date(2024, 1, 1), status=True
            )
        await self._set_balance("2", user=self.USER_ID, crypto="GRAM")

    def _call(self, data="wallet"):
        return SimpleNamespace(
            from_user=SimpleNamespace(id=self.USER_ID),
            data=data,
            message=SimpleNamespace(edit_text=mock.AsyncMock()),
            answer=mock.AsyncMock(),
        )

    def _screen(self, call):
        args, kwargs = call.message.edit_text.await_args
        markup = kwargs["reply_markup"]
        callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
        return args[0], callbacks

    async def test_default_active_only_and_toggle_persists_between_visits(self):
        from src.handlers.user.wallet import (
            call_wallet,
            call_wallet_active_only,
            call_wallet_show_all,
        )

        # Default (and a later ordinary visit): only positive balances,
        # with the "show all" toggle offered.
        call = self._call()
        await call_wallet(call)
        text, callbacks = self._screen(call)
        self.assertIn("2 GRAM", text)
        self.assertNotIn("Bitcoin", text)
        self.assertNotIn("Litecoin", text)
        self.assertIn("wallet_show_all", callbacks)

        call = self._call()
        await call_wallet(call)
        text, _ = self._screen(call)
        self.assertNotIn("Bitcoin", text)

        # Tap "show all": zero balances appear and the choice is stored.
        call = self._call("wallet_show_all")
        await call_wallet_show_all(call)
        text, callbacks = self._screen(call)
        self.assertIn("Bitcoin", text)
        self.assertIn("Litecoin", text)
        self.assertIn("wallet_active_only", callbacks)
        user = await DExecute.select_user_all_info(self.USER_ID)
        self.assertTrue(user.wallet_show_zero_balances)

        # A subsequent ordinary wallet visit keeps the "all" mode.
        call = self._call()
        await call_wallet(call)
        text, _ = self._screen(call)
        self.assertIn("Bitcoin", text)

        # Tap "active only": back to compact, persisted again.
        call = self._call("wallet_active_only")
        await call_wallet_active_only(call)
        text, callbacks = self._screen(call)
        self.assertNotIn("Bitcoin", text)
        self.assertIn("wallet_show_all", callbacks)
        user = await DExecute.select_user_all_info(self.USER_ID)
        self.assertFalse(user.wallet_show_zero_balances)


if __name__ == "__main__":
    unittest.main()
