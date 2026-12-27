"""Settings -> Notifications module: per-user preferences, toggles,
and the covered senders (admin broadcasts, new-referral notice).
"""

import os
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from src.database.dbase import DExecute
from src.database.model import Models
from tests.dbsupport import AsyncDbTestCase

USER = 950001
REFERRER = 950002
NEWCOMER = 950003
NEWCOMER2 = 950004
ADMIN = 950010
USER2 = 950011
USER3 = 950012


async def _insert_user(case, user_id, lang="en"):
    await case._insert(
        Models.Users,
        id_user=user_id,
        username=f"user{user_id}",
        date=date(2024, 1, 1),
        lang_code=lang,
        currency="usd",
    )


class FakeBot:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text, kwargs))


class FakeMessage:
    def __init__(self, user_id=USER):
        self.edits = []
        self.answers = []

    async def edit_text(self, text, reply_markup=None, **kwargs):
        self.edits.append((text, reply_markup))
        return self

    async def answer(self, text, reply_markup=None, **kwargs):
        self.answers.append((text, reply_markup))
        return self


class FakeCall:
    def __init__(self, data, user_id=USER):
        self.data = data
        self.from_user = SimpleNamespace(id=user_id, language_code="en")
        self.message = FakeMessage(user_id)
        self.answers = []

    async def answer(self, text=None, **kwargs):
        self.answers.append((text, kwargs))


