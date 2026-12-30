"""Bulk query paths: currency upsert, ad counts, payment records lookup.

These pin the optimised implementations (single-digit statement counts
instead of per-row round-trips) and their observable semantics.
"""

import os
import sys
import unittest
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)

from sqlalchemy import event, update

from src.database import dbsession
from src.database.dbase import DExecute
from src.database.model import Models
from src.filters.filter import crypto_rate_from_map
from tests.dbsupport import AsyncDbTestCase


class BulkUpsertTests(AsyncDbTestCase):
    async def test_insert_then_bulk_update_mixed(self):
        await DExecute.update_currency({"BTCUSDT": 60000.0, "ETHUSDT": 3000.0})
        await DExecute.update_currency({"BTCUSDT": 61000.0, "SOLUSDT": 150.0})
        self.assertEqual(await DExecute.select_one_crypto_rates("BTCUSDT"), 61000.0)
        self.assertEqual(await DExecute.select_one_crypto_rates("ETHUSDT"), 3000.0)
        self.assertEqual(await DExecute.select_one_crypto_rates("SOLUSDT"), 150.0)

    async def test_update_currency_uses_few_statements(self):
        statements = []

        def listener(conn, cursor, statement, parameters, context, executemany):
            if (
                statement.lstrip()
                .upper()
                .startswith(("SELECT", "INSERT", "UPDATE", "DELETE"))
            ):
                statements.append(statement)

        event.listen(self.engine.sync_engine, "before_cursor_execute", listener)
        try:
            await DExecute.update_currency(
                {f"COIN{i}USDT": float(i) for i in range(40)}
            )
            insert_count = len(statements)
            statements.clear()
            await DExecute.update_currency(
                {f"COIN{i}USDT": float(i + 1) for i in range(40)}
            )
            update_count = len(statements)
        finally:
            event.remove(self.engine.sync_engine, "before_cursor_execute", listener)
        # Bulk path: 1 SELECT + 1 executemany instead of 2 statements/symbol.
        self.assertLessEqual(insert_count, 4)
        self.assertLessEqual(update_count, 4)

    async def test_update_currency_empty_is_noop(self):
        await DExecute.update_currency({})
        self.assertIsNone(await DExecute.select_one_crypto_rates("BTCUSDT"))


class AdCountsTests(AsyncDbTestCase):
    async def test_counts_grouped_by_crypto(self):
        self.assertEqual(await DExecute.select_crypto_ad_counts(), {})
        await self._insert_ad(crypto="BTC")
        await self._insert_ad(crypto="BTC")
        await self._insert_ad(crypto="ETH")
        # Market badges count published ads only (the listing filter).
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            await session.execute(
                update(Models.Advertisement).values(advertisement=True)
            )
        await self._insert_ad(crypto="BTC")  # unpublished draft: not counted
        self.assertEqual(await DExecute.select_crypto_ad_counts(), {"BTC": 2, "ETH": 1})

    async def test_counts_filtered_by_currency_type_and_owner(self):
        # Published: RUB sell (user 2), USD sell (user 2), RUB buy (user 2),
        # RUB sell (user 1), ETH RUB sell (user 2). Plus one RUB draft.
        await self._insert_ad(user=2, type_add="sell", currency="RUB", published=True)
        await self._insert_ad(user=2, type_add="sell", currency="USD", published=True)
        await self._insert_ad(user=2, type_add="buy", currency="RUB", published=True)
        await self._insert_ad(user=1, type_add="sell", currency="RUB", published=True)
        await self._insert_ad(
            user=2, type_add="sell", currency="RUB", published=True, crypto="ETH"
        )
        await self._insert_ad(user=2, type_add="sell", currency="RUB", published=False)

        self.assertEqual(await DExecute.select_crypto_ad_counts(), {"BTC": 4, "ETH": 1})
        self.assertEqual(
            await DExecute.select_crypto_ad_counts(currency="RUB"),
            {"BTC": 3, "ETH": 1},
        )
        self.assertEqual(
            await DExecute.select_crypto_ad_counts(currency="RUB", type_add="sell"),
            {"BTC": 2, "ETH": 1},
        )
        self.assertEqual(
            await DExecute.select_crypto_ad_counts(
                currency="RUB", type_add="sell", exclude_user_id=1
            ),
            {"BTC": 1, "ETH": 1},
        )
        self.assertEqual(
            await DExecute.select_crypto_ad_counts(
                currency="USD", type_add="sell", exclude_user_id=1
            ),
            {"BTC": 1},
        )

    async def test_counts_exclude_dust_volume(self):
        # Published but remaining volume cannot satisfy the minimum
        # limit (0 * rate < min): the offers list hides such ads, so
        # the coin badge must not count them either.
        await self._insert_ad(crypto="BTC", published=True)
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            await session.execute(
                update(Models.Advertisement).values(count=Decimal("0"))
            )

        self.assertEqual(await DExecute.select_crypto_ad_counts(), {})
        self.assertEqual(
            await DExecute.select_crypto_ad_counts(
                currency="RUB", type_add="sell", exclude_user_id=999
            ),
            {},
        )

    async def test_single_count_keeps_none_semantics(self):
        self.assertIsNone(
            await DExecute.select_count_create_type_crypto_advertisement("BTC")
        )
        await self._insert_ad(crypto="BTC")
        self.assertEqual(
            await DExecute.select_count_create_type_crypto_advertisement("BTC"), 1
        )


class PaymentsByIdsTests(AsyncDbTestCase):
    async def _payment(self, pid, user, method="Card", data="4111111111111111"):
        await self._insert(
            Models.Payments,
            id=pid,
            id_user=user,
            payment_method=method,
            payment_type="card",
            payment_data=data,
            payment_title="Main",
            payment_currency="RUB",
        )

    async def test_bulk_lookup_scoped_and_filtered(self):
        await self._payment(101, 1)
        await self._payment(102, 2, method="SBP")
        records = await DExecute.select_payments_by_ids(
            1, [101, 102, 999, "junk", None]
        )
        # Foreign (102) and unknown (999) ids are absent; junky input skipped.
        self.assertEqual(set(records), {101})
        self.assertEqual(records[101].payment_method, "Card")
        self.assertEqual(records[101].payment_data, "4111111111111111")

    async def test_empty_inputs(self):
        self.assertEqual(await DExecute.select_payments_by_ids(1, []), {})
        self.assertEqual(await DExecute.select_payments_by_ids(1, None), {})


class CryptoRateFromMapTests(unittest.TestCase):
    """Parity with one_crypto_rate semantics, without DB access."""

    def test_usdt_usd_is_one(self):
        self.assertEqual(crypto_rate_from_map("USDT", "USD", {}), 1)

    def test_rub_lookup_from_map(self):
        rates = {"BTCRUB": 5_400_000.0, "USDTRUB": 90.0}
        self.assertEqual(crypto_rate_from_map("BTC", "RUB", rates), 5_400_000.0)
        self.assertEqual(crypto_rate_from_map("USDT", "RUB", rates), 90.0)

    def test_usd_lookup_uses_usdt_pair(self):
        rates = {"BTCUSDT": 60000.0}
        self.assertEqual(crypto_rate_from_map("BTC", "USD", rates), 60000.0)

    def test_missing_symbol_none_and_unsupported_combo_zero(self):
        self.assertIsNone(crypto_rate_from_map("SOL", "RUB", {}))
        self.assertEqual(crypto_rate_from_map("BTC", "EUR", {"BTCEUR": 1.0}), 0)


if __name__ == "__main__":
    unittest.main()
