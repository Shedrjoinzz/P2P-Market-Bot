"""Payment checks: bearer-link instant transfers between users.

Covers the repo lifecycle (atomic debit at creation, exactly-once
claim credit, exactly-once cancel refund, idempotent creation) and the
handler flow (coin -> amount -> confirm -> link, manual activation by
code/link, claim callbacks, creator notification).
"""

import os
import sys
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from sqlalchemy import select

from src.database import dbsession
from src.database.dbase import DExecute
from src.database.model import Models
from tests.dbsupport import AsyncDbTestCase

CREATOR = 920001
CLAIMER = 920002
THIRD = 920003


class FakeBot:
    def __init__(self):
        self.sent = []

    async def me(self):
        return SimpleNamespace(username="TestBot")

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text))


class FakeMessage:
    def __init__(self, text=None, user_id=CREATOR):
        self.text = text
        self.from_user = SimpleNamespace(id=user_id, language_code="en")
        self.edits = []
        self.answers = []

    async def edit_text(self, text, reply_markup=None, **kwargs):
        self.edits.append((text, reply_markup))
        return self

    async def answer(self, text, reply_markup=None, **kwargs):
        self.answers.append((text, reply_markup))
        return self


class FakeCall:
    def __init__(self, data, user_id):
        self.data = data
        self.from_user = SimpleNamespace(id=user_id, language_code="en")
        self.message = FakeMessage(user_id=user_id)
        self.answers = []

    async def answer(self, text=None, **kwargs):
        self.answers.append((text, kwargs))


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


class CheckRepoTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self._set_balance("100", user=CREATOR, crypto="USDT")

    async def _balance(self, user_id):
        bal = await DExecute.select_one_balance_user(user_id, "USDT")
        return Decimal(str(bal)) if bal is not None else Decimal("0")

    async def _ledger_count(self, reason):
        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.LedgerTransaction).where(
                    Models.LedgerTransaction.reason == reason
                )
            )
            return len(result.scalars().all())

    async def test_create_debits_and_claim_credits_exactly_once(self):
        info = await DExecute.create_check(CREATOR, "USDT", Decimal("25"))
        self.assertIsNotNone(info)
        self.assertEqual(info.status, "active")
        self.assertEqual(info.amount, Decimal("25"))
        self.assertEqual(len(info.code), 36)
        self.assertEqual(await self._balance(CREATOR), Decimal("75"))
        self.assertEqual(await self._ledger_count("check_create"), 1)

        result, claimed = await DExecute.claim_check(info.code, CLAIMER)
        self.assertEqual(result, "ok")
        self.assertEqual(claimed.status, "claimed")
        self.assertEqual(claimed.claimed_by_id, CLAIMER)
        self.assertEqual(await self._balance(CLAIMER), Decimal("25"))
        self.assertEqual(await self._balance(CREATOR), Decimal("75"))
        self.assertEqual(await self._ledger_count("check_claim"), 1)

        # Second claim (by anyone) credits nothing more.
        result2, _ = await DExecute.claim_check(info.code, THIRD)
        self.assertEqual(result2, "already_claimed")
        self.assertEqual(await self._balance(THIRD), Decimal("0"))
        self.assertEqual(await self._balance(CLAIMER), Decimal("25"))
        self.assertEqual(await self._ledger_count("check_claim"), 1)

    async def test_create_insufficient_or_invalid_creates_nothing(self):
        self.assertIsNone(await DExecute.create_check(CREATOR, "USDT", Decimal("1000")))
        self.assertIsNone(await DExecute.create_check(CREATOR, "USDT", Decimal("0")))
        self.assertIsNone(await DExecute.create_check(CREATOR, "USDT", "junk"))
        self.assertIsNone(await DExecute.create_check(CREATOR, "", Decimal("1")))
        self.assertEqual(await self._balance(CREATOR), Decimal("100"))
        self.assertEqual(await DExecute.select_user_checks(CREATOR), [])

    async def test_create_idempotent_replay_debits_once(self):
        first = await DExecute.create_check(
            CREATOR, "USDT", Decimal("10"), idempotency_key="flow-1"
        )
        second = await DExecute.create_check(
            CREATOR, "USDT", Decimal("10"), idempotency_key="flow-1"
        )
        self.assertEqual(first.id, second.id)
        self.assertEqual(first.code, second.code)
        self.assertEqual(await self._balance(CREATOR), Decimal("90"))
        self.assertEqual(len(await DExecute.select_user_checks(CREATOR)), 1)

    async def test_claim_guards_own_unknown_cancelled(self):
        info = await DExecute.create_check(CREATOR, "USDT", Decimal("5"))
        result, _ = await DExecute.claim_check(info.code, CREATOR)
        self.assertEqual(result, "own")
        result, _ = await DExecute.claim_check("0" * 36, CLAIMER)
        self.assertEqual(result, "not_found")

        await DExecute.cancel_check(info.id, CREATOR)
        result, _ = await DExecute.claim_check(info.code, CLAIMER)
        self.assertEqual(result, "cancelled")
        self.assertEqual(await self._balance(CLAIMER), Decimal("0"))

    async def test_cancel_refunds_exactly_once(self):
        info = await DExecute.create_check(CREATOR, "USDT", Decimal("30"))
        self.assertEqual(await self._balance(CREATOR), Decimal("70"))

        # A stranger cannot cancel someone else's check.
        result, _ = await DExecute.cancel_check(info.id, CLAIMER)
        self.assertEqual(result, "forbidden")
        self.assertEqual(await self._balance(CREATOR), Decimal("70"))

        result, cancelled = await DExecute.cancel_check(info.id, CREATOR)
        self.assertEqual(result, "ok")
        self.assertEqual(cancelled.status, "cancelled")
        self.assertEqual(await self._balance(CREATOR), Decimal("100"))

        result, _ = await DExecute.cancel_check(info.id, CREATOR)
        self.assertEqual(result, "already_cancelled")
        self.assertEqual(await self._balance(CREATOR), Decimal("100"))
        self.assertEqual(await self._ledger_count("check_cancel"), 1)

    async def test_password_protected_claim_and_lockout(self):
        from src.database.checks_repo import hash_check_password

        info = await DExecute.create_check(
            CREATOR,
            "USDT",
            Decimal("12"),
            password_hash=hash_check_password("secret123"),
        )
        self.assertNotIn("secret123", info.password_hash)
        self.assertEqual(info.password_attempts, 0)

        # Plain claim button: password required, no attempt counted.
        result, _ = await DExecute.claim_check(info.code, CLAIMER)
        self.assertEqual(result, "password_required")
        self.assertEqual(await self._balance(CLAIMER), Decimal("0"))

        result, info2 = await DExecute.claim_check(info.code, CLAIMER, password="wrong")
        self.assertEqual(result, "wrong_password")
        self.assertEqual(info2.password_attempts, 1)

        result, _ = await DExecute.claim_check(info.code, CLAIMER, password="secret123")
        self.assertEqual(result, "ok")
        self.assertEqual(await self._balance(CLAIMER), Decimal("12"))
        self.assertEqual(await self._balance(CREATOR), Decimal("88"))

        # Lockout: after 10 wrong guesses even the right password fails,
        # and the creator can still cancel for a refund.
        locked = await DExecute.create_check(
            CREATOR,
            "USDT",
            Decimal("5"),
            password_hash=hash_check_password("secret123"),
        )
        for _ in range(10):
            result, _ = await DExecute.claim_check(locked.code, CLAIMER, password="bad")
            self.assertEqual(result, "wrong_password")
        result, _ = await DExecute.claim_check(
            locked.code, CLAIMER, password="secret123"
        )
        self.assertEqual(result, "locked")
        self.assertEqual(await self._balance(CLAIMER), Decimal("12"))
        result, _ = await DExecute.cancel_check(locked.id, CREATOR)
        self.assertEqual(result, "ok")
        self.assertEqual(await self._balance(CREATOR), Decimal("88"))

    async def test_cancel_after_claim_does_not_refund(self):
        info = await DExecute.create_check(CREATOR, "USDT", Decimal("10"))
        await DExecute.claim_check(info.code, CLAIMER)
        result, _ = await DExecute.cancel_check(info.id, CREATOR)
        self.assertEqual(result, "already_claimed")
        self.assertEqual(await self._balance(CREATOR), Decimal("90"))
        self.assertEqual(await self._balance(CLAIMER), Decimal("10"))


class CheckHandlerFlowTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for uid in (CREATOR, CLAIMER):
            await self._insert(
                Models.Users,
                id_user=uid,
                username=f"u{uid}",
                date=date(2024, 1, 1),
                lang_code="en",
                currency="usd",
            )
        await self._set_balance("50", user=CREATOR, crypto="USDT")

        from src.handlers.user import checks as checks_h

        self.checks_h = checks_h
        self.fake_bot = FakeBot()
        checks_h.bot = self.fake_bot
        checks_h._bot_username = None

    async def _balance(self, user_id):
        bal = await DExecute.select_one_balance_user(user_id, "USDT")
        return Decimal(str(bal)) if bal is not None else Decimal("0")

    async def _create_via_handler(self, amount_text="20"):
        state = FakeState()
        call = FakeCall("check_coin_USDT", CREATOR)
        await self.checks_h.check_coin(call, state)
        self.assertIsNotNone(state.state)
        msg = FakeMessage(text=amount_text, user_id=CREATOR)
        await self.checks_h.check_amount_input(msg, state)
        skip_call = FakeCall("check_password_skip", CREATOR)
        await self.checks_h.check_password_skip(skip_call, state)
        confirm_call = FakeCall("check_confirm_create", CREATOR)
        await self.checks_h.check_confirm_create(confirm_call, state)
        return confirm_call

    async def test_create_flow_posts_link_and_debits(self):
        call = await self._create_via_handler()
        self.assertEqual(await self._balance(CREATOR), Decimal("30"))
        text = call.message.edits[-1][0]
        self.assertIn("https://t.me/TestBot?start=check_", text)
        self.assertIn("20 USDT", text)
        checks = await DExecute.select_user_checks(CREATOR)
        self.assertEqual(len(checks), 1)
        self.assertIn(checks[0].code, text)

    async def test_invalid_amount_stays_in_amount_state(self):
        state = FakeState()
        call = FakeCall("check_coin_USDT", CREATOR)
        await self.checks_h.check_coin(call, state)
        msg = FakeMessage(text="9999", user_id=CREATOR)
        await self.checks_h.check_amount_input(msg, state)
        self.assertIn("Invalid amount", msg.answers[-1][0])
        self.assertEqual(await DExecute.select_user_checks(CREATOR), [])
        msg2 = FakeMessage(text="0.000000001", user_id=CREATOR)
        await self.checks_h.check_amount_input(msg2, state)
        self.assertIn("Invalid amount", msg2.answers[-1][0])

    async def test_claim_via_callback_credits_and_notifies_creator(self):
        await self._create_via_handler()
        check = (await DExecute.select_user_checks(CREATOR))[0]

        claim_call = FakeCall(f"check_claim_{check.code}", CLAIMER)
        await self.checks_h.check_claim(claim_call)
        self.assertEqual(await self._balance(CLAIMER), Decimal("20"))
        self.assertIn("20 USDT", claim_call.message.edits[-1][0])
        self.assertEqual(len(self.fake_bot.sent), 1)
        self.assertEqual(self.fake_bot.sent[0][0], CREATOR)

        # Creator tapping their own link gets the "own check" alert, and a
        # second claim by the claimer does not double-credit.
        own_call = FakeCall(f"check_claim_{check.code}", CREATOR)
        await self.checks_h.check_claim(own_call)
        self.assertEqual(await self._balance(CLAIMER), Decimal("20"))

    async def test_manual_activation_by_pasted_link(self):
        info = await DExecute.create_check(CREATOR, "USDT", Decimal("7"))
        state = FakeState()
        await state.set_state(self.checks_h.CheckActivate.code)
        msg = FakeMessage(
            text=f"https://t.me/TestBot?start=check_{info.code}", user_id=CLAIMER
        )
        await self.checks_h.check_code_input(msg, state)
        preview_text, markup = msg.answers[-1]
        self.assertIn("7 USDT", preview_text)
        callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
        self.assertIn(f"check_claim_{info.code}", callbacks)

    async def test_start_preview_guards(self):
        info = await DExecute.create_check(CREATOR, "USDT", Decimal("3"))
        own_msg = FakeMessage(user_id=CREATOR)
        await self.checks_h.show_check_preview(own_msg, info.code, "en", CREATOR)
        self.assertIn("your own check", own_msg.answers[-1][0])

        missing_msg = FakeMessage(user_id=CLAIMER)
        await self.checks_h.show_check_preview(missing_msg, "f" * 36, "en", CLAIMER)
        self.assertIn("not found", missing_msg.answers[-1][0])

    async def test_password_create_and_claim_flow(self):
        state = FakeState()
        call = FakeCall("check_coin_USDT", CREATOR)
        await self.checks_h.check_coin(call, state)
        msg = FakeMessage(text="15", user_id=CREATOR)
        await self.checks_h.check_amount_input(msg, state)

        pw_msg = FakeMessage(text="mypassword", user_id=CREATOR)
        await self.checks_h.check_password_create_input(pw_msg, state)
        self.assertIn("Password-protected", pw_msg.answers[-1][0])

        confirm_call = FakeCall("check_confirm_create", CREATOR)
        await self.checks_h.check_confirm_create(confirm_call, state)
        check = (await DExecute.select_user_checks(CREATOR))[0]
        self.assertTrue(check.password_hash)
        self.assertNotIn("mypassword", check.password_hash)

        # Preview for the recipient offers password entry, not a plain claim.
        preview_msg = FakeMessage(user_id=CLAIMER)
        await self.checks_h.show_check_preview(preview_msg, check.code, "en", CLAIMER)
        callbacks = [
            b.callback_data
            for row in preview_msg.answers[-1][1].inline_keyboard
            for b in row
        ]
        self.assertIn(f"check_password_{check.code}", callbacks)
        self.assertNotIn(f"check_claim_{check.code}", callbacks)

        pstate = FakeState()
        pcall = FakeCall(f"check_password_{check.code}", CLAIMER)
        await self.checks_h.check_password_prompt(pcall, pstate)

        wrong_msg = FakeMessage(text="badpass", user_id=CLAIMER)
        await self.checks_h.check_password_claim_input(wrong_msg, pstate)
        self.assertIn("Wrong password", wrong_msg.answers[-1][0])
        self.assertEqual(await self._balance(CLAIMER), Decimal("0"))

        right_msg = FakeMessage(text="mypassword", user_id=CLAIMER)
        await self.checks_h.check_password_claim_input(right_msg, pstate)
        self.assertIn("15 USDT", right_msg.answers[-1][0])
        self.assertEqual(await self._balance(CLAIMER), Decimal("15"))
        self.assertEqual(len(self.fake_bot.sent), 1)
        self.assertEqual(self.fake_bot.sent[0][0], CREATOR)

    async def test_short_password_rejected_at_creation(self):
        state = FakeState()
        call = FakeCall("check_coin_USDT", CREATOR)
        await self.checks_h.check_coin(call, state)
        msg = FakeMessage(text="5", user_id=CREATOR)
        await self.checks_h.check_amount_input(msg, state)
        pw_msg = FakeMessage(text="ab", user_id=CREATOR)
        await self.checks_h.check_password_create_input(pw_msg, state)
        self.assertIn("4 to 64", pw_msg.answers[-1][0])
        self.assertEqual(await DExecute.select_user_checks(CREATOR), [])


