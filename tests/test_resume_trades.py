"""Offers manager -> "Resume trades" bulk reactivation."""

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
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from src.database.dbase import DExecute
from src.database.model import Models
from tests.dbsupport import AsyncDbTestCase

USER = 710001
OTHER = 710002


def _call(data, user_id=USER):
    return SimpleNamespace(
        data=data,
        from_user=SimpleNamespace(id=user_id, language_code="en"),
        message=SimpleNamespace(edit_text=mock.AsyncMock()),
        answer=mock.AsyncMock(),
    )


def _callbacks(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


class ResumeTradesTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for uid in (USER, OTHER):
            await self._insert(
                Models.Users,
                id_user=uid,
                name="User",
                lastname=None,
                username=f"user{uid}",
                date=date(2024, 1, 1),
                lang_code="en",
                currency="rub",
                positive_reviews=0,
                negative_reviews=0,
            )

    async def _insert_ad(self, *, user=USER, advertisement=False, status=False):
        await self._insert(
            Models.Advertisement,
            crypto="BTC",
            currency="RUB",
            crypto_rates=Decimal("9000000"),
            count=Decimal("0.1"),
            payment_method="[1]",
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=advertisement,
            status=status,
            id_user=user,
            type_add="sell",
            limit_deals_min=Decimal("100"),
            limit_deals_max=Decimal("100000"),
        )
        from sqlalchemy import select

        from src.database import dbsession

        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement.id).order_by(Models.Advertisement.id.desc())
            )
            return result.scalars().first()

    async def test_resume_reactivates_only_own_paused_offers(self):
        paused_buy = await self._insert_ad(advertisement=False, status=False)
        paused_sell = await self._insert_ad(advertisement=False, status=True)
        published_legacy = await self._insert_ad(advertisement=True, status=False)
        already_active = await self._insert_ad(advertisement=True, status=True)
        foreign = await self._insert_ad(user=OTHER, advertisement=False, status=False)

        resumed = await DExecute.resume_user_trades(USER)

        self.assertEqual(resumed, 3)
        for ad_id in (paused_buy, paused_sell, published_legacy):
            offer = await DExecute.select_offer(ad_id, USER)
            self.assertTrue(offer.advertisement)
            self.assertTrue(offer.status)
        active = await DExecute.select_offer(already_active, USER)
        self.assertTrue(active.advertisement)
        self.assertTrue(active.status)
        foreign_offer = await DExecute.select_offer(foreign, OTHER)
        self.assertFalse(foreign_offer.advertisement)
        self.assertFalse(foreign_offer.status)

        # Second press is an idempotent no-op.
        self.assertEqual(await DExecute.resume_user_trades(USER), 0)

    async def test_resume_does_not_move_sell_escrow(self):
        await self._insert(
            Models.Payments,
            id=1,
            id_user=USER,
            payment_method="Sberbank",
            payment_type="card",
            payment_data="1111222233334444",
            payment_title="t",
            payment_currency="RUB",
        )
        await self._set_balance("1.5", user=USER, crypto="BTC")
        created = await DExecute.add_advertisement(
            crypto="BTC",
            currency="RUB",
            crypto_rates=60000,
            count="1.0",
            payment_method=[1],
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=False,
            status=False,
            id_user=USER,
            type_add="sell",
            limit_deals=[100, 100000],
        )
        self.assertTrue(created)
        self.assertEqual(
            await DExecute.select_one_balance_user(USER, "BTC"), Decimal("0.5")
        )

        self.assertEqual(await DExecute.resume_user_trades(USER), 1)

        # Reactivation only flips flags: escrow stays exactly where it was.
        self.assertEqual(
            Decimal(str(await DExecute.select_one_balance_user(USER, "BTC"))),
            Decimal("0.5"),
        )
        offer = (await DExecute.select_advertisement(USER))[0]
        self.assertTrue(offer.advertisement)
        self.assertTrue(offer.status)

    async def test_handler_rerenders_offers_and_answers(self):
        from src.handlers.user.offers import resume_trades

        ad_id = await self._insert_ad(advertisement=False, status=False)
        call = _call("resume_trades_1")
        state = SimpleNamespace(clear=mock.AsyncMock())

        await resume_trades(call, state)

        state.clear.assert_awaited_once()
        call.message.edit_text.assert_awaited_once()
        call.answer.assert_awaited_once()
        self.assertEqual(call.answer.await_args.args[0], "🚀 Offers resumed: 1")
        markup = call.message.edit_text.await_args.kwargs["reply_markup"]
        self.assertIn("resume_trades_1", _callbacks(markup))
        self.assertIn(f"openOfferEdit_{ad_id}_1", _callbacks(markup))
        offer = await DExecute.select_offer(ad_id, USER)
        self.assertTrue(offer.advertisement)

    async def test_handler_alerts_when_nothing_paused(self):
        from src.handlers.user.offers import resume_trades

        await self._insert_ad(advertisement=True, status=True)
        call = _call("resume_trades")
        state = SimpleNamespace(clear=mock.AsyncMock())

        await resume_trades(call, state)

        call.message.edit_text.assert_not_awaited()
        call.answer.assert_awaited_once()
        self.assertTrue(call.answer.await_args.kwargs["show_alert"])
        self.assertIn("already active", call.answer.await_args.args[0])

    async def test_offers_keyboard_formats_rate_without_trailing_zeros(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        await self._insert(
            Models.Advertisement,
            crypto="GRAM",
            currency="RUB",
            crypto_rates=Decimal("64.40770000"),
            count=Decimal("0"),
            payment_method="[1]",
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=True,
            status=True,
            id_user=USER,
            type_add="sell",
            limit_deals_min=Decimal("100"),
            limit_deals_max=Decimal("5000000"),
        )

        markup = await ikb.offers("en", USER, 1)
        texts = [b.text for row in markup.inline_keyboard for b in row]
        self.assertTrue(any("64.4077₽" in text for text in texts), texts)
        self.assertFalse(any("64.40770000" in text for text in texts), texts)

    async def test_offers_keyboard_carries_current_page(self):
        from src.handlers.keyboards import inline_keyboards as ikb

        markup = await ikb.offers("en", USER, 2)
        self.assertIn("resume_trades_2", _callbacks(markup))


if __name__ == "__main__":
    unittest.main()
