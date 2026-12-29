"""Deal/order flow: reservation, roles, escrow moves, expiry, idempotency."""

import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import os

os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from sqlalchemy import select, update

from src.database import dbsession
from src.database.dbase import DExecute
from src.database.model import Models
from tests.dbsupport import AsyncDbTestCase


def dec(value):
    return Decimal(str(value))


class DealFlowTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        # user 1 plans to be the seller/offer owner, user 2 the counterparty.
        await self._insert(
            Models.Payments,
            id=1,
            id_user=1,
            payment_method="Sberbank",
            payment_type="card",
            payment_data="1111222233334444",
            payment_title="t",
            payment_currency="RUB",
        )
        await self._insert(
            Models.Payments,
            id=2,
            id_user=2,
            payment_method="Sberbank",
            payment_type="card",
            payment_data="5555666677778888",
            payment_title="t",
            payment_currency="RUB",
        )

    async def _balance(self, user=1, crypto="BTC"):
        balance = await DExecute.select_one_balance_user(user, crypto)
        return None if balance is None else dec(balance)

    async def _ledger(self):
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.LedgerTransaction).order_by(Models.LedgerTransaction.id)
            )
            return result.scalars().all()

    async def _create_ad(self, *, type_add="sell", count="1.0", user=1, payment=1):
        ok = await DExecute.add_advertisement(
            crypto="BTC",
            currency="RUB",
            crypto_rates=60000,
            count=count,
            payment_method=[payment],
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=True,
            status=False,
            id_user=user,
            type_add=type_add,
            limit_deals=[100, 100000],
        )
        self.assertTrue(ok)
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement.id).order_by(Models.Advertisement.id.desc())
            )
            return result.scalars().first()

    async def _offer_count(self, ad_id):
        offer = await DExecute.select_offer(ad_id)
        return dec(offer.count)

    async def test_sell_order_full_lifecycle(self):
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")
        self.assertEqual(await self._balance(user=1), Decimal("0.5"))

        order = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="dk1")
        self.assertIsNotNone(order)
        self.assertEqual(order.status, "awaiting_seller")
        self.assertEqual((order.buyer_id, order.seller_id), (2, 1))
        self.assertEqual(dec(order.amount_fiat), Decimal("24000"))
        self.assertEqual(await self._offer_count(ad_id), Decimal("0.6"))

        # Seller cannot confirm receipt before payment; seller cannot "pay".
        self.assertFalse(
            await DExecute.transition_order(order.id, 1, "confirm_receipt")
        )
        self.assertFalse(
            await DExecute.transition_order(order.id, 1, "confirm_payment")
        )
        # Strangers cannot act at all.
        self.assertFalse(
            await DExecute.transition_order(order.id, 99, "confirm_payment")
        )
        # The buyer cannot pay before acceptance, and is not the acceptor.
        self.assertFalse(
            await DExecute.transition_order(order.id, 2, "confirm_payment")
        )
        self.assertFalse(await DExecute.transition_order(order.id, 2, "accept"))
        self.assertFalse(await DExecute.transition_order(order.id, 99, "accept"))

        # Seller (offer owner) accepts: payment timer starts.
        self.assertTrue(await DExecute.transition_order(order.id, 1, "accept"))
        self.assertEqual((await DExecute.select_order(order.id)).status, "created")

        self.assertTrue(await DExecute.transition_order(order.id, 2, "confirm_payment"))
        # Replays and late cancels are rejected by the state machine.
        self.assertFalse(
            await DExecute.transition_order(order.id, 2, "confirm_payment")
        )
        self.assertFalse(await DExecute.transition_order(order.id, 2, "cancel"))

        # Coins cannot be sent before the seller marks receipt, and
        # only the seller can do either step.
        self.assertFalse(await DExecute.transition_order(order.id, 1, "send_coins"))
        self.assertFalse(
            await DExecute.transition_order(order.id, 2, "confirm_receipt")
        )
        self.assertTrue(await DExecute.transition_order(order.id, 1, "confirm_receipt"))
        mid = await DExecute.select_order(order.id)
        self.assertEqual(mid.status, "receipt_confirmed")
        self.assertEqual(await self._balance(user=2), None)
        self.assertFalse(await DExecute.transition_order(order.id, 2, "send_coins"))

        self.assertTrue(await DExecute.transition_order(order.id, 1, "send_coins"))
        done = await DExecute.select_order(order.id)
        self.assertEqual(done.status, "completed")
        self.assertEqual(await self._balance(user=2), Decimal("0.4"))

        reasons = [(r.id_user, r.reason, dec(r.amount)) for r in await self._ledger()]
        self.assertIn((1, "escrow_debit", Decimal("-1.0")), reasons)
        self.assertIn((1, "order_reserved", Decimal("0")), reasons)
        self.assertIn((2, "escrow_release", Decimal("0.4")), reasons)

    async def test_buy_order_cancel_refunds_seller_escrow(self):
        await self._set_balance("1.0", user=2)
        ad_id = await self._create_ad(type_add="buy", count="2.0", user=1)
        # Buy ad owner (user 1) is the crypto buyer; actor user 2 sells.
        order = await DExecute.create_order(ad_id, 2, "0.5", 2, idempotency_key="dk2")
        self.assertIsNotNone(order)
        self.assertEqual((order.buyer_id, order.seller_id), (1, 2))
        self.assertEqual(await self._balance(user=2), Decimal("0.5"))
        self.assertEqual(await self._offer_count(ad_id), Decimal("1.5"))

        self.assertTrue(await DExecute.transition_order(order.id, 2, "cancel"))

        self.assertEqual(await self._balance(user=2), Decimal("1.0"))
        self.assertEqual(await self._offer_count(ad_id), Decimal("2.0"))
        self.assertEqual((await DExecute.select_order(order.id)).status, "cancelled")
        reasons = [(r.id_user, r.reason, dec(r.amount)) for r in await self._ledger()]
        self.assertIn((2, "order_escrow_debit", Decimal("-0.5")), reasons)
        self.assertIn((2, "escrow_refund", Decimal("0.5")), reasons)

    async def test_buy_order_completion_credits_offer_owner(self):
        await self._set_balance("1.0", user=2)
        ad_id = await self._create_ad(type_add="buy", count="2.0", user=1)
        order = await DExecute.create_order(ad_id, 2, "0.5", 2, idempotency_key="dk3")
        self.assertTrue(await DExecute.transition_order(order.id, 1, "accept"))
        self.assertTrue(await DExecute.transition_order(order.id, 1, "confirm_payment"))
        self.assertTrue(await DExecute.transition_order(order.id, 2, "confirm_receipt"))
        self.assertEqual(
            (await DExecute.select_order(order.id)).status, "receipt_confirmed"
        )
        self.assertTrue(await DExecute.transition_order(order.id, 2, "send_coins"))
        self.assertEqual(await self._balance(user=1), Decimal("0.5"))
        self.assertEqual(await self._balance(user=2), Decimal("0.5"))

    async def test_create_order_rejections(self):
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")

        # Oversell beyond available volume.
        self.assertIsNone(await DExecute.create_order(ad_id, 2, "2.0", 1))
        # Own offer.
        self.assertIsNone(await DExecute.create_order(ad_id, 1, "0.1", 1))
        # Payment record owned by the actor, not the offer owner.
        self.assertIsNone(await DExecute.create_order(ad_id, 2, "0.1", 2))
        # Unknown payment / invalid amounts.
        self.assertIsNone(await DExecute.create_order(ad_id, 2, "0.1", 999))
        self.assertIsNone(await DExecute.create_order(ad_id, 2, "0", 1))
        self.assertIsNone(await DExecute.create_order(ad_id, 2, float("nan"), 1))
        self.assertIsNone(await DExecute.create_order(99999, 2, "0.1", 1))
        self.assertEqual(await self._offer_count(ad_id), Decimal("1.0"))

        # Inactive offer cannot be accepted.
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            await session.execute(
                update(Models.Advertisement)
                .where(Models.Advertisement.id == ad_id)
                .values(advertisement=False)
            )
        self.assertIsNone(await DExecute.create_order(ad_id, 2, "0.1", 1))

    async def test_create_order_insufficient_seller_funds_buy_offer(self):
        # Actor (seller) has no BTC balance row at all for a buy offer.
        ad_id = await self._create_ad(type_add="buy", count="2.0", user=1)
        self.assertIsNone(await DExecute.create_order(ad_id, 2, "0.5", 2))
        self.assertEqual(await self._offer_count(ad_id), Decimal("2.0"))

    async def test_idempotent_replay_single_reservation(self):
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")
        first = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="dk1")
        second = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="dk1")
        self.assertEqual(first.id, second.id)
        self.assertEqual(await self._offer_count(ad_id), Decimal("0.6"))
        reserved = [r for r in await self._ledger() if r.reason == "order_reserved"]
        self.assertEqual(len(reserved), 1)

    async def test_expire_orders_releases_reservation(self):
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")
        order = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="dk9")
        self.assertEqual(await self._offer_count(ad_id), Decimal("0.6"))

        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            await session.execute(
                update(Models.Orders)
                .where(Models.Orders.id == order.id)
                .values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
            )
        self.assertEqual(len(await DExecute.expire_orders()), 1)
        self.assertEqual((await DExecute.select_order(order.id)).status, "expired")
        self.assertEqual(await self._offer_count(ad_id), Decimal("1.0"))
        # Second sweep is a no-op.
        self.assertEqual(len(await DExecute.expire_orders()), 0)

    async def test_dispute_freezes_escrow(self):
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")
        order = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="dk5")
        self.assertTrue(await DExecute.transition_order(order.id, 1, "accept"))
        self.assertTrue(await DExecute.transition_order(order.id, 2, "confirm_payment"))
        self.assertTrue(await DExecute.transition_order(order.id, 2, "dispute"))
        self.assertEqual((await DExecute.select_order(order.id)).status, "disputed")
        self.assertFalse(
            await DExecute.transition_order(order.id, 1, "confirm_receipt")
        )
        self.assertFalse(await DExecute.transition_order(order.id, 1, "cancel"))
        self.assertEqual(await self._balance(user=2), None)

    async def test_delete_and_volume_guards_with_active_order(self):
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")
        order = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="dk7")

        self.assertFalse(await DExecute.delete_offer_with_refund(1, ad_id))
        self.assertFalse(await DExecute.update_crypto_volume(1, ad_id, "0.9"))
        self.assertEqual(await self._balance(user=1), Decimal("0.5"))

        self.assertTrue(await DExecute.transition_order(order.id, 2, "cancel"))
        # Reservation restored; delete now refunds the full remaining escrow.
        self.assertTrue(await DExecute.delete_offer_with_refund(1, ad_id))
        self.assertEqual(await self._balance(user=1), Decimal("1.5"))

    async def test_select_user_orders_and_scoping(self):
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")
        order = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="dk8")

        self.assertEqual(
            [o.id for o in await DExecute.select_user_orders(2)], [order.id]
        )
        self.assertEqual(
            [o.id for o in await DExecute.select_user_orders(1)], [order.id]
        )
        self.assertEqual(await DExecute.select_user_orders(99), [])
        self.assertIsNone(await DExecute.select_order(order.id, id_user=99))
        self.assertIsNotNone(await DExecute.select_order(order.id, id_user=2))

    async def test_create_order_enforces_fiat_limits(self):
        await self._set_balance("5.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="5.0")
        # 0.001 BTC * 60000 = 60 RUB < min limit 100.
        self.assertIsNone(
            await DExecute.create_order(ad_id, 2, "0.001", 1, idempotency_key="lim1")
        )
        # 1.7 BTC * 60000 = 102000 RUB > max limit 100000.
        self.assertIsNone(
            await DExecute.create_order(ad_id, 2, "1.7", 1, idempotency_key="lim2")
        )
        # Inside the limits: 1.6 BTC -> 96000 RUB.
        order = await DExecute.create_order(ad_id, 2, "1.6", 1, idempotency_key="lim3")
        self.assertIsNotNone(order)
        self.assertEqual(dec(order.amount_fiat), Decimal("96000"))

    async def test_confirm_payment_after_expiry_rejected(self):
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")
        order = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="exp1")
        self.assertIsNotNone(order)
        self.assertTrue(await DExecute.transition_order(order.id, 1, "accept"))
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            await session.execute(
                update(Models.Orders)
                .where(Models.Orders.id == order.id)
                .values(expires_at=datetime.now(timezone.utc) - timedelta(minutes=1))
            )
        # Buyer cannot confirm payment on an already-expired deal.
        self.assertFalse(
            await DExecute.transition_order(order.id, 2, "confirm_payment")
        )
        self.assertEqual((await DExecute.select_order(order.id)).status, "created")
        # ...but the background sweep still expires it afterwards.
        self.assertEqual(len(await DExecute.expire_orders()), 1)
        self.assertEqual((await DExecute.select_order(order.id)).status, "expired")

    async def test_buy_order_payment_must_be_sellers(self):
        await self._set_balance("1.0", user=2)
        ad_id = await self._create_ad(type_add="buy", count="2.0", user=1)
        # Offer owner's (buyer's) record is NOT the fiat destination.
        self.assertIsNone(
            await DExecute.create_order(ad_id, 2, "0.5", 1, idempotency_key="bp1")
        )
        # Seller-actor's own record is.
        order = await DExecute.create_order(ad_id, 2, "0.5", 2, idempotency_key="bp2")
        self.assertIsNotNone(order)
        self.assertEqual(order.payment_id, 2)
        self.assertEqual(order.seller_id, 2)

    async def test_delete_payment_blocked_while_deal_active(self):
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")
        order = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="del1")
        self.assertIsNotNone(order)
        self.assertFalse(await DExecute.delete_payment(1, 1))
        self.assertIsNotNone(await DExecute.select_payment_info(1, 1))
        self.assertTrue(await DExecute.transition_order(order.id, 2, "cancel"))
        self.assertTrue(await DExecute.delete_payment(1, 1))
        self.assertIsNone(await DExecute.select_payment_info(1, 1))

    async def test_dispute_resolution_release_and_refund(self):
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")

        # Release: disputed escrow is credited to the buyer.
        order = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="dr1")
        self.assertTrue(await DExecute.transition_order(order.id, 1, "accept"))
        self.assertTrue(await DExecute.transition_order(order.id, 2, "confirm_payment"))
        # Not disputed yet: resolution is a no-op.
        self.assertIsNone(await DExecute.resolve_dispute(order.id, "release"))
        self.assertTrue(await DExecute.transition_order(order.id, 2, "dispute"))
        self.assertIsNone(await DExecute.resolve_dispute(order.id, "bogus"))
        resolved = await DExecute.resolve_dispute(order.id, "release")
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved.status, "completed")
        self.assertEqual(await self._balance(user=2), Decimal("0.4"))
        # Already decided: second resolution does nothing.
        self.assertIsNone(await DExecute.resolve_dispute(order.id, "refund"))

        # Refund (sell offer): reservation returns to the ad.
        order2 = await DExecute.create_order(ad_id, 2, "0.3", 1, idempotency_key="dr2")
        self.assertTrue(await DExecute.transition_order(order2.id, 1, "accept"))
        self.assertTrue(
            await DExecute.transition_order(order2.id, 2, "confirm_payment")
        )
        self.assertTrue(await DExecute.transition_order(order2.id, 1, "dispute"))
        self.assertEqual(
            [o.id for o in await DExecute.select_disputed_orders()], [order2.id]
        )
        resolved2 = await DExecute.resolve_dispute(order2.id, "refund")
        self.assertEqual(resolved2.status, "cancelled")
        # 1.0 - 0.4 (released) - 0.3 reserved + 0.3 refunded = 0.6.
        self.assertEqual(await self._offer_count(ad_id), Decimal("0.6"))
        self.assertEqual(await self._balance(user=2), Decimal("0.4"))
        self.assertEqual(await DExecute.select_disputed_orders(), [])

        # Refund (buy offer): seller escrow debit is returned.
        # (User 2 balance is 0.4 BTC from the release above.)
        buy_ad = await self._create_ad(type_add="buy", count="2.0", user=1)
        border = await DExecute.create_order(buy_ad, 2, "0.3", 2, idempotency_key="dr3")
        self.assertTrue(await DExecute.transition_order(border.id, 1, "accept"))
        self.assertTrue(
            await DExecute.transition_order(border.id, 1, "confirm_payment")
        )
        self.assertTrue(await DExecute.transition_order(border.id, 2, "dispute"))
        self.assertEqual(await self._balance(user=2), Decimal("0.1"))
        resolved3 = await DExecute.resolve_dispute(border.id, "refund")
        self.assertEqual(resolved3.status, "cancelled")
        self.assertEqual(await self._balance(user=2), Decimal("0.4"))

    async def test_seller_reject_cancels_and_restores_volume(self):
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")
        order = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="rej1")
        self.assertEqual(order.status, "awaiting_seller")
        self.assertEqual(await self._offer_count(ad_id), Decimal("0.6"))

        # Only the offer owner (seller) may reject.
        self.assertFalse(await DExecute.transition_order(order.id, 2, "reject"))
        self.assertTrue(await DExecute.transition_order(order.id, 1, "reject"))

        self.assertEqual((await DExecute.select_order(order.id)).status, "cancelled")
        self.assertEqual(await self._offer_count(ad_id), Decimal("1.0"))
        # No further transitions out of a rejected deal.
        self.assertFalse(await DExecute.transition_order(order.id, 1, "accept"))
        self.assertFalse(
            await DExecute.transition_order(order.id, 2, "confirm_payment")
        )

    async def test_buy_offer_acceptor_is_the_buyer(self):
        await self._set_balance("1.0", user=2)
        ad_id = await self._create_ad(type_add="buy", count="2.0", user=1)
        order = await DExecute.create_order(
            ad_id, 2, "0.5", 2, idempotency_key="acc-buy"
        )
        self.assertEqual(order.status, "awaiting_seller")
        # The initiating seller cannot accept his own deal, and the
        # buyer cannot pay before acceptance.
        self.assertFalse(await DExecute.transition_order(order.id, 2, "accept"))
        self.assertFalse(
            await DExecute.transition_order(order.id, 1, "confirm_payment")
        )
        # Offer owner == buyer accepts; then the usual flow completes.
        self.assertTrue(await DExecute.transition_order(order.id, 1, "accept"))
        self.assertEqual((await DExecute.select_order(order.id)).status, "created")
        self.assertTrue(await DExecute.transition_order(order.id, 1, "confirm_payment"))
        self.assertTrue(await DExecute.transition_order(order.id, 2, "confirm_receipt"))
        self.assertTrue(await DExecute.transition_order(order.id, 2, "send_coins"))
        self.assertEqual(await self._balance(user=1), Decimal("0.5"))

    async def test_ad_volume_below_min_limit_rejected(self):
        await self._set_balance("1.5", user=1)
        # 0.001 * 60000 = 60 RUB total < 100 RUB minimum limit: the ad
        # could never satisfy even one minimum order.
        ok = await DExecute.add_advertisement(
            crypto="BTC",
            currency="RUB",
            crypto_rates=60000,
            count="0.001",
            payment_method=[1],
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=True,
            status=False,
            id_user=1,
            type_add="sell",
            limit_deals=[100, 1000],
        )
        self.assertFalse(ok)
        self.assertEqual(await self._balance(user=1), Decimal("1.5"))

    async def test_offer_sellable_volume_helper_and_fmt(self):
        from types import SimpleNamespace

        from src.database.ads_repo import _offer_has_sellable_volume
        from src.handlers.user.deals import _fmt_decimal

        dead = SimpleNamespace(
            count=Decimal("0.44298604"),
            crypto_rates=Decimal("64.3166"),
            limit_deals_min=Decimal("100"),
        )
        healthy = SimpleNamespace(
            count=Decimal("2"),
            crypto_rates=Decimal("64.3166"),
            limit_deals_min=Decimal("100"),
        )
        legacy = SimpleNamespace(count=None, crypto_rates=None, limit_deals_min=None)
        self.assertFalse(_offer_has_sellable_volume(dead))
        self.assertTrue(_offer_has_sellable_volume(healthy))
        self.assertTrue(_offer_has_sellable_volume(legacy))

        self.assertEqual(_fmt_decimal("100.00000000"), "100")
        self.assertEqual(_fmt_decimal("64.31660000"), "64.3166")
        self.assertEqual(_fmt_decimal("0.44298604"), "0.44298604")
        self.assertEqual(_fmt_decimal("157.347111968508"), "157.34711197")

    async def test_dispute_from_receipt_confirmed(self):
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")
        order = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="drc1")
        self.assertTrue(await DExecute.transition_order(order.id, 1, "accept"))
        self.assertTrue(await DExecute.transition_order(order.id, 2, "confirm_payment"))
        self.assertTrue(await DExecute.transition_order(order.id, 1, "confirm_receipt"))
        # Buyer can still dispute after the receipt step; coins stay frozen.
        self.assertTrue(await DExecute.transition_order(order.id, 2, "dispute"))
        self.assertFalse(await DExecute.transition_order(order.id, 1, "send_coins"))

        resolved = await DExecute.resolve_dispute(order.id, "refund")
        self.assertEqual(resolved.status, "cancelled")
        self.assertEqual(await self._offer_count(ad_id), Decimal("1.0"))
        self.assertEqual(await self._balance(user=2), None)

    async def test_reviews_after_completion_and_counters(self):
        await self._insert(Models.Users, id_user=1, lang_code="en", currency="RUB")
        await self._insert(Models.Users, id_user=2, lang_code="en", currency="RUB")
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")
        order = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="rev1")

        # Not completed yet: reviews are refused.
        self.assertFalse(await DExecute.create_order_review(order.id, 2, 1))

        self.assertTrue(await DExecute.transition_order(order.id, 1, "accept"))
        self.assertTrue(await DExecute.transition_order(order.id, 2, "confirm_payment"))
        self.assertTrue(await DExecute.transition_order(order.id, 1, "confirm_receipt"))
        self.assertTrue(await DExecute.transition_order(order.id, 1, "send_coins"))

        async def counters(user_id):
            pool = await dbsession.create_session_pool()
            async with pool.begin() as session:
                row = (
                    await session.execute(
                        select(Models.Users).where(Models.Users.id_user == user_id)
                    )
                ).scalar_one()
                return (
                    row.positive_reviews or 0,
                    row.negative_reviews or 0,
                )

        self.assertFalse(await DExecute.has_order_review(order.id, 2))
        # Strangers and invalid ratings cannot review.
        self.assertFalse(await DExecute.create_order_review(order.id, 99, 1))
        self.assertFalse(await DExecute.create_order_review(order.id, 2, 2))
        self.assertFalse(await DExecute.create_order_review(order.id, 2, True))

        self.assertTrue(
            await DExecute.create_order_review(order.id, 2, 1, is_anonymous=True)
        )
        self.assertTrue(await DExecute.has_order_review(order.id, 2))
        # One review per party per order.
        self.assertFalse(await DExecute.create_order_review(order.id, 2, -1))
        self.assertTrue(await DExecute.create_order_review(order.id, 1, -1))

        self.assertEqual(await counters(1), (1, 0))
        self.assertEqual(await counters(2), (0, 1))

    async def test_order_keyboard_receipt_and_review_buttons(self):
        from types import SimpleNamespace

        from src.handlers.keyboards.deal_keyboards import order_view

        def callbacks(markup):
            return [btn.callback_data for row in markup.inline_keyboard for btn in row]

        receipt = SimpleNamespace(id=9, status="receipt_confirmed", type_order="sell")
        seller_markup = await order_view("en", receipt, "seller")
        self.assertIn("sendCoins_9", callbacks(seller_markup))
        self.assertNotIn("confirmReceipt_9", callbacks(seller_markup))
        buyer_markup = await order_view("en", receipt, "buyer")
        self.assertIn("disputeOrder_9", callbacks(buyer_markup))
        self.assertNotIn("sendCoins_9", callbacks(buyer_markup))

        completed = SimpleNamespace(id=7, status="completed", type_order="sell")
        fresh_cb = callbacks(
            await order_view("en", completed, "buyer", reviewed_by_me=False)
        )
        self.assertIn("reviewDeal_7", fresh_cb)
        done_cb = callbacks(
            await order_view("en", completed, "buyer", reviewed_by_me=True)
        )
        self.assertNotIn("reviewDeal_7", done_cb)

    async def test_seller_cannot_cancel_after_acceptance(self):
        # Regression: the seller (fiat receiver) could cancel a created
        # deal after the buyer had already sent fiat off-bot but before
        # pressing "I paid" -- keeping both the money and the crypto.
        await self._set_balance("1.5", user=1)
        ad_id = await self._create_ad(type_add="sell", count="1.0")
        order = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="cxl1")
        # While awaiting acceptance the seller may still reject/cancel.
        self.assertTrue(await DExecute.transition_order(order.id, 1, "accept"))
        # After acceptance the seller can no longer cancel...
        self.assertFalse(await DExecute.transition_order(order.id, 1, "cancel"))
        self.assertEqual((await DExecute.select_order(order.id)).status, "created")
        # ...but the buyer (payer) still can, releasing the reservation.
        self.assertTrue(await DExecute.transition_order(order.id, 2, "cancel"))
        self.assertEqual(await self._offer_count(ad_id), Decimal("1.0"))

        # A fresh awaiting deal: seller cancel is allowed pre-acceptance.
        order2 = await DExecute.create_order(ad_id, 2, "0.4", 1, idempotency_key="cxl2")
        self.assertTrue(await DExecute.transition_order(order2.id, 1, "cancel"))
        self.assertEqual(await self._offer_count(ad_id), Decimal("1.0"))

    async def test_created_keyboard_hides_seller_cancel(self):
        from types import SimpleNamespace

        from src.handlers.keyboards.deal_keyboards import order_view

        def callbacks(markup):
            return [btn.callback_data for row in markup.inline_keyboard for btn in row]

        created = SimpleNamespace(id=5, status="created", type_order="sell")
        seller_cb = callbacks(await order_view("en", created, "seller"))
        self.assertNotIn("cancelOrder_5", seller_cb)
        buyer_cb = callbacks(await order_view("en", created, "buyer"))
        self.assertIn("cancelOrder_5", buyer_cb)
        self.assertIn("confirmPayment_5", buyer_cb)

    async def test_amount_mode_helpers_and_prompt(self):
        from types import SimpleNamespace

        from src.handlers.keyboards.deal_keyboards import amount_mode_keyboard
        from src.handlers.user.deals import _amount_prompt_text, _compute_amounts
        from src.system.message_system import _messages

        rate = Decimal("64.4077")
        crypto, fiat = _compute_amounts("fiat", 100, rate)
        self.assertEqual(fiat, Decimal("100"))
        self.assertTrue(str(crypto).startswith("1.5526"))

        crypto, fiat = _compute_amounts("crypto", Decimal("1.5"), rate)
        self.assertEqual(crypto, Decimal("1.5"))
        self.assertEqual(fiat, Decimal("96.61155"))

        offer = SimpleNamespace(
            crypto="GRAM",
            currency="RUB",
            count=Decimal("2.44298604"),
            crypto_rates=rate,
            limit_deals_min=Decimal("100"),
            limit_deals_max=Decimal("5000000"),
        )
        messages = _messages["message"]["en"]
        fiat_prompt = _amount_prompt_text(messages, offer, "fiat")
        self.assertIn("157.34711197", fiat_prompt)
        self.assertNotIn("157.347111968508", fiat_prompt)

        crypto_prompt = _amount_prompt_text(messages, offer, "crypto")
        self.assertIn("GRAM", crypto_prompt)
        self.assertIn("2.44298604", crypto_prompt)
        self.assertIn("1.5526", crypto_prompt)

        markup = await amount_mode_keyboard("en", "RUB", "GRAM")
        flat = [btn for row in markup.inline_keyboard for btn in row]
        self.assertIn("amountModeFiat", [b.callback_data for b in flat])
        self.assertIn("amountModeCrypto", [b.callback_data for b in flat])
        self.assertTrue(any("RUB" in b.text for b in flat))
        self.assertTrue(any("GRAM" in b.text for b in flat))


if __name__ == "__main__":
    unittest.main()
