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
        self.assertEqual(coin_registry.deposit_networks("LTC"), ("LTC",))
        self.assertEqual(coin_registry.deposit_networks("USDT"), ("TRON", "ETH", "BSC"))
        self.assertEqual(coin_registry.deposit_networks("ETH"), ("ETH",))
        self.assertEqual(coin_registry.deposit_networks("GRAM"), ("TON",))
        self.assertEqual(coin_registry.deposit_networks("TRX"), ("TRON",))
        self.assertEqual(coin_registry.deposit_networks("USDC"), ("ETH",))
        self.assertEqual(coin_registry.deposit_networks("XAUT"), ("ETH",))
        # No deposit route registered for these yet.
        self.assertEqual(coin_registry.deposit_networks("DOGE"), ())
        self.assertEqual(coin_registry.deposit_networks("BNB"), ())
        self.assertEqual(coin_registry.deposit_networks("SOL"), ())

    def test_wallet_hd_reexports_same_table(self):
        self.assertIs(wallet_hd.DEPOSIT_ROUTES, coin_registry.DEPOSIT_ROUTES)

    def test_withdraw_routes_cover_deposit_routes(self):
        # Every deposit route is withdrawable; DEPOSIT_ONLY_COINS
        # (currently empty) would list routes without a broadcast path.
        for coin, networks in coin_registry.DEPOSIT_ROUTES.items():
            for network in networks:
                if coin in coin_registry.DEPOSIT_ONLY_COINS:
                    self.assertFalse(coin_registry.withdrawable(coin, network))
                    continue
                self.assertTrue(coin_registry.withdrawable(coin, network))
        self.assertEqual(
            coin_registry.withdraw_networks("USDT"), ("TRON", "ETH", "BSC")
        )
        self.assertEqual(coin_registry.withdraw_networks("BTC"), ("BTC",))
        self.assertEqual(coin_registry.withdraw_networks("LTC"), ("LTC",))
        self.assertEqual(coin_registry.withdraw_networks("GRAM"), ("TON",))
        self.assertFalse(coin_registry.withdrawable("BTC", "ETH"))
        # Wallet screens show withdrawable routes plus deposit-only routes.
        self.assertIn(("GRAM", "TON"), coin_registry.WALLET_ROUTES)
        self.assertIn(("TRX", "TRON"), coin_registry.WALLET_ROUTES)
        self.assertIn(("USDC", "ETH"), coin_registry.WALLET_ROUTES)
        self.assertIn(("XAUT", "ETH"), coin_registry.WALLET_ROUTES)
        for route in coin_registry.ROUTES:
            self.assertIn(route, coin_registry.WALLET_ROUTES)

    def test_labels(self):
        self.assertEqual(coin_registry.deposit_label("BTC", "BTC"), "Bitcoin")
        self.assertEqual(coin_registry.deposit_label("USDT", "TRON"), "TRON (TRC-20)")
        self.assertEqual(
            coin_registry.deposit_label("USDT", "ETH"), "Ethereum (ERC-20)"
        )
        self.assertEqual(coin_registry.deposit_label("ETH", "ETH"), "Ethereum")
        self.assertEqual(coin_registry.deposit_label("LTC", "LTC"), "Litecoin")
        self.assertEqual(coin_registry.deposit_label("GRAM", "TON"), "TON (Gram)")
        self.assertEqual(coin_registry.deposit_label("TRX", "TRON"), "TRON")
        self.assertEqual(
            coin_registry.deposit_label("USDC", "ETH"), "Ethereum (ERC-20)"
        )
        self.assertEqual(
            coin_registry.deposit_label("XAUT", "ETH"), "Ethereum (ERC-20)"
        )
        self.assertEqual(coin_registry.deposit_label("DOGE", "DOGE"), "DOGE")
        self.assertEqual(coin_registry.withdraw_label("BTC", "BTC"), "BTC")
        self.assertEqual(
            coin_registry.withdraw_label("USDT", "ETH"), "Ethereum (ERC-20)"
        )


if __name__ == "__main__":
    unittest.main()
