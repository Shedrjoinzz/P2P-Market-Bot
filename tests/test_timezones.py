"""Settings -> Time zone module: per-user zone storage, defaults by
language, the paginated picker, and conversion of displayed times.
"""

import os
import sys
import unittest
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from sqlalchemy import update

from src.database import dbsession
from src.database.dbase import DExecute
from src.database.model import Models
from src.system.timezones import (
    TIMEZONE_OPTIONS,
    TIMEZONES_PER_PAGE,
    format_user_datetime,
    normalize_timezone,
    timezone_label,
    timezone_page_for,
)
from tests.dbsupport import AsyncDbTestCase

USER = 960001
USER2 = 960002
BUYER = 960003
SELLER = 960004


async def _insert_user(case, user_id, lang="en", **extra):
    await case._insert(
        Models.Users,
        id_user=user_id,
        username=f"user{user_id}",
        date=date(2024, 1, 1),
        lang_code=lang,
        currency="usd",
        **extra,
    )


class FakeMessage:
    def __init__(self):
        self.edits = []

    async def edit_text(self, text, reply_markup=None, **kwargs):
        self.edits.append((text, reply_markup))
        return self


class FakeCall:
    def __init__(self, data, user_id=USER):
        self.data = data
        self.from_user = SimpleNamespace(id=user_id, language_code="en")
        self.message = FakeMessage()
        self.answers = []

    async def answer(self, text=None, **kwargs):
        self.answers.append((text, kwargs))


