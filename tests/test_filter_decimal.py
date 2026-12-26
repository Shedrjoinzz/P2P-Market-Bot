import asyncio
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from decimal import Decimal

from src.filters.filter import amount_balance_min_and_max, filter_decimal, limits


class FilterDecimalTests(unittest.TestCase):
    def fmt(self, value):
        return asyncio.run(filter_decimal(value))

    def test_strips_trailing_zeros(self):
        self.assertEqual(self.fmt("10.50"), "10.5")
        self.assertEqual(self.fmt("100"), "100")
        self.assertEqual(self.fmt("0.00100"), "0.001")

    def test_zero_and_negative(self):
        self.assertEqual(self.fmt("0"), "0")
        self.assertEqual(self.fmt("0.00"), "0")
        self.assertEqual(self.fmt("-12.340"), "-12.34")

    def test_invalid_input_raises_value_error(self):
        for bad in ("abc", "", None, float("nan"), float("inf")):
            with self.assertRaises(ValueError, msg=repr(bad)):
                self.fmt(bad)


class AmountBalanceTests(unittest.TestCase):
    def test_missing_rate_returns_none_pair(self):
        self.assertEqual(
            asyncio.run(amount_balance_min_and_max("BTC", "rub", None)),
            (None, None),
        )
        self.assertEqual(
            asyncio.run(amount_balance_min_and_max("BTC", "rub", 0)),
            (None, None),
        )

    def test_rub_minimum(self):
        min_crypto, min_fiat = asyncio.run(
            amount_balance_min_and_max("BTC", "rub", 60000)
        )
        self.assertAlmostEqual(min_crypto, 100 / 60000)
        self.assertEqual(min_fiat, "100.00₽")


if __name__ == "__main__":
    unittest.main()


class LimitsDecimalRateTests(unittest.TestCase):
    """Regression: stored rates are Decimal (Numeric columns) while the
    entered amount is a float — limits() multiplied them directly and
    crashed with TypeError on the max-amount paths."""

    def test_rub_with_decimal_rate(self):
        min_limit, max_limit, currency_text, amount = asyncio.run(
            limits("RUB", "BTC", Decimal("9000000"), "0.5")
        )
        self.assertEqual((min_limit, max_limit), (100, 5_000_000))
        self.assertEqual(currency_text, "4500000.00₽")
        self.assertEqual(amount, 4_500_000.0)

    def test_usd_with_decimal_rate(self):
        _min, _max, currency_text, amount = asyncio.run(
            limits("USD", "ETH", Decimal("3000"), 2)
        )
        self.assertEqual(currency_text, "$6000.00")
        self.assertEqual(amount, 6000.0)

    def test_usd_usdt_uses_amount_as_is(self):
        _min, _max, currency_text, amount = asyncio.run(
            limits("USD", "USDT", Decimal("1"), Decimal("25"))
        )
        self.assertEqual(currency_text, "$25.00")
        self.assertEqual(amount, Decimal("25"))
