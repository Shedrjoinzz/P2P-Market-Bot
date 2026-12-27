"""Invoices: USD payment requests payable from another user's balance.

Covers the repository lifecycle (one-time vs multi-use, atomic
payment exactly once, permissions, hidden message, deletion,
idempotent creation/payment) and the handler flows (create by type
and amount, owner controls, QR, pay by deep link/manual code with
coin choice, comment and anonymous toggle, hidden-message reveal).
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

OWNER = 940001
PAYER = 940002
THIRD = 940003
NEWCOMER = 940004


class FakeBot:
    def __init__(self):
        self.sent = []

    async def me(self):
        return SimpleNamespace(username="TestBot")

    async def send_message(self, chat_id, text, **kwargs):
        self.sent.append((chat_id, text))


class FakeMessage:
    def __init__(self, text=None, user_id=OWNER):
        self.text = text
        self.chat = SimpleNamespace(id=user_id)
        self.from_user = SimpleNamespace(
            id=user_id,
            first_name="Test",
            last_name="User",
            username=f"user{user_id}",
            language_code="en",
        )
        self.message_id = 777
        self.edits = []
        self.answers = []
        self.photos = []

    async def edit_text(self, text, reply_markup=None, **kwargs):
        self.edits.append((text, reply_markup))
        return self

    async def answer(self, text, reply_markup=None, **kwargs):
        self.answers.append((text, reply_markup))
        return self

    async def answer_photo(self, photo, caption=None, reply_markup=None, **kwargs):
        self.photos.append((photo, caption, reply_markup))
        return self


class FakeCall:
    def __init__(self, data, user_id):
        self.data = data
        self.from_user = SimpleNamespace(
            id=user_id,
            first_name="Test",
            last_name="User",
            username=f"user{user_id}",
            language_code="en",
        )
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


class InvoiceRepoTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self._set_balance("0.001", user=PAYER, crypto="BTC")
        await self._set_balance("100", user=PAYER, crypto="USDT")
        await self._set_balance("100", user=THIRD, crypto="USDT")

    async def _balance(self, user_id, coin):
        bal = await DExecute.select_one_balance_user(user_id, coin)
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

    async def test_once_invoice_pays_exactly_once(self):
        inv = await DExecute.create_invoice(OWNER, "once", Decimal("10"))
        self.assertIsNotNone(inv)
        self.assertEqual(inv.status, "active")
        self.assertEqual(inv.amount_usd, Decimal("10"))
        self.assertEqual(len(inv.code), 36)

        result, paid, payment = await DExecute.pay_invoice(
            inv.code, PAYER, "BTC", Decimal("0.00016667")
        )
        self.assertEqual(result, "ok")
        self.assertEqual(paid.status, "paid")
        self.assertIsNotNone(paid.paid_at)
        self.assertEqual(payment.amount, Decimal("0.00016667"))
        self.assertEqual(await self._balance(OWNER, "BTC"), Decimal("0.00016667"))
        self.assertEqual(
            await self._balance(PAYER, "BTC"),
            Decimal("0.001") - Decimal("0.00016667"),
        )
        self.assertEqual(await self._ledger_count("invoice_payment"), 1)
        self.assertEqual(await self._ledger_count("invoice_receipt"), 1)

        result, _, payment2 = await DExecute.pay_invoice(
            inv.code, THIRD, "BTC", Decimal("0.00016667")
        )
        self.assertEqual(result, "already_paid")
        self.assertIsNone(payment2)
        self.assertEqual(await self._balance(THIRD, "BTC"), Decimal("0"))

    async def test_multi_invoice_collects_repeatedly_and_idempotent_replay(self):
        inv = await DExecute.create_invoice(
            OWNER, "multi", Decimal("25"), idempotency_key="create-1"
        )
        replay = await DExecute.create_invoice(
            OWNER, "multi", Decimal("25"), idempotency_key="create-1"
        )
        self.assertEqual(inv.id, replay.id)
        self.assertEqual(len(await DExecute.select_user_invoices(OWNER)), 1)

        result, paid, payment = await DExecute.pay_invoice(
            inv.code,
            PAYER,
            "USDT",
            Decimal("25"),
            idempotency_key="pay-1",
            comment="thanks",
        )
        self.assertEqual(result, "ok")
        self.assertEqual(paid.status, "active")
        self.assertEqual(payment.comment, "thanks")

        result, _, payment2 = await DExecute.pay_invoice(
            inv.code,
            PAYER,
            "USDT",
            Decimal("25"),
            idempotency_key="pay-1",
            comment="thanks",
        )
        self.assertEqual(result, "ok")
        self.assertEqual(payment2.id, payment.id)
        self.assertEqual(await self._balance(OWNER, "USDT"), Decimal("25"))

        result, _, _ = await DExecute.pay_invoice(
            inv.code, THIRD, "USDT", Decimal("25")
        )
        self.assertEqual(result, "ok")
        self.assertEqual(await self._balance(OWNER, "USDT"), Decimal("50"))
        payments = await DExecute.select_invoice_payments(inv.id)
        self.assertEqual(len(payments), 2)
        self.assertEqual(await self._ledger_count("invoice_payment"), 2)

    async def test_permissions_and_hidden_message_guards(self):
        inv = await DExecute.create_invoice(OWNER, "multi", Decimal("5"))
        self.assertIsNone(
            await DExecute.set_invoice_permissions(
                inv.id, PAYER, comments_enabled=False
            )
        )
        updated = await DExecute.set_invoice_permissions(
            inv.id,
            OWNER,
            comments_enabled=False,
            anonymous_allowed=False,
        )
        self.assertFalse(updated.comments_enabled)
        self.assertFalse(updated.anonymous_allowed)

        result, _, _ = await DExecute.pay_invoice(
            inv.code, PAYER, "USDT", Decimal("5"), is_anonymous=True
        )
        self.assertEqual(result, "anonymous_not_allowed")

        result, _, payment = await DExecute.pay_invoice(
            inv.code, PAYER, "USDT", Decimal("5"), comment="drop me"
        )
        self.assertEqual(result, "ok")
        self.assertIsNone(payment.comment)

        self.assertIsNone(
            await DExecute.set_invoice_hidden_message(
                inv.id, PAYER, enabled=True, message="nope"
            )
        )
        updated = await DExecute.set_invoice_hidden_message(
            inv.id, OWNER, enabled=True, message="secret"
        )
        self.assertTrue(updated.hidden_message_enabled)
        self.assertEqual(updated.hidden_message, "secret")

    async def test_delete_and_payment_guards(self):
        inv = await DExecute.create_invoice(OWNER, "once", Decimal("10"))
        result, info = await DExecute.delete_invoice(inv.id, PAYER)
        self.assertEqual(result, "forbidden")
        self.assertEqual(info.status, "active")

        result, _, _ = await DExecute.pay_invoice(
            inv.code, OWNER, "USDT", Decimal("10")
        )
        self.assertEqual(result, "own")

        result, deleted = await DExecute.delete_invoice(inv.id, OWNER)
        self.assertEqual(result, "ok")
        self.assertEqual(deleted.status, "cancelled")

        result, _, _ = await DExecute.pay_invoice(
            inv.code, PAYER, "USDT", Decimal("10")
        )
        self.assertEqual(result, "cancelled")

        result, _ = await DExecute.delete_invoice(inv.id, OWNER)
        self.assertEqual(result, "already_cancelled")

        paid_inv = await DExecute.create_invoice(OWNER, "once", Decimal("3"))
        await DExecute.pay_invoice(paid_inv.code, PAYER, "USDT", Decimal("3"))
        result, _ = await DExecute.delete_invoice(paid_inv.id, OWNER)
        self.assertEqual(result, "already_paid")

        result, _, _ = await DExecute.pay_invoice("0" * 36, PAYER, "USDT", Decimal("1"))
        self.assertEqual(result, "not_found")

    async def test_invalid_create_and_insufficient_payment(self):
        self.assertIsNone(await DExecute.create_invoice(OWNER, "once", Decimal("0")))
        self.assertIsNone(await DExecute.create_invoice(OWNER, "bogus", Decimal("10")))
        self.assertIsNone(await DExecute.create_invoice(OWNER, "once", "junk"))

        inv = await DExecute.create_invoice(OWNER, "multi", Decimal("10"))
        result, _, _ = await DExecute.pay_invoice(
            inv.code, PAYER, "USDT", Decimal("1000")
        )
        self.assertEqual(result, "insufficient")
        self.assertEqual(await DExecute.select_invoice_payments(inv.id), [])


class InvoiceHandlerTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        for uid in (OWNER, PAYER, THIRD):
            await self._insert(
                Models.Users,
                id_user=uid,
                username=f"user{uid}",
                date=date(2024, 1, 1),
                lang_code="en",
                currency="usd",
            )
        await self._insert(
            Models.Listing, name="BTC", date=date(2024, 1, 1), status=True
        )
        await self._insert(
            Models.Listing, name="USDT", date=date(2024, 1, 1), status=True
        )
        await self._insert(
            Models.CryptocurrencyRates, crypto="BTCUSDT", price=Decimal("60000")
        )
        await self._set_balance("50", user=PAYER, crypto="USDT")
        await self._set_balance("0.001", user=PAYER, crypto="BTC")

        from src.handlers.user import invoices as invoices_h

        self.invoices_h = invoices_h
        self.fake_bot = FakeBot()
        invoices_h.bot = self.fake_bot
        invoices_h._bot_username = None

    async def _balance(self, user_id, coin="USDT"):
        bal = await DExecute.select_one_balance_user(user_id, coin)
        return Decimal(str(bal)) if bal is not None else Decimal("0")

    async def test_create_flow_posts_link_without_debit(self):
        state = FakeState()
        call = FakeCall("invoice_type_multi", OWNER)
        await self.invoices_h.invoice_type_chosen(call, state)
        self.assertIsNotNone(state.state)

        msg = FakeMessage(text="10.50", user_id=OWNER)
        await self.invoices_h.invoice_amount_input(msg, state)
        self.assertIn("10.5", msg.answers[-1][0])

        confirm = FakeCall("invoice_confirm_create", OWNER)
        await self.invoices_h.invoice_confirm_create(confirm, state)
        invoices = await DExecute.select_user_invoices(OWNER)
        self.assertEqual(len(invoices), 1)
        self.assertEqual(invoices[0].amount_usd, Decimal("10.50"))
        text = confirm.message.edits[-1][0]
        self.assertIn(f"https://t.me/TestBot?start=IV{invoices[0].code}", text)

    async def test_invalid_amount_stays_in_amount_state(self):
        state = FakeState()
        call = FakeCall("invoice_type_once", OWNER)
        await self.invoices_h.invoice_type_chosen(call, state)

        msg = FakeMessage(text="1.005", user_id=OWNER)
        await self.invoices_h.invoice_amount_input(msg, state)
        self.assertIn("Invalid amount", msg.answers[-1][0])
        self.assertEqual(await DExecute.select_user_invoices(OWNER), [])

    async def test_pay_flow_comment_anonymous_and_hidden_message(self):
        inv = await DExecute.create_invoice(OWNER, "once", Decimal("10"))
        await DExecute.set_invoice_hidden_message(
            inv.id, OWNER, enabled=True, message="secret <b>code</b>"
        )

        state = FakeState()
        preview = FakeMessage(user_id=PAYER)
        await self.invoices_h.show_invoice_preview(
            preview, inv.code, "en", PAYER, state=state
        )
        preview_text, preview_markup = preview.answers[-1]
        self.assertIn("$10", preview_text)
        self.assertIn(f"@user{OWNER}", preview_text)
        callbacks = [
            b.callback_data for row in preview_markup.inline_keyboard for b in row
        ]
        self.assertIn(f"invoice_paycode_{inv.code}", callbacks)

        toggle = FakeCall(f"invoice_anon_toggle_{inv.code}", PAYER)
        await self.invoices_h.invoice_anon_toggle(toggle, state)
        self.assertTrue(state.data["is_anonymous"])
        self.assertIn("On", toggle.message.edits[-1][1].inline_keyboard[1][0].text)

        pay_call = FakeCall(f"invoice_paycode_{inv.code}", PAYER)
        await self.invoices_h.invoice_pay_start(pay_call, state)
        self.assertTrue(state.data["is_anonymous"])
        coin_callbacks = [
            b.callback_data
            for row in pay_call.message.edits[-1][1].inline_keyboard
            for b in row
        ]
        self.assertIn("invoice_coin_USDT", coin_callbacks)
        self.assertIn("invoice_coin_BTC", coin_callbacks)

        coin_call = FakeCall("invoice_coin_USDT", PAYER)
        await self.invoices_h.invoice_coin_chosen(coin_call, state)
        self.assertIn("comment", coin_call.message.edits[-1][0].lower())

        comment_msg = FakeMessage(text="thanks <b>you</b>", user_id=PAYER)
        await self.invoices_h.invoice_comment_input(comment_msg, state)
        confirm_text = comment_msg.answers[-1][0]
        self.assertIn("Anonymous payment", confirm_text)
        self.assertIn("&lt;b&gt;you&lt;/b&gt;", confirm_text)

        confirm_call = FakeCall("invoice_confirm_pay", PAYER)
        await self.invoices_h.invoice_confirm_pay(confirm_call, state)
        self.assertEqual(state.data, {})
        self.assertEqual(await self._balance(PAYER), Decimal("40"))
        self.assertEqual(await self._balance(OWNER), Decimal("10"))
        self.assertIn("paid", confirm_call.message.edits[-1][0])

        hidden_answers = [text for text, _ in confirm_call.message.answers]
        self.assertTrue(
            any("hidden message" in text.lower() for text in hidden_answers)
        )
        self.assertTrue(
            any("&lt;b&gt;code&lt;/b&gt;" in text for text in hidden_answers)
        )
        self.assertEqual(self.fake_bot.sent[0][0], OWNER)
        self.assertIn("anonymous user", self.fake_bot.sent[0][1])
        self.assertIn("&lt;b&gt;you&lt;/b&gt;", self.fake_bot.sent[0][1])

        payments = await DExecute.select_invoice_payments(inv.id)
        self.assertEqual(len(payments), 1)
        self.assertTrue(payments[0].is_anonymous)
        self.assertEqual(payments[0].comment, "thanks <b>you</b>")

    async def test_comments_disabled_skips_comment_and_drops_it(self):
        inv = await DExecute.create_invoice(OWNER, "multi", Decimal("5"))
        await DExecute.set_invoice_permissions(inv.id, OWNER, comments_enabled=False)

        state = FakeState()
        await state.update_data(invoice_code=inv.code, invoice_id=inv.id)
        await state.update_data(comment="should be dropped")
        coin_call = FakeCall("invoice_coin_USDT", PAYER)
        await self.invoices_h.invoice_coin_chosen(coin_call, state)
        self.assertIn("Confirm payment", coin_call.message.edits[-1][0])

        confirm_call = FakeCall("invoice_confirm_pay", PAYER)
        await self.invoices_h.invoice_confirm_pay(confirm_call, state)
        self.assertEqual(await self._balance(OWNER), Decimal("5"))
        payments = await DExecute.select_invoice_payments(inv.id)
        self.assertIsNone(payments[0].comment)

    async def test_manual_code_and_owner_controls(self):
        inv = await DExecute.create_invoice(OWNER, "multi", Decimal("7"))

        state = FakeState()
        menu_call = FakeCall("invoice_pay_menu", PAYER)
        await self.invoices_h.invoice_pay_menu(menu_call, state)
        msg = FakeMessage(
            text=f"https://t.me/TestBot?start=IV{inv.code}", user_id=PAYER
        )
        await self.invoices_h.invoice_code_input(msg, state)
        self.assertIn("$7", msg.answers[-1][0])
        self.assertEqual(state.data["invoice_code"], inv.code)

        perms_call = FakeCall(f"invoice_perms_{inv.id}", OWNER)
        await self.invoices_h.invoice_permissions(perms_call, FakeState())
        perm_markup = perms_call.message.edits[-1][1]
        labels = [b.text for row in perm_markup.inline_keyboard for b in row]
        self.assertTrue(any("Comments: On" in label for label in labels))

        toggle_call = FakeCall(f"invoice_perm_comments_{inv.id}", OWNER)
        await self.invoices_h.invoice_perm_comments_toggle(toggle_call, FakeState())
        updated = await DExecute.select_invoice(inv.id)
        self.assertFalse(updated.comments_enabled)

        hidden_state = FakeState()
        hidden_call = FakeCall(f"invoice_hidden_{inv.id}", OWNER)
        await self.invoices_h.invoice_hidden_toggle(hidden_call, hidden_state)
        self.assertIn("hidden message", hidden_call.message.edits[-1][0].lower())
        secret_msg = FakeMessage(text="for payers", user_id=OWNER)
        await self.invoices_h.invoice_hidden_message_input(secret_msg, hidden_state)
        updated = await DExecute.select_invoice(inv.id)
        self.assertTrue(updated.hidden_message_enabled)
        self.assertEqual(updated.hidden_message, "for payers")

        delete_call = FakeCall(f"invoice_delete_{inv.id}", OWNER)
        await self.invoices_h.invoice_delete_prompt(delete_call, FakeState())
        confirm_call = FakeCall(f"invoice_deleteConfirm_{inv.id}", OWNER)
        await self.invoices_h.invoice_delete_confirm_action(confirm_call, FakeState())
        self.assertIn("deleted", confirm_call.message.edits[-1][0])
        self.assertEqual((await DExecute.select_invoice(inv.id)).status, "cancelled")

    async def test_qr_photo_contains_payment_link(self):
        inv = await DExecute.create_invoice(OWNER, "once", Decimal("10"))
        call = FakeCall(f"invoice_qr_{inv.id}", OWNER)
        await self.invoices_h.invoice_qr(call, FakeState())
        self.assertEqual(len(call.message.photos), 1)
        photo, caption, _ = call.message.photos[0]
        self.assertEqual(photo.data[:4], b"\x89PNG")
        self.assertIn(f"https://t.me/TestBot?start=IV{inv.code}", caption)

    async def test_start_deep_link_opens_invoice_preview(self):
        from src.handlers.user import start_handler

        inv = await DExecute.create_invoice(OWNER, "once", Decimal("10"))
        state = FakeState()
        message = FakeMessage(text=f"/start IV{inv.code}", user_id=PAYER)
        await start_handler.start_handler(message, state)
        self.assertIn("$10", message.answers[-1][0])
        self.assertEqual(state.data["invoice_code"], inv.code)

    async def test_new_user_onboarding_delivers_invoice_preview(self):
        from src.handlers.user import onboarding, start_handler

        await DExecute.set_bot_setting("captcha_enabled", "0")
        inv = await DExecute.create_invoice(OWNER, "once", Decimal("10"))

        state = FakeState()
        message = FakeMessage(text=f"/start IV{inv.code}", user_id=NEWCOMER)
        await start_handler.start_handler(message, state)
        self.assertIsNone(await DExecute.select_user_all_info(NEWCOMER))

        lang_call = FakeCall("onb_lang_en", NEWCOMER)
        await onboarding.onboarding_language(lang_call, state)
        accept_call = FakeCall("onb_terms_accept", NEWCOMER)
        await onboarding.onboarding_terms_accept(accept_call, state)

        self.assertIsNotNone(await DExecute.select_user_all_info(NEWCOMER))
        self.assertIn("$10", accept_call.message.answers[-1][0])
        self.assertEqual(state.data["invoice_code"], inv.code)


class InvoiceKeyboardTests(unittest.TestCase):
    def test_main_and_invoice_menu_callbacks(self):
        import asyncio

        from src.handlers.keyboards.inline_keyboards import (
            invoices_menu_keyboard,
            main_menu,
        )

        markup = asyncio.run(main_menu("en"))
        callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
        self.assertIn("invoices_menu", callbacks)

        menu_callbacks = {
            b.callback_data
            for row in invoices_menu_keyboard("en").inline_keyboard
            for b in row
        }
        self.assertEqual(
            menu_callbacks,
            {"invoice_create", "invoice_list_1", "invoice_pay_menu", "back_menu"},
        )

    def test_owner_preview_and_list_keyboards(self):
        from src.handlers.keyboards.inline_keyboards import (
            invoice_list_keyboard,
            invoice_owner_keyboard,
            invoice_preview_keyboard,
        )

        inv = SimpleNamespace(
            id=12,
            code="a" * 36,
            amount_usd=Decimal("10"),
            status="active",
            comments_enabled=True,
            anonymous_allowed=True,
            hidden_message_enabled=False,
        )
        owner_markup = invoice_owner_keyboard(
            "en", inv, share_url="https://t.me/share/url?url=x"
        )
        owner_buttons = [b for row in owner_markup.inline_keyboard for b in row]
        self.assertTrue(
            any("Hidden message: Off" in button.text for button in owner_buttons)
        )
        self.assertTrue(any(button.url for button in owner_buttons))

        preview_markup = invoice_preview_keyboard("en", inv, is_anonymous=False)
        preview_callbacks = [
            b.callback_data for row in preview_markup.inline_keyboard for b in row
        ]
        self.assertIn("invoice_paycode_" + "a" * 36, preview_callbacks)
        self.assertTrue(all(len(data or "") <= 64 for data in preview_callbacks))

        fake_invoices = [
            SimpleNamespace(id=i, amount_usd=Decimal("1"), status="active")
            for i in range(1, 12)
        ]
        list_markup = invoice_list_keyboard("en", fake_invoices[:10], 1, 2)
        list_callbacks = [
            b.callback_data for row in list_markup.inline_keyboard for b in row
        ]
        self.assertIn("invoicePage_2", list_callbacks)
        self.assertIn("invoice_view_1", list_callbacks)


if __name__ == "__main__":
    unittest.main()