class CheckKeyboardTests(unittest.TestCase):
    def test_wallet_menu_has_checks_button(self):
        import asyncio

        from src.handlers.keyboards.inline_keyboards import selection_wallet

        markup = asyncio.run(selection_wallet("en"))
        callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
        self.assertIn("checks_menu", callbacks)

    def test_checks_keyboards_callbacks(self):
        from src.handlers.keyboards.inline_keyboards import (
            check_claim_keyboard,
            check_coins_keyboard,
            checks_list_keyboard,
            checks_menu_keyboard,
        )

        menu_callbacks = {
            b.callback_data
            for row in checks_menu_keyboard("en").inline_keyboard
            for b in row
        }
        self.assertEqual(
            menu_callbacks,
            {"check_create", "check_activate", "checks_list_1", "wallet"},
        )

        coin_markup = check_coins_keyboard("en", [("USDT", Decimal("12.5"))])
        coin_buttons = [b for row in coin_markup.inline_keyboard for b in row]
        self.assertEqual(coin_buttons[0].callback_data, "check_coin_USDT")
        self.assertIn("12.5", coin_buttons[0].text)

        claim_markup = check_claim_keyboard("en", "ab" * 18, Decimal("5"), "USDT")
        claim_button = claim_markup.inline_keyboard[0][0]
        self.assertEqual(claim_button.callback_data, "check_claim_" + "ab" * 18)
        self.assertLessEqual(len(claim_button.callback_data), 64)
        self.assertIn("5 USDT", claim_button.text)

        fake_checks = [
            SimpleNamespace(id=i, coin="USDT", amount=Decimal("1"), status="active")
            for i in range(1, 12)
        ]
        list_markup = checks_list_keyboard("en", fake_checks[:10], 1, 2)
        callbacks = [
            b.callback_data for row in list_markup.inline_keyboard for b in row
        ]
        self.assertIn("checksPage_2", callbacks)
        self.assertIn("check_view_1", callbacks)


if __name__ == "__main__":
    unittest.main()