def _callbacks(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def _labels(markup):
    return [b.text for row in markup.inline_keyboard for b in row]


class TimezoneUtilityTests(unittest.TestCase):
    def test_normalize_and_labels(self):
        self.assertEqual(normalize_timezone(" Europe/Moscow "), "Europe/Moscow")
        self.assertEqual(normalize_timezone("Mars/Olympus"), "UTC")
        self.assertEqual(normalize_timezone(None), "UTC")
        self.assertIn("Moscow", timezone_label("Europe/Moscow"))
        self.assertIn("UTC+03:00", timezone_label("Europe/Moscow"))

    def test_format_converts_naive_utc_and_aware(self):
        naive = datetime(2026, 1, 1, 12, 0)
        aware = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(
            format_user_datetime(naive, "Europe/Moscow"), "2026-01-01 15:00"
        )
        self.assertEqual(
            format_user_datetime(aware, "America/New_York"), "2026-01-01 07:00"
        )
        self.assertEqual(format_user_datetime(None, "Europe/Moscow"), "—")

    def test_page_for_current_zone(self):
        index = TIMEZONE_OPTIONS.index("Europe/Moscow")
        self.assertEqual(
            timezone_page_for("Europe/Moscow"),
            index // TIMEZONES_PER_PAGE + 1,
        )
        self.assertEqual(timezone_page_for("Bogus/Zone"), 1)


class TimezoneRepoTests(AsyncDbTestCase):
    async def test_existing_user_defaults_to_utc_until_picked(self):
        await _insert_user(self, USER, lang="ru")
        self.assertEqual(await DExecute.get_user_timezone(USER), "UTC")
        user = await DExecute.select_user_all_info(USER)
        self.assertEqual(user.timezone, "UTC")

    async def test_new_registration_defaults_by_language(self):
        await DExecute.add_new_user(
            (USER, "A", None, "@a", 0, 0, date(2024, 1, 1), "ru", "rub")
        )
        await DExecute.add_new_user(
            (USER2, "B", None, "@b", 0, 0, date(2024, 1, 1), "en", "usd")
        )
        self.assertEqual(
            (await DExecute.select_user_all_info(USER)).timezone, "Europe/Moscow"
        )
        self.assertEqual(await DExecute.get_user_timezone(USER), "Europe/Moscow")
        self.assertEqual((await DExecute.select_user_all_info(USER2)).timezone, "UTC")

    async def test_update_validates_and_persists(self):
        await _insert_user(self, USER)
        self.assertTrue(await DExecute.update_timezone_user_bot(USER, "Asia/Almaty"))
        self.assertEqual(await DExecute.get_user_timezone(USER), "Asia/Almaty")
        self.assertFalse(await DExecute.update_timezone_user_bot(USER, "Mars/Olympus"))
        self.assertEqual(await DExecute.get_user_timezone(USER), "Asia/Almaty")
        self.assertFalse(
            await DExecute.update_timezone_user_bot(999999, "Europe/Moscow")
        )


class TimezoneHandlerTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await _insert_user(self, USER)

        from src.handlers.user import timezone as timezone_h

        self.timezone_h = timezone_h

    async def test_settings_menu_has_timezone_button(self):
        from src.handlers.keyboards.inline_keyboards import setting_menu

        markup = await setting_menu("en", "USD", "Europe/Moscow")
        self.assertIn("bot_timezone", _callbacks(markup))
        self.assertTrue(any("Time zone · Moscow" in label for label in _labels(markup)))

    async def test_picker_pages_and_selection(self):
        call = FakeCall("bot_timezone")
        await self.timezone_h.timezone_menu(call)
        text, markup = call.message.edits[-1]
        self.assertIn("Current time zone:", text)
        self.assertIn("UTC", text)
        callbacks = _callbacks(markup)
        self.assertIn("setting", callbacks)
        self.assertTrue(any(cb.startswith("tzpage_") for cb in callbacks))
        utc_index = TIMEZONE_OPTIONS.index("UTC")
        self.assertIn(f"tzsel_{utc_index}", callbacks)
        self.assertTrue(any(label.startswith("• ") for label in _labels(markup)))

        page_call = FakeCall("tzpage_1")
        await self.timezone_h.timezone_page(page_call)
        callbacks = _callbacks(page_call.message.edits[-1][1])
        self.assertIn("tzsel_0", callbacks)
        self.assertIn("tzpage_2", callbacks)

        moscow_index = TIMEZONE_OPTIONS.index("Europe/Moscow")
        select_call = FakeCall(f"tzsel_{moscow_index}")
        await self.timezone_h.timezone_select(select_call)
        self.assertEqual(await DExecute.get_user_timezone(USER), "Europe/Moscow")
        text, markup = select_call.message.edits[-1]
        self.assertIn("Moscow", text)
        self.assertTrue(any("• Moscow" in label for label in _labels(markup)))

    async def test_invalid_selection_is_ignored(self):
        call = FakeCall("tzsel_99999")
        await self.timezone_h.timezone_select(call)
        self.assertEqual(call.message.edits, [])
        self.assertEqual(await DExecute.get_user_timezone(USER), "UTC")


class TimezoneDisplayTests(AsyncDbTestCase):
    async def test_order_expiry_uses_viewer_zone(self):
        from src.handlers.user.deals import _order_text

        await _insert_user(self, BUYER)
        await DExecute.update_timezone_user_bot(BUYER, "America/New_York")
        order = SimpleNamespace(
            id=7,
            status="created",
            type_order="buy",
            count=Decimal("0.1"),
            crypto="BTC",
            amount_fiat=Decimal("6000"),
            currency="usd",
            crypto_rate=Decimal("60000"),
            expires_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
            seller_id=SELLER,
            buyer_id=BUYER,
            payment_id=1,
        )
        text = await _order_text(order, BUYER, "en")
        self.assertIn("2026-01-01 07:00", text)

    async def test_check_created_at_uses_viewer_zone(self):
        from src.handlers.user.checks import _render_check_view

        await _insert_user(self, USER)
        await self._set_balance("10", user=USER, crypto="USDT")
        await DExecute.update_timezone_user_bot(USER, "Europe/Moscow")
        info = await DExecute.create_check(USER, "USDT", Decimal("5"))
        self.assertIsNotNone(info)
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            await session.execute(
                update(Models.Checks)
                .where(Models.Checks.id == info.id)
                .values(
                    created_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
                    status="claimed",
                )
            )
        call = FakeCall("check_view_1", user_id=USER)
        await _render_check_view(call, info.id)
        text = call.message.edits[-1][0]
        self.assertIn("2026-01-01 15:00", text)


if __name__ == "__main__":
    unittest.main()