def _callbacks(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def _labels(markup):
    return [b.text for row in markup.inline_keyboard for b in row]


class NotificationSettingsRepoTests(AsyncDbTestCase):
    async def test_defaults_without_row_and_upsert_preserves_other_flags(self):
        settings = await DExecute.get_notification_settings(USER)
        self.assertTrue(settings.news_enabled)
        self.assertFalse(settings.news_sound)
        self.assertTrue(settings.marketing_enabled)
        self.assertFalse(settings.marketing_sound)
        self.assertTrue(settings.referral_rewards_enabled)
        self.assertFalse(settings.referral_rewards_sound)

        self.assertIsNone(
            await DExecute.set_notification_setting(USER, "bogus", enabled=False)
        )
        self.assertIsNone(await DExecute.set_notification_setting(USER, "news"))

        updated = await DExecute.set_notification_setting(USER, "news", enabled=False)
        self.assertFalse(updated.news_enabled)
        self.assertFalse(updated.news_sound)
        self.assertTrue(updated.marketing_enabled)
        self.assertTrue(updated.referral_rewards_enabled)

        updated = await DExecute.set_notification_setting(USER, "news", sound=True)
        self.assertFalse(updated.news_enabled)
        self.assertTrue(updated.news_sound)
        self.assertIsNotNone(updated.updated_at)

    async def test_recipients_include_defaults_and_respect_opt_out(self):
        for uid in (USER, USER2, USER3):
            await _insert_user(self, uid)
        await DExecute.set_notification_setting(USER2, "news", enabled=False)
        await DExecute.set_notification_setting(USER3, "news", sound=True)

        self.assertEqual(
            await DExecute.notification_recipients("news"),
            [(USER, False), (USER3, True)],
        )
        self.assertEqual(
            await DExecute.notification_recipients("marketing"),
            [(USER, False), (USER2, False), (USER3, False)],
        )
        self.assertEqual(await DExecute.notification_recipients("bogus"), [])


class NotificationSettingsHandlerTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await _insert_user(self, USER)
        await _insert_user(self, REFERRER)

        from src.handlers.user import notifications as notifications_h

        self.notifications_h = notifications_h

    async def test_settings_menu_has_notifications_button(self):
        from src.handlers.keyboards.inline_keyboards import setting_menu

        markup = await setting_menu("en", "USD")
        self.assertIn("notifications_menu", _callbacks(markup))

    async def test_hub_general_referrals_and_detail_toggles(self):
        hub = FakeCall("notifications_menu")
        await self.notifications_h.notifications_menu(hub)
        text, markup = hub.message.edits[-1]
        self.assertIn("Choose the type of notifications", text)
        self.assertEqual(
            _callbacks(markup),
            ["notif_general", "notif_referrals", "setting"],
        )

        general = FakeCall("notif_general")
        await self.notifications_h.notifications_general(general)
        text, markup = general.message.edits[-1]
        self.assertIn("from the team", text)
        self.assertEqual(
            _callbacks(markup),
            ["notif_open_news", "notif_open_marketing", "notifications_menu"],
        )

        referrals = FakeCall("notif_referrals")
        await self.notifications_h.notifications_referrals(referrals)
        text, markup = referrals.message.edits[-1]
        self.assertIn("related to referrals", text)
        self.assertEqual(
            _callbacks(markup),
            ["notif_open_referral_rewards", "notifications_menu"],
        )

        detail = FakeCall("notif_open_news")
        await self.notifications_h.notification_open(detail)
        text, markup = detail.message.edits[-1]
        self.assertIn("News mailings", text)
        labels = _labels(markup)
        self.assertTrue(any("Notification: On" in label for label in labels))
        self.assertTrue(any("Sound: Off" in label for label in labels))
        self.assertIn("notif_general", _callbacks(markup))

        toggle = FakeCall("notif_enabled_news")
        await self.notifications_h.notification_enabled_toggle(toggle)
        settings = await DExecute.get_notification_settings(USER)
        self.assertFalse(settings.news_enabled)
        labels = _labels(toggle.message.edits[-1][1])
        self.assertTrue(any("Notification: Off" in label for label in labels))

        sound = FakeCall("notif_sound_news")
        await self.notifications_h.notification_sound_toggle(sound)
        settings = await DExecute.get_notification_settings(USER)
        self.assertFalse(settings.news_enabled)
        self.assertTrue(settings.news_sound)
        labels = _labels(sound.message.edits[-1][1])
        self.assertTrue(any("Sound: On" in label for label in labels))

        referral_detail = FakeCall("notif_open_referral_rewards")
        await self.notifications_h.notification_open(referral_detail)
        self.assertIn(
            "notif_referrals", _callbacks(referral_detail.message.edits[-1][1])
        )

    async def test_new_referral_notice_respects_preference_and_sound(self):
        from src.handlers.user import start_handler

        fake_bot = FakeBot()
        with mock.patch.object(start_handler, "bot", fake_bot):
            await start_handler._register_new_user(
                NEWCOMER,
                "New",
                "User",
                "newcomer",
                NEWCOMER,
                "en",
                "usd",
                str(REFERRER),
            )
        self.assertEqual(len(fake_bot.sent), 1)
        chat_id, text, kwargs = fake_bot.sent[0]
        self.assertEqual(chat_id, REFERRER)
        self.assertIn("new referral", text)
        self.assertTrue(kwargs.get("disable_notification"))

        await DExecute.set_notification_setting(
            REFERRER, "referral_rewards", enabled=False
        )
        fake_bot2 = FakeBot()
        with mock.patch.object(start_handler, "bot", fake_bot2):
            await start_handler._register_new_user(
                NEWCOMER2,
                "Second",
                "User",
                "second",
                NEWCOMER2,
                "en",
                "usd",
                str(REFERRER),
            )
        self.assertEqual(fake_bot2.sent, [])


class AdminBroadcastNotificationTests(AsyncDbTestCase):
    async def test_broadcast_filters_recipients_and_applies_sound(self):
        from aiogram.fsm.context import FSMContext
        from aiogram.fsm.storage.base import StorageKey
        from aiogram.fsm.storage.memory import MemoryStorage

        from src.handlers.user import admin_panel as panel

        for uid in (ADMIN, USER2, USER3):
            await _insert_user(self, uid)
        await DExecute.set_notification_setting(USER2, "news", enabled=False)
        await DExecute.set_notification_setting(USER3, "news", sound=True)

        ctx = FSMContext(
            storage=MemoryStorage(),
            key=StorageKey(bot_id=1, chat_id=ADMIN, user_id=ADMIN),
        )

        def _call(data):
            return SimpleNamespace(
                from_user=SimpleNamespace(id=ADMIN),
                data=data,
                message=SimpleNamespace(edit_text=mock.AsyncMock()),
                answer=mock.AsyncMock(),
                bot=SimpleNamespace(send_message=mock.AsyncMock()),
            )

        with mock.patch.object(panel, "_is_admin", lambda uid: True):
            type_call = _call("ap_broadcast_type_marketing")
            await panel.panel_broadcast_type(type_call, ctx)
            self.assertEqual(
                await ctx.get_state(), panel.AdminPanel.broadcast_text.state
            )
            self.assertEqual((await ctx.get_data())["broadcast_type"], "marketing")

            async with panel.fsm_data(ctx) as data:
                data["broadcast_type"] = "news"
                data["broadcast_text"] = "Hello everyone"
            call = _call("ap_broadcast_ok")
            await panel.panel_broadcast_ok(call, ctx)

        sent = call.bot.send_message.await_args_list
        self.assertEqual([c.args[0] for c in sent], [ADMIN, USER3])
        self.assertEqual(
            [c.kwargs.get("disable_notification") for c in sent], [True, False]
        )
        edited = call.message.edit_text.await_args.args[0]
        self.assertIn("sent 2", edited)


if __name__ == "__main__":
    unittest.main()
