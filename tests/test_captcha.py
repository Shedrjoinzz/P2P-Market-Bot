"""New-user captcha at /start: admin toggle, challenge lifecycle.

The captcha is optional (bot setting managed from the admin panel).
When enabled, an unregistered /start must solve an arithmetic example
before registration completes; existing users are never challenged.
"""

import os
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from sqlalchemy import select

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from src.database import dbsession
from src.database.dbase import DExecute
from src.database.model import Models
from tests.dbsupport import AsyncDbTestCase

NEW_USER = 930001
ADMIN_ID = 930002


class FakeState:
    def __init__(self):
        self.data = {}
        self.state = None

    async def get_data(self):
        return dict(self.data)

    async def update_data(self, **kwargs):
        self.data.update(kwargs)

    async def set_state(self, state):
        self.state = state

    async def clear(self):
        self.data = {}
        self.state = None


class FakeStartMessage:
    def __init__(self, text="/start", user_id=NEW_USER):
        self.text = text
        self.chat = SimpleNamespace(id=user_id)
        self.from_user = SimpleNamespace(
            id=user_id,
            first_name="Ivan",
            last_name="Petrov",
            username="ivan",
            language_code="en",
        )
        self.message_id = 4242
        self.answers = []
        self.edits = []

    async def answer(self, text, reply_markup=None, **kwargs):
        self.answers.append((text, reply_markup))
        return self

    async def edit_text(self, text, reply_markup=None, **kwargs):
        self.edits.append((text, reply_markup))
        return self


class BotSettingsTests(AsyncDbTestCase):
    async def test_get_set_and_overwrite(self):
        self.assertIsNone(await DExecute.get_bot_setting("captcha_enabled"))
        await DExecute.set_bot_setting("captcha_enabled", "1")
        self.assertEqual(await DExecute.get_bot_setting("captcha_enabled"), "1")
        await DExecute.set_bot_setting("captcha_enabled", "0")
        self.assertEqual(await DExecute.get_bot_setting("captcha_enabled"), "0")


class ChallengeTests(unittest.TestCase):
    def test_generated_answer_matches_question(self):
        from src.handlers.user.captcha import _new_challenge

        for _ in range(50):
            question, answer = _new_challenge()
            self.assertEqual(eval(question), answer)  # noqa: S307 - test only


