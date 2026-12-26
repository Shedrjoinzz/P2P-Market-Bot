"""CoinRegistry: route tables and labels are the single source of truth."""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from src.system import coin_registry, wallet_hd


class CoinRegistryTests(unittest.TestCase):
    def test_deposit_routes(self):
        self.assertEqual(coin_registry.deposit_networks("BTC"), ("BTC",))
        self.assertEqual(coin_registry.deposit_networks("USDT"), ("TRON", "ETH"))
        self.assertEqual(coin_registry.deposit_networks("ETH"), ("ETH",))
        self.assertEqual(coin_registry.deposit_networks("DOGE"), ())

    def test_wallet_hd_reexports_same_table(self):
        self.assertIs(wallet_hd.DEPOSIT_ROUTES, coin_registry.DEPOSIT_ROUTES)

    def test_withdraw_routes_cover_deposit_routes(self):
        for coin, networks in coin_registry.DEPOSIT_ROUTES.items():
            for network in networks:
                self.assertTrue(coin_registry.withdrawable(coin, network))
        self.assertEqual(coin_registry.withdraw_networks("USDT"), ("TRON", "ETH"))
        self.assertEqual(coin_registry.withdraw_networks("BTC"), ("BTC",))
        self.assertFalse(coin_registry.withdrawable("BTC", "ETH"))

    def test_labels(self):
        self.assertEqual(coin_registry.deposit_label("BTC", "BTC"), "Bitcoin")
        self.assertEqual(coin_registry.deposit_label("USDT", "TRON"), "TRON (TRC-20)")
        self.assertEqual(
            coin_registry.deposit_label("USDT", "ETH"), "Ethereum (ERC-20)"
        )
        self.assertEqual(coin_registry.deposit_label("ETH", "ETH"), "Ethereum")
        self.assertEqual(coin_registry.deposit_label("DOGE", "DOGE"), "DOGE")
        self.assertEqual(coin_registry.withdraw_label("BTC", "BTC"), "BTC")
        self.assertEqual(
            coin_registry.withdraw_label("USDT", "ETH"), "Ethereum (ERC-20)"
        )


if __name__ == "__main__":
    unittest.main()
