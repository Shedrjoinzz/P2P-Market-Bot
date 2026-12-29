import asyncio
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.filters.filter import (
    amount_balance_min_and_max,
    limits,
    parse_finite_positive_float,
    parse_limit_range,
)
from src.system.message_system import _messages


class ParseFinitePositiveFloatTests(unittest.TestCase):
    def test_accepts_finite_positive(self):
        self.assertEqual(parse_finite_positive_float("2.5"), 2.5)
        self.assertEqual(parse_finite_positive_float(" 3 "), 3.0)
        self.assertEqual(parse_finite_positive_float(4), 4.0)
        self.assertEqual(parse_finite_positive_float(Decimal("1.5")), 1.5)

    def test_accepts_user_formatted_numbers(self):
        # Russian decimal comma, grouping spaces, currency decorations
        # copied from the rate prompt, and EN grouping commas.
        self.assertEqual(parse_finite_positive_float("62,40"), 62.4)
        self.assertEqual(parse_finite_positive_float("🪙 62.40₽"), 62.4)
        self.assertEqual(parse_finite_positive_float("🪙 62,40₽"), 62.4)
        self.assertEqual(parse_finite_positive_float("6 383.10"), 6383.1)
        self.assertEqual(parse_finite_positive_float("3 900 027"), 3900027.0)
        self.assertEqual(parse_finite_positive_float("1,234.56"), 1234.56)
        self.assertEqual(parse_finite_positive_float("1.234,56"), 1234.56)
        self.assertEqual(parse_finite_positive_float("$1,234.56"), 1234.56)
        self.assertEqual(parse_finite_positive_float("62.40 RUB"), 62.4)
        self.assertEqual(parse_finite_positive_float("62.40руб."), 62.4)

    def test_rejects_nan_inf_and_non_positive(self):
        for bad in (
            "nan",
            "NaN",
            "inf",
            "-inf",
            "Infinity",
            "1e999",
            "0",
            "-1",
            "-0.5",
            "abc",
            "",
            None,
            True,
            [],
            object(),
        ):
            self.assertIsNone(parse_finite_positive_float(bad), msg=repr(bad))


class ParseLimitRangeTests(unittest.TestCase):
    def test_valid_range(self):
        self.assertEqual(parse_limit_range("100-200"), (100.0, 200.0))
        self.assertEqual(parse_limit_range(" 100 - 200 "), (100.0, 200.0))
        self.assertEqual(parse_limit_range("5-5"), (5.0, 5.0))

    def test_invalid_ranges(self):
        for bad in (
            "200-100",
            "nan-5",
            "5-inf",
            "0-5",
            "-5-5",
            "5",
            "1-2-3",
            "abc-def",
            "",
            None,
            42,
        ):
            self.assertIsNone(parse_limit_range(bad), msg=repr(bad))


class RateGuardTests(unittest.TestCase):
    def test_amount_balance_with_bad_rate(self):
        for bad_rate in (None, 0, -1, float("nan"), float("inf")):
            self.assertEqual(
                asyncio.run(amount_balance_min_and_max("BTC", "rub", bad_rate)),
                (None, None),
                msg=repr(bad_rate),
            )

    def test_limits_with_bad_rate_or_amount(self):
        for bad_rate in (None, 0, float("nan"), float("inf")):
            self.assertEqual(
                asyncio.run(limits("RUB", "BTC", bad_rate, 1)),
                (None, None, None, None),
                msg=repr(bad_rate),
            )
        self.assertEqual(
            asyncio.run(limits("RUB", "BTC", 60000, float("nan"))),
            (None, None, None, None),
        )
        self.assertEqual(
            asyncio.run(limits("RUB", "BTC", 60000, None)),
            (None, None, None, None),
        )

    def test_limits_valid_unchanged(self):
        min_limit, max_limit, amount_currency, amount = asyncio.run(
            limits("RUB", "BTC", 60000, 2)
        )
        self.assertEqual((min_limit, max_limit), (100, 5_000_000))
        self.assertEqual(amount, 120000.0)


class MessageParityTests(unittest.TestCase):
    def test_ru_en_keys_match(self):
        # EN previously lacked buy-limit keys -> KeyError for English users.
        for section in _messages:
            self.assertEqual(
                set(_messages[section]["ru"].keys()),
                set(_messages[section]["en"].keys()),
                msg=f"key mismatch in section {section}",
            )


if __name__ == "__main__":
    unittest.main()