class CaptchaStartFlowTests(AsyncDbTestCase):
    async def _fake_call(self, data, user_id=NEW_USER):
        msg = FakeStartMessage(user_id=user_id)
        return SimpleNamespace(
            data=data,
            from_user=msg.from_user,
            message=msg,
            answer=mock.AsyncMock(),
        )

    async def test_full_onboarding_flow_with_captcha(self):
        from src.handlers.user import captcha as captcha_h
        from src.handlers.user import onboarding, start_handler

        await DExecute.set_bot_setting("captcha_enabled", "1")
        state = FakeState()
        message = FakeStartMessage()
        await start_handler.start_handler(message, state)

        # Step 2: language choice first; nothing registered yet.
        self.assertIsNone(await DExecute.select_user_all_info(NEW_USER))
        text, markup = message.answers[-1]
        self.assertIn("Choose the bot language", text)
        callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
        self.assertIn("onb_lang_en", callbacks)
        self.assertIn("onb_lang_ru", callbacks)

        # Choosing English issues the captcha in English.
        lang_call = await self._fake_call("onb_lang_en")
        await onboarding.onboarding_language(lang_call, state)
        self.assertIn("= ?", lang_call.message.answers[-1][0])
        self.assertIsNone(await DExecute.select_user_all_info(NEW_USER))
        self.assertEqual(state.data["pending_lang"], "en")

        # Wrong answer: still not registered.
        wrong = FakeStartMessage(text="999999")
        await captcha_h.captcha_answer_input(wrong, state)
        self.assertIn("Wrong answer", wrong.answers[-1][0])
        self.assertIsNone(await DExecute.select_user_all_info(NEW_USER))

        # Correct answer: terms are shown, account still not created.
        correct = FakeStartMessage(text=str(state.data["captcha_answer"]))
        await captcha_h.captcha_answer_input(correct, state)
        self.assertIn("Terms of use", correct.answers[-1][0])
        self.assertIsNone(await DExecute.select_user_all_info(NEW_USER))

        # Accepting the terms registers the user and delivers the welcome.
        accept_call = await self._fake_call("onb_terms_accept")
        await onboarding.onboarding_terms_accept(accept_call, state)
        user = await DExecute.select_user_all_info(NEW_USER)
        self.assertIsNotNone(user)
        self.assertEqual(user.lang_code, "en")
        self.assertTrue(accept_call.message.answers)
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Users).where(Models.Users.id_user == NEW_USER)
            )
            self.assertIsNotNone(result.scalar_one().terms_accepted_at)

    async def test_onboarding_without_captcha_skips_challenge(self):
        from src.handlers.user import onboarding, start_handler

        await DExecute.set_bot_setting("captcha_enabled", "0")
        state = FakeState()
        message = FakeStartMessage()
        await start_handler.start_handler(message, state)

        lang_call = await self._fake_call("onb_lang_ru")
        await onboarding.onboarding_language(lang_call, state)
        shown = lang_call.message.answers[-1][0]
        self.assertIn("Условия пользования", shown)
        self.assertNotIn("= ?", shown)
        self.assertIsNone(await DExecute.select_user_all_info(NEW_USER))

        accept_call = await self._fake_call("onb_terms_accept")
        await onboarding.onboarding_terms_accept(accept_call, state)
        user = await DExecute.select_user_all_info(NEW_USER)
        self.assertIsNotNone(user)
        self.assertEqual(user.lang_code, "ru")
        self.assertEqual(user.currency, "rub")

    async def test_terms_decline_creates_no_account(self):
        from src.handlers.user import onboarding, start_handler

        await DExecute.set_bot_setting("captcha_enabled", "0")
        state = FakeState()
        message = FakeStartMessage()
        await start_handler.start_handler(message, state)

        lang_call = await self._fake_call("onb_lang_en")
        await onboarding.onboarding_language(lang_call, state)

        decline_call = await self._fake_call("onb_terms_decline")
        await onboarding.onboarding_terms_decline(decline_call, state)
        self.assertIn("did not accept", decline_call.message.edits[-1][0])
        self.assertIsNone(await DExecute.select_user_all_info(NEW_USER))

    async def test_existing_user_is_never_challenged(self):
        from src.handlers.user import start_handler

        await self._insert(
            Models.Users,
            id_user=NEW_USER,
            username="old",
            date=date(2024, 1, 1),
            lang_code="en",
            currency="usd",
        )
        await DExecute.set_bot_setting("captcha_enabled", "1")
        state = FakeState()
        message = FakeStartMessage()
        await start_handler.start_handler(message, state)
        asked = " ".join(text for text, _ in message.answers)
        self.assertNotIn("= ?", asked)

    async def test_admin_toggle_flips_setting(self):
        from src.handlers.user import admin_panel

        await self._insert(
            Models.Users,
            id_user=ADMIN_ID,
            username="admin",
            date=date(2024, 1, 1),
            lang_code="en",
            currency="usd",
        )
        call = SimpleNamespace(
            data="ap_captcha_toggle",
            from_user=SimpleNamespace(id=ADMIN_ID, language_code="en"),
            message=FakeStartMessage(user_id=ADMIN_ID),
            answer=mock.AsyncMock(),
        )
        with mock.patch.object(admin_panel, "_is_admin", lambda uid: uid == ADMIN_ID):
            await admin_panel.panel_captcha_toggle(call)
        self.assertEqual(await DExecute.get_bot_setting("captcha_enabled"), "1")

        with mock.patch.object(admin_panel, "_is_admin", lambda uid: uid == ADMIN_ID):
            await admin_panel.panel_captcha_toggle(call)
        self.assertEqual(await DExecute.get_bot_setting("captcha_enabled"), "0")


if __name__ == "__main__":
    unittest.main()
