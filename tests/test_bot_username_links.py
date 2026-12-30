"""Bot username resolution for deep links: Telegram API first, env
fallback, and no hard-coded bot username left in the templates."""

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

import loader
from src.database.dbase import DExecute
from src.settings.config import normalize_bot_username
from src.system.message_system import _messages
from tests.dbsupport import AsyncDbTestCase

USER = 720001
BOT_USERNAME = "CryptoTestTorgBot"


class FakeBot:
    def __init__(self, username=BOT_USERNAME, fail=False):
        self.username = username
        self.fail = fail
        self.me_calls = 0

    async def me(self):
        self.me_calls += 1
        if self.fail:
            raise RuntimeError("getMe unavailable")
        return SimpleNamespace(username=self.username)


class BotUsernameResolverTests(unittest.IsolatedAsyncioTestCase):
    def test_normalize_bot_username(self):
        self.assertEqual(
            normalize_bot_username("CryptoTestTorgBot"), "CryptoTestTorgBot"
        )
        self.assertEqual(
            normalize_bot_username("@CryptoTestTorgBot"), "CryptoTestTorgBot"
        )
        self.assertEqual(
            normalize_bot_username("https://t.me/CryptoTestTorgBot?start=42"),
            "CryptoTestTorgBot",
        )
        self.assertEqual(
            normalize_bot_username("http://telegram.me/foo_bar1"), "foo_bar1"
        )
        for invalid in (None, "", "abc", "1abcdefgh", "bad-name", "a" * 33, "t.me/"):
            self.assertIsNone(normalize_bot_username(invalid), repr(invalid))

    async def test_api_wins_over_env(self):
        # The token identifies the bot, so a stale .env value must not
        # override the username reported by the Telegram API.
        fake = FakeBot()
        with mock.patch.object(loader, "BOT_USERNAME", "WrongBotName"):
            self.assertEqual(await loader.get_bot_username(fake), BOT_USERNAME)
        self.assertGreaterEqual(fake.me_calls, 1)

    async def test_env_fallback_when_api_fails(self):
        fake = FakeBot(fail=True)
        with mock.patch.object(loader, "BOT_USERNAME", BOT_USERNAME):
            self.assertEqual(await loader.get_bot_username(fake), BOT_USERNAME)
            self.assertEqual(
                await loader.bot_link("42-market", fake, fallback="42-market"),
                f"https://t.me/{BOT_USERNAME}?start=42-market",
            )
        # Failures are not cached: each resolution retries getMe once.
        self.assertEqual(fake.me_calls, 2)

    async def test_api_fallback_when_env_unset(self):
        fake = FakeBot()
        with mock.patch.object(loader, "BOT_USERNAME", None):
            self.assertEqual(await loader.get_bot_username(fake), BOT_USERNAME)
            self.assertEqual(
                await loader.bot_link("42-market", fake),
                f"https://t.me/{BOT_USERNAME}?start=42-market",
            )
        self.assertGreaterEqual(fake.me_calls, 1)

    async def test_api_failure_returns_empty_and_link_falls_back(self):
        fake = FakeBot(fail=True)
        with mock.patch.object(loader, "BOT_USERNAME", None):
            self.assertEqual(await loader.get_bot_username(fake), "")
            self.assertEqual(
                await loader.bot_link("check_abc", fake, fallback="check_abc"),
                "check_abc",
            )
            self.assertEqual(await loader.bot_link("42", fake), "42")

    def test_templates_use_placeholder_not_hardcoded_username(self):
        for lang_code, catalog in _messages["message"].items():
            referrals = catalog["referrals_information"]
            self.assertEqual(referrals.count("{bot_username}"), 2, lang_code)
            self.assertIn("t.me/{bot_username}?start={id_user}", referrals)
            self.assertIn("t.me/{bot_username}?start={id_user}-market", referrals)
            offer = catalog["offer_info"]
            self.assertEqual(offer.count("{bot_username}"), 1, lang_code)
            self.assertIn("https://t.me/{bot_username}?start=", offer)
            self.assertNotIn("CoinsiP2PBot", referrals + offer, lang_code)


class BotUsernameHandlerTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        from src.database.model import Models

        await self._insert(
            Models.Users,
            id_user=USER,
            name="Ivan",
            lastname="Petrov",
            username="ivan",
            date=date(2024, 1, 1),
            lang_code="en",
            currency="rub",
            positive_reviews=0,
            negative_reviews=0,
        )

    def _call(self, data="referral_program"):
        return SimpleNamespace(
            data=data,
            from_user=SimpleNamespace(id=USER, language_code="en"),
            message=SimpleNamespace(edit_text=mock.AsyncMock()),
            answer=mock.AsyncMock(),
        )

    async def test_referral_screen_uses_current_bot_username(self):
        from src.handlers.user import referal_programs as referral_h

        call = self._call()
        with (
            mock.patch.object(loader, "BOT_USERNAME", None),
            mock.patch.object(referral_h, "bot", FakeBot()),
        ):
            await referral_h.information_referal_program(call)

        text = call.message.edit_text.await_args.args[0]
        self.assertIn(f"t.me/{BOT_USERNAME}?start={USER}", text)
        self.assertIn(f"t.me/{BOT_USERNAME}?start={USER}-market", text)
        self.assertNotIn("Coinsi", text)

    async def test_offer_card_uses_current_bot_username(self):
        from sqlalchemy import select

        from src.database import dbsession
        from src.database.model import Models
        from src.handlers.user import offers as offers_h

        await self._insert(
            Models.Advertisement,
            crypto="BTC",
            currency="RUB",
            crypto_rates=Decimal("9000000"),
            count=Decimal("0.1"),
            payment_method="[1]",
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=True,
            status=True,
            id_user=USER,
            type_add="sell",
            limit_deals_min=Decimal("100"),
            limit_deals_max=Decimal("100000"),
        )
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement.id).order_by(Models.Advertisement.id.desc())
            )
            ad_id = result.scalars().first()

        call = self._call(data=f"openOfferEdit_{ad_id}_1")
        with (
            mock.patch.object(loader, "BOT_USERNAME", None),
            mock.patch.object(offers_h, "bot", FakeBot()),
        ):
            await offers_h.offer(call)

        call.message.edit_text.assert_awaited_once()
        text = call.message.edit_text.await_args.args[0]
        self.assertIn(f"https://t.me/{BOT_USERNAME}?start=C{ad_id}", text)
        self.assertNotIn("Coinsi", text)
        self.assertIsNotNone(await DExecute.select_offer(ad_id, USER))

    async def test_offer_detail_shows_json_payment_methods(self):
        from sqlalchemy import select

        from src.database import dbsession
        from src.database.model import Models
        from src.handlers.user import offers as offers_h

        await self._insert(
            Models.Payments,
            id=1,
            id_user=USER,
            payment_method="Sberbank",
            payment_type="card",
            payment_data="4111111111114444",
            payment_title="Main",
            payment_currency="RUB",
        )
        await self._insert(
            Models.Advertisement,
            crypto="GRAM",
            currency="RUB",
            crypto_rates=Decimal("64.40770000"),
            count=Decimal("10"),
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
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement.id).order_by(Models.Advertisement.id.desc())
            )
            ad_id = result.scalars().first()

        call = self._call(data=f"openOfferEdit_{ad_id}_1")
        with (
            mock.patch.object(loader, "BOT_USERNAME", None),
            mock.patch.object(offers_h, "bot", FakeBot()),
        ):
            await offers_h.offer(call)

        text = call.message.edit_text.await_args.args[0]
        self.assertIn("Sberbank *4444", text)


if __name__ == "__main__":
    unittest.main()
