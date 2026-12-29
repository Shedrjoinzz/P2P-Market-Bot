"""Wallet screen layout, fiat pricing helpers, explorer links and the
redesigned withdrawal notifications."""

import os
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)

from src.filters.filter import coin_price_in_fiat, fmt_money_2dp
from src.handlers.user.wallet import build_wallet_rows
from src.system.explorer_links import (
    address_link,
    address_url,
    short_address,
    tx_url,
)
from src.system.message_system import _messages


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


if __name__ == "__main__":
    unittest.main()
