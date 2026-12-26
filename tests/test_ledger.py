"""Ledger, idempotent ad creation, JSON payment ids, NamedTuple rows,
and the PaymentsAdmin->user-payment matching for buyer listings."""

import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import select

from src.database import dbsession
from src.database.dbase import DExecute, parse_payment_ids
from src.database.model import (
    AmountCryptoInfo,
    BanInfo,
    Models,
    OfferInfo,
    P2pMarketInfo,
    PaymentInfo,
    UserInfo,
    UserPaymentInfo,
)
from tests.dbsupport import AsyncDbTestCase


def dec(value):
    return Decimal(str(value))


class ParsePaymentIdsTests(unittest.TestCase):
    def test_json_csv_list_and_single(self):
        self.assertEqual(parse_payment_ids("[3, 7]"), [3, 7])
        self.assertEqual(parse_payment_ids("3,7"), [3, 7])
        self.assertEqual(parse_payment_ids("3"), [3])
        self.assertEqual(parse_payment_ids([3, "7"]), [3, 7])
        self.assertEqual(parse_payment_ids(5), [5])

    def test_invalid_and_empty(self):
        for bad in (None, "", "   ", "abc", "[bad", "{}", True, 3.5, object()):
            self.assertEqual(parse_payment_ids(bad), [], msg=repr(bad))

    def test_dedupes_and_skips_garbage_entries(self):
        self.assertEqual(parse_payment_ids('[3, 3, "x", 7]'), [3, 7])
        self.assertEqual(parse_payment_ids("3,,7,"), [3, 7])
        self.assertEqual(parse_payment_ids([True, 4]), [4])


class LedgerTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self._insert(
            Models.Payments,
            id=1,
            id_user=1,
            payment_method="Sberbank",
            payment_type="card",
            payment_data="1234567890",
            payment_title="t",
            payment_currency="RUB",
        )

    async def _ledger(self):
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.LedgerTransaction).order_by(Models.LedgerTransaction.id)
            )
            return result.scalars().all()

    async def _ad_ids(self):
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement.id).order_by(Models.Advertisement.id)
            )
            return result.scalars().all()

    async def _balance(self, user=1, crypto="BTC"):
        balance = await DExecute.select_one_balance_user(user, crypto)
        return None if balance is None else dec(balance)

    async def _create_ad(self, **kw):
        defaults = dict(
            crypto="BTC",
            currency="RUB",
            crypto_rates=60000,
            count="1.0",
            payment_method=[1],
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=False,
            status=False,
            id_user=1,
            type_add="sell",
            limit_deals=[100, 1000],
        )
        defaults.update(kw)
        return await DExecute.add_advertisement(**defaults)

    async def test_sell_create_writes_escrow_ledger(self):
        await self._set_balance("1.5")
        self.assertTrue(await self._create_ad(idempotency_key="key-1"))
        self.assertEqual(await self._balance(), Decimal("0.5"))

        rows = await self._ledger()
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row.id_user, 1)
        self.assertEqual(row.crypto, "BTC")
        self.assertEqual(dec(row.amount), Decimal("-1.0"))
        self.assertEqual(row.reason, "escrow_debit")
        self.assertEqual(row.offer_id, (await self._ad_ids())[0])
        self.assertEqual(row.idempotency_key, "key-1")
        self.assertIsNotNone(row.created_at)

    async def test_idempotent_replay_no_double_debit(self):
        await self._set_balance("1.5")
        self.assertTrue(await self._create_ad(idempotency_key="key-1"))
        # Telegram redelivery / double-tap: same key, must be a no-op success.
        self.assertTrue(await self._create_ad(idempotency_key="key-1"))
        self.assertEqual(await self._balance(), Decimal("0.5"))
        self.assertEqual(len(await self._ad_ids()), 1)
        self.assertEqual(len(await self._ledger()), 1)

    async def test_buy_create_ledger_offer_created_zero(self):
        await self._set_balance("1.5")
        self.assertTrue(await self._create_ad(type_add="buy", count="10"))
        self.assertEqual(await self._balance(), Decimal("1.5"))
        rows = await self._ledger()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].reason, "offer_created")
        self.assertEqual(dec(rows[0].amount), Decimal("0"))

    async def test_delete_refund_ledger(self):
        await self._set_balance("1.5")
        self.assertTrue(await self._create_ad(idempotency_key="key-1"))
        ad_id = (await self._ad_ids())[0]

        self.assertTrue(await DExecute.delete_offer_with_refund(1, ad_id))
        self.assertEqual(await self._balance(), Decimal("1.5"))
        rows = await self._ledger()
        self.assertEqual([r.reason for r in rows], ["escrow_debit", "escrow_refund"])
        self.assertEqual(dec(rows[1].amount), Decimal("1.0"))
        self.assertEqual(rows[1].offer_id, ad_id)

        # Repeated delete: no-op, no extra ledger row.
        self.assertFalse(await DExecute.delete_offer_with_refund(1, ad_id))
        self.assertEqual(len(await self._ledger()), 2)

    async def test_volume_adjust_ledger(self):
        await self._set_balance("2.0")
        self.assertTrue(await self._create_ad())
        ad_id = (await self._ad_ids())[0]

        self.assertTrue(await DExecute.update_crypto_volume(1, ad_id, "0.4"))
        self.assertTrue(await DExecute.update_crypto_volume(1, ad_id, "1.4"))

        rows = await self._ledger()
        self.assertEqual(
            [(r.reason, dec(r.amount)) for r in rows],
            [
                ("escrow_debit", Decimal("-1.0")),
                ("escrow_adjust", Decimal("0.6")),
                ("escrow_adjust", Decimal("-1.0")),
            ],
        )
        self.assertTrue(all(r.offer_id == ad_id for r in rows))

    async def test_manual_balance_ledger(self):
        await self._set_balance("1.0")
        self.assertTrue(
            await DExecute.update_crypto_balance(1, "BTC", "0.25", method=True)
        )
        # Failed debit writes no ledger row.
        self.assertFalse(
            await DExecute.update_crypto_balance(1, "BTC", "99", method=True)
        )
        self.assertTrue(
            await DExecute.update_crypto_balance(1, "ETH", "3", method=False)
        )

        rows = await self._ledger()
        self.assertEqual(
            [(r.reason, r.crypto, dec(r.amount)) for r in rows],
            [
                ("balance_debit", "BTC", Decimal("-0.25")),
                ("balance_credit", "ETH", Decimal("3")),
            ],
        )

    async def test_create_rejects_foreign_payment_id(self):
        await self._insert(
            Models.Payments,
            id=2,
            id_user=2,
            payment_method="Sberbank",
            payment_type="card",
            payment_data="1234567890",
            payment_title="t",
            payment_currency="RUB",
        )
        await self._set_balance("2.0")
        self.assertFalse(await self._create_ad(payment_method=[2]))
        self.assertFalse(await self._create_ad(payment_method=[1, 2]))
        self.assertFalse(await self._create_ad(payment_method=[]))
        self.assertEqual(await self._balance(), Decimal("2.0"))
        self.assertEqual(await self._ad_ids(), [])
        self.assertEqual(await self._ledger(), [])


class NamedTupleRowTests(AsyncDbTestCase):
    async def test_select_user_all_info_named_access(self):
        await self._insert(
            Models.Users,
            id_user=42,
            name="Ivan",
            lastname="Petrov",
            username="ivan",
            positive_reviews=3,
            negative_reviews=1,
            date=date(2024, 1, 1),
            lang_code="ru",
            currency="RUB",
        )
        user = await DExecute.select_user_all_info(42)
        self.assertIsInstance(user, UserInfo)
        self.assertIsInstance(user, tuple)
        self.assertEqual(user[8], "ru")
        self.assertEqual(user.lang_code, "ru")
        self.assertEqual(user.currency, "RUB")
        self.assertEqual(user[7], "RUB")
        self.assertEqual(user.id_user, 42)

    async def test_other_rows_named_access(self):
        await self._insert(
            Models.BanSystem, id_user=42, description="spam", date=date(2099, 1, 1)
        )
        ban = await DExecute.is_user_ban(42)
        self.assertIsInstance(ban, BanInfo)
        self.assertEqual(ban.date, ban[2])
        self.assertEqual(ban.description, "spam")

        await self._insert(
            Models.P2PMarketUser, id_user=42, agreement=True, currency_market="RUB"
        )
        market = await DExecute.select_user_p2p_market(42)
        self.assertIsInstance(market, P2pMarketInfo)
        self.assertEqual(market.currency_market, "RUB")
        self.assertEqual(market[1], "RUB")

        await self._insert(
            Models.Payments,
            id=1,
            id_user=42,
            payment_method="Sberbank",
            payment_type="card",
            payment_data="1234567890",
            payment_title="t",
            payment_currency="RUB",
        )
        info = await DExecute.select_payment_info(42, 1)
        self.assertIsInstance(info, PaymentInfo)
        self.assertEqual(info.payment_data, "1234567890")
        self.assertEqual(info[4], "1234567890")

        first = await DExecute.select_payments_method(42, True)
        self.assertIsInstance(first, UserPaymentInfo)
        self.assertEqual(first.id, 1)
        self.assertEqual(first[5], 1)

        ad_id = await self._insert_ad(user=42)
        offer = await DExecute.select_offer(ad_id, id_user=42)
        self.assertIsInstance(offer, OfferInfo)
        self.assertEqual(offer.id_user, 42)
        self.assertEqual(offer[10], 42)
        self.assertEqual(offer.id, ad_id)

        amount = await DExecute.select_advertisement_crypto(42, "BTC")
        self.assertIsInstance(amount, AmountCryptoInfo)
        self.assertEqual(amount.crypto, "BTC")


class AdvertisementUserMethodTests(AsyncDbTestCase):
    async def _active_ad(self, payment_method, *, type_add="buy", advertisement=True):
        await self._insert(
            Models.Advertisement,
            crypto="BTC",
            currency="RUB",
            crypto_rates=60000,
            count=Decimal("1.0"),
            payment_method=payment_method,
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=advertisement,
            status=False,
            id_user=1,
            type_add=type_add,
            limit_deals_min=100.0,
            limit_deals_max=1000.0,
        )
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement.id).order_by(Models.Advertisement.id.desc())
            )
            return result.scalars().first()

    async def test_matches_via_payments_admin_bridge(self):
        await self._insert(
            Models.PaymentsAdmin,
            id=10,
            name="Sberbank_RUB",
            type="card_RUB",
            currency="RUB",
        )
        await self._insert(
            Models.Payments,
            id=1,
            id_user=1,
            payment_method="Sberbank",
            payment_type="card",
            payment_data="1234567890",
            payment_title="t",
            payment_currency="RUB",
        )
        json_ad = await self._active_ad("[1]")
        csv_ad = await self._active_ad("1")  # legacy CSV storage
        inactive = await self._active_ad("[1]", advertisement=False)
        other_type = await self._active_ad("[1]", type_add="sell")

        matched = await DExecute.select_advertisement_user_method(
            "BTC", "RUB", "10", "buy"
        )
        self.assertIsNotNone(matched)
        matched_ids = {ad.id for ad in matched}
        self.assertEqual(matched_ids, {json_ad, csv_ad})
        self.assertNotIn(inactive, matched_ids)
        self.assertNotIn(other_type, matched_ids)

        # Unknown catalogue id / no matching payment records -> None.
        self.assertIsNone(
            await DExecute.select_advertisement_user_method("BTC", "RUB", "999", "buy")
        )
        self.assertIsNone(
            await DExecute.select_advertisement_user_method("ETH", "RUB", "10", "buy")
        )


if __name__ == "__main__":
    unittest.main()
