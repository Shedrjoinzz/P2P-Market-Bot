"""Settings -> Security: withdrawal password gate + balance hiding.

Covers the repository lockout counter, the settings FSM flows
(set/change/remove password, toggles), the withdraw gate in
crypto_withdraw (prompt before confirmation, wrong-entry lockout,
grace window, required-off bypass), the wallet blur rendering,
the admin /resetpin recovery command, and router registration.
"""

import os
import sys
import unittest
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from src.database.checks_repo import hash_check_password, verify_check_password
from src.database.dbase import DExecute
from src.database.model import Models
from src.handlers.user.wallet import build_wallet_rows
from src.states.state import Security, Withdraw
from tests.dbsupport import AsyncDbTestCase

USER = 981001
BTC_DEST = "bc1qcr8te4kr609gcawutmrza0j4xv80jy8z306fyu"


async def _insert_user(case, user_id=USER):
    await case._insert(
        Models.Users,
        id_user=user_id,
        username=f"user{user_id}",
        date=date(2024, 1, 1),
        lang_code="en",
        currency="usd",
    )


class FakeMessage:
    def __init__(self, text=None, user_id=USER):
        self.text = text
        self.from_user = SimpleNamespace(id=user_id, language_code="en")
        self.answers = []
        self.edits = []
        self.deleted = False
        self.bot = SimpleNamespace(send_message=mock.AsyncMock())

    async def answer(self, text=None, reply_markup=None, **kwargs):
        self.answers.append((text, reply_markup))
        return self

    async def delete(self):
        self.deleted = True

    async def edit_text(self, text, reply_markup=None, **kwargs):
        self.edits.append((text, reply_markup))
        return self


class FakeCall:
    def __init__(self, data, user_id=USER):
        self.data = data
        self.from_user = SimpleNamespace(id=user_id, language_code="en")
        self.message = FakeMessage(user_id=user_id)
        self.answers = []

    async def answer(self, text=None, **kwargs):
        self.answers.append((text, kwargs))


class FakeState:
    def __init__(self, data=None):
        self.data = dict(data or {})
        self.state = None
        self.cleared = False

    async def set_state(self, state):
        self.state = state

    async def get_data(self):
        return dict(self.data)

    async def update_data(self, **kwargs):
        self.data.update(kwargs)

    async def clear(self):
        self.state = None
        self.data = {}
        self.cleared = True


def _callbacks(markup):
    if markup is None:
        return []
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def _answered_texts(message):
    return [text or "" for text, _ in message.answers]


class SecurityRepoTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await _insert_user(self)

    async def test_fresh_user_defaults(self):
        user = await DExecute.select_user_all_info(USER)
        self.assertIsNone(user.withdraw_password_hash)
        self.assertTrue(user.withdraw_password_required)
        self.assertEqual(user.withdraw_password_attempts, 0)
        self.assertIsNone(user.withdraw_password_locked_until)
        self.assertFalse(user.wallet_hide_balances)

    async def test_set_password_arms_gate_and_clears_lockout(self):
        await DExecute.record_withdraw_password_failure(USER)
        await DExecute.record_withdraw_password_failure(USER)
        changed = await DExecute.set_withdraw_password_hash(
            USER, hash_check_password("secret1")
        )
        self.assertTrue(changed)
        user = await DExecute.select_user_all_info(USER)
        self.assertTrue(verify_check_password("secret1", user.withdraw_password_hash))
        self.assertTrue(user.withdraw_password_required)
        self.assertEqual(user.withdraw_password_attempts, 0)
        self.assertIsNone(user.withdraw_password_locked_until)

    async def test_third_failure_locks_for_about_thirty_minutes(self):
        locked_until, left = await DExecute.record_withdraw_password_failure(USER)
        self.assertIsNone(locked_until)
        self.assertEqual(left, 2)
        locked_until, left = await DExecute.record_withdraw_password_failure(USER)
        self.assertIsNone(locked_until)
        self.assertEqual(left, 1)
        locked_until, left = await DExecute.record_withdraw_password_failure(USER)
        self.assertIsNotNone(locked_until)
        self.assertEqual(left, 0)

        from src.handlers.user.security import password_lock_minutes_left

        self.assertEqual(password_lock_minutes_left(locked_until), 30)
        user = await DExecute.select_user_all_info(USER)
        self.assertIsNotNone(user.withdraw_password_locked_until)
        self.assertEqual(user.withdraw_password_attempts, 0)
        self.assertGreater(
            password_lock_minutes_left(user.withdraw_password_locked_until), 0
        )

    async def test_success_resets_counter(self):
        await DExecute.record_withdraw_password_failure(USER)
        await DExecute.record_withdraw_password_failure(USER)
        self.assertTrue(await DExecute.record_withdraw_password_success(USER))
        user = await DExecute.select_user_all_info(USER)
        self.assertEqual(user.withdraw_password_attempts, 0)

    async def test_clear_password_disarms_and_unlocks(self):
        await DExecute.set_withdraw_password_hash(USER, hash_check_password("secret1"))
        for _ in range(3):
            await DExecute.record_withdraw_password_failure(USER)
        self.assertTrue(await DExecute.clear_withdraw_password(USER))
        user = await DExecute.select_user_all_info(USER)
        self.assertIsNone(user.withdraw_password_hash)
        self.assertFalse(user.withdraw_password_required)
        self.assertIsNone(user.withdraw_password_locked_until)

    async def test_toggles_persist(self):
        self.assertTrue(await DExecute.set_withdraw_password_required(USER, False))
        self.assertTrue(await DExecute.update_wallet_hide_balances(USER, True))
        user = await DExecute.select_user_all_info(USER)
        self.assertFalse(user.withdraw_password_required)
        self.assertTrue(user.wallet_hide_balances)

    async def test_unknown_user_writes_return_false(self):
        self.assertFalse(await DExecute.set_withdraw_password_hash(999999, "x$y"))
        self.assertFalse(await DExecute.clear_withdraw_password(999999))
        locked_until, left = await DExecute.record_withdraw_password_failure(999999)
        self.assertIsNone(locked_until)
        self.assertEqual(left, 0)


class PinGateHelperTests(unittest.TestCase):
    def test_gate_required_matrix(self):
        from src.handlers.user.security import pin_gate_required

        self.assertFalse(
            pin_gate_required(SimpleNamespace(withdraw_password_hash=None))
        )
        self.assertTrue(
            pin_gate_required(
                SimpleNamespace(
                    withdraw_password_hash="h", withdraw_password_required=True
                )
            )
        )
        self.assertFalse(
            pin_gate_required(
                SimpleNamespace(
                    withdraw_password_hash="h", withdraw_password_required=False
                )
            )
        )

    def test_lock_minutes_naive_and_expired(self):
        from datetime import datetime, timezone

        from src.handlers.user.security import password_lock_minutes_left

        self.assertEqual(password_lock_minutes_left(None), 0)
        naive_future = datetime.now() + timedelta(minutes=5)
        self.assertGreater(password_lock_minutes_left(naive_future), 0)
        past = datetime.now(timezone.utc) - timedelta(minutes=1)
        self.assertEqual(password_lock_minutes_left(past), 0)


class SecuritySettingsTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await _insert_user(self)

        from src.handlers.user import security as security_h

        self.security_h = security_h
        self.security_h.forget_pin_verified(USER)

    async def test_settings_menu_has_security_button(self):
        from src.handlers.keyboards.inline_keyboards import setting_menu

        markup = await setting_menu("en", "USD")
        self.assertIn("security_menu", _callbacks(markup))

    async def test_security_menu_unset_state(self):
        call = FakeCall("security_menu")
        await self.security_h.security_menu(call, FakeState())
        text, markup = call.message.edits[-1]
        self.assertIn("Withdrawal password:", text)
        self.assertIn("not set", text)
        callbacks = _callbacks(markup)
        self.assertIn("security_set_password", callbacks)
        self.assertIn("security_toggle_blur", callbacks)
        self.assertIn("setting", callbacks)
        self.assertNotIn("security_change_password", callbacks)
        self.assertNotIn("security_toggle_required", callbacks)

    async def test_security_menu_set_state(self):
        await DExecute.set_withdraw_password_hash(USER, hash_check_password("secret1"))
        call = FakeCall("security_menu")
        await self.security_h.security_menu(call, FakeState())
        text, markup = call.message.edits[-1]
        self.assertIn("Withdrawal password:", text)
        self.assertIn("Require on withdrawal:", text)
        callbacks = _callbacks(markup)
        self.assertIn("security_change_password", callbacks)
        self.assertIn("security_remove_password", callbacks)
        self.assertIn("security_toggle_required", callbacks)
        self.assertNotIn("security_set_password", callbacks)

    async def test_set_password_flow(self):
        state = FakeState()
        call = FakeCall("security_set_password")
        await self.security_h.security_set_password(call, state)
        self.assertEqual(state.state, Security.set_password)
        self.assertIn("new password", call.message.answers[-1][0])

        short = FakeMessage("abc")
        await self.security_h.security_set_password_input(short, state)
        self.assertEqual(state.state, Security.set_password)
        self.assertIn("4-64", short.answers[-1][0])

        first = FakeMessage("secret1")
        await self.security_h.security_set_password_input(first, state)
        self.assertTrue(first.deleted)
        self.assertEqual(state.state, Security.set_password_confirm)

        wrong_confirm = FakeMessage("secret2")
        await self.security_h.security_set_password_confirm_input(wrong_confirm, state)
        self.assertEqual(state.state, Security.set_password_confirm)
        self.assertIn("do not match", wrong_confirm.answers[-1][0])

        confirm = FakeMessage("secret1")
        await self.security_h.security_set_password_confirm_input(confirm, state)
        self.assertTrue(confirm.deleted)
        self.assertIn("Password set", confirm.answers[-1][0])
        self.assertIsNone(state.state)

        user = await DExecute.select_user_all_info(USER)
        self.assertTrue(verify_check_password("secret1", user.withdraw_password_hash))
        self.assertTrue(user.withdraw_password_required)
        self.assertTrue(self.security_h.pin_verified_recently(USER))

    async def test_toggle_required_without_password_alerts(self):
        call = FakeCall("security_toggle_required")
        await self.security_h.security_toggle_required(call, FakeState())
        text, kwargs = call.answers[-1]
        self.assertIn("Set a password first", text)
        self.assertTrue(kwargs.get("show_alert"))
        user = await DExecute.select_user_all_info(USER)
        self.assertTrue(user.withdraw_password_required)

    async def test_toggle_required_flips(self):
        await DExecute.set_withdraw_password_hash(USER, hash_check_password("secret1"))
        call = FakeCall("security_toggle_required")
        await self.security_h.security_toggle_required(call, FakeState())
        user = await DExecute.select_user_all_info(USER)
        self.assertFalse(user.withdraw_password_required)
        self.assertIn("is off", call.answers[-1][0])
        text, _markup = call.message.edits[-1]
        self.assertIn("Require on withdrawal:", text)

        call2 = FakeCall("security_toggle_required")
        await self.security_h.security_toggle_required(call2, FakeState())
        user = await DExecute.select_user_all_info(USER)
        self.assertTrue(user.withdraw_password_required)

    async def test_toggle_blur_flips(self):
        call = FakeCall("security_toggle_blur")
        await self.security_h.security_toggle_blur(call, FakeState())
        user = await DExecute.select_user_all_info(USER)
        self.assertTrue(user.wallet_hide_balances)
        self.assertIn("hidden", call.answers[-1][0])

    async def test_change_password_flow(self):
        await DExecute.set_withdraw_password_hash(USER, hash_check_password("secret1"))
        state = FakeState()
        call = FakeCall("security_change_password")
        await self.security_h.security_change_password(call, state)
        self.assertEqual(state.state, Security.change_current)

        wrong = FakeMessage("nope11")
        await self.security_h.security_change_current_input(wrong, state)
        self.assertEqual(state.state, Security.change_current)
        self.assertIn("Attempts left: 2", wrong.answers[-1][0])

        ok = FakeMessage("secret1")
        await self.security_h.security_change_current_input(ok, state)
        self.assertEqual(state.state, Security.change_new)

        new = FakeMessage("newpass1")
        await self.security_h.security_change_new_input(new, state)
        self.assertEqual(state.state, Security.change_confirm)

        confirm = FakeMessage("newpass1")
        await self.security_h.security_change_confirm_input(confirm, state)
        self.assertIn("changed successfully", confirm.answers[-1][0])

        user = await DExecute.select_user_all_info(USER)
        self.assertTrue(verify_check_password("newpass1", user.withdraw_password_hash))
        self.assertFalse(verify_check_password("secret1", user.withdraw_password_hash))
        self.assertEqual(user.withdraw_password_attempts, 0)

    async def test_remove_password_flow(self):
        await DExecute.set_withdraw_password_hash(USER, hash_check_password("secret1"))
        state = FakeState()
        call = FakeCall("security_remove_password")
        await self.security_h.security_remove_password(call, state)
        self.assertEqual(state.state, Security.remove_current)

        msg = FakeMessage("secret1")
        await self.security_h.security_remove_current_input(msg, state)
        self.assertIn("Password removed", msg.answers[-1][0])
        user = await DExecute.select_user_all_info(USER)
        self.assertIsNone(user.withdraw_password_hash)

    async def test_wrong_current_locks_after_three(self):
        await DExecute.set_withdraw_password_hash(USER, hash_check_password("secret1"))
        state = FakeState()
        state.state = Security.remove_current
        for expected_left in (2, 1):
            msg = FakeMessage("badbad")
            await self.security_h.security_remove_current_input(msg, state)
            self.assertIn(f"Attempts left: {expected_left}", msg.answers[-1][0])
            self.assertEqual(state.state, Security.remove_current)

        third = FakeMessage("badbad")
        await self.security_h.security_remove_current_input(third, state)
        self.assertIn("locked for 30 minutes", third.answers[-1][0])
        self.assertIsNone(state.state)

        user = await DExecute.select_user_all_info(USER)
        self.assertIsNotNone(user.withdraw_password_locked_until)

        call = FakeCall("security_menu")
        await self.security_h.security_menu(call, FakeState())
        text, _markup = call.message.edits[-1]
        self.assertIn("Password entry locked", text)

        # Even the correct password is refused while locked.
        locked_call = FakeCall("security_remove_password")
        await self.security_h.security_remove_password(locked_call, FakeState())
        text, kwargs = locked_call.answers[-1]
        self.assertIn("locked for", text)
        self.assertTrue(kwargs.get("show_alert"))

    async def test_slash_escapes_set_flow(self):
        state = FakeState()
        state.state = Security.set_password
        msg = FakeMessage("/start")
        await self.security_h.security_set_password_input(msg, state)
        self.assertIsNone(state.state)
        self.assertIn("Security", msg.answers[-1][0])


class WithdrawPasswordGateTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await _insert_user(self)

        from src.handlers.user import crypto_withdraw, security

        self.withdraw_h = crypto_withdraw
        self.security_h = security
        self.security_h.forget_pin_verified(USER)

    def _withdraw_state(self):
        state = FakeState({"coin": "BTC", "network": "BTC", "amount": Decimal("0.001")})
        state.state = Withdraw.address
        return state

    async def _arm_password(self):
        await DExecute.set_withdraw_password_hash(USER, hash_check_password("secret1"))

    async def test_address_asks_password_before_confirm(self):
        await self._arm_password()
        state = self._withdraw_state()
        msg = FakeMessage(BTC_DEST)
        await self.withdraw_h.withdraw_address(msg, state)
        self.assertEqual(state.state, Withdraw.password)
        self.assertIn("Enter your password", msg.answers[-1][0])
        self.assertNotIn("withdraw_confirm", _callbacks(msg.answers[-1][1]))

    async def test_correct_password_shows_confirm_and_grace(self):
        await self._arm_password()
        state = self._withdraw_state()
        await self.withdraw_h.withdraw_address(FakeMessage(BTC_DEST), state)
        self.assertEqual(state.state, Withdraw.password)

        entry = FakeMessage("secret1")
        await self.withdraw_h.withdraw_password(entry, state)
        self.assertTrue(entry.deleted)
        self.assertEqual(state.state, Withdraw.address)
        self.assertIn("withdraw_confirm", _callbacks(entry.answers[-1][1]))
        user = await DExecute.select_user_all_info(USER)
        self.assertEqual(user.withdraw_password_attempts, 0)

        # Grace window: the next withdrawal skips the password step.
        state2 = self._withdraw_state()
        msg2 = FakeMessage(BTC_DEST)
        await self.withdraw_h.withdraw_address(msg2, state2)
        self.assertEqual(state2.state, Withdraw.address)
        self.assertIn("withdraw_confirm", _callbacks(msg2.answers[-1][1]))

    async def test_wrong_password_counts_then_locks(self):
        await self._arm_password()
        state = self._withdraw_state()
        await self.withdraw_h.withdraw_address(FakeMessage(BTC_DEST), state)
        self.assertEqual(state.state, Withdraw.password)

        for expected_left in (2, 1):
            wrong = FakeMessage("badbad")
            await self.withdraw_h.withdraw_password(wrong, state)
            self.assertIn(f"Attempts left: {expected_left}", wrong.answers[-1][0])
            self.assertEqual(state.state, Withdraw.password)

        third = FakeMessage("badbad")
        await self.withdraw_h.withdraw_password(third, state)
        self.assertIn("locked for 30 minutes", third.answers[-1][0])
        self.assertIsNone(state.state)

        # A new withdrawal attempt is refused while locked.
        state2 = self._withdraw_state()
        msg2 = FakeMessage(BTC_DEST)
        await self.withdraw_h.withdraw_address(msg2, state2)
        self.assertIn("locked for", msg2.answers[-1][0])
        self.assertIsNone(state2.state)

    async def test_required_off_skips_gate(self):
        await self._arm_password()
        await DExecute.set_withdraw_password_required(USER, False)
        state = self._withdraw_state()
        msg = FakeMessage(BTC_DEST)
        await self.withdraw_h.withdraw_address(msg, state)
        self.assertEqual(state.state, Withdraw.address)
        self.assertIn("withdraw_confirm", _callbacks(msg.answers[-1][1]))

    async def test_no_password_skips_gate(self):
        state = self._withdraw_state()
        msg = FakeMessage(BTC_DEST)
        await self.withdraw_h.withdraw_address(msg, state)
        self.assertEqual(state.state, Withdraw.address)
        self.assertIn("withdraw_confirm", _callbacks(msg.answers[-1][1]))


class BlurRenderTests(unittest.TestCase):
    def test_hide_balances_blurs_amounts(self):
        balances = [("BTC", Decimal("1.5")), ("ETH", Decimal("2"))]
        rates = {"BTCUSDT": Decimal("67000"), "ETHUSDT": Decimal("3000")}
        rows = build_wallet_rows(
            "USD", balances, ["BTC", "ETH"], rates, hide_balances=True
        )
        self.assertIn("•••••• BTC", rows)
        self.assertIn("•••••• ETH", rows)
        self.assertNotIn("1.5", rows)
        self.assertNotIn("≈", rows)

    def test_visible_by_default(self):
        balances = [("BTC", Decimal("1.5"))]
        rates = {"BTCUSDT": Decimal("67000")}
        rows = build_wallet_rows("USD", balances, ["BTC"], rates)
        self.assertIn("1.5 BTC", rows)
        self.assertIn("≈", rows)


class ResetPinTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await _insert_user(self)

        from src.handlers.user import admin as admin_h

        self.admin_h = admin_h

    async def test_admin_reset_clears_lockout_and_notifies(self):
        await DExecute.set_withdraw_password_hash(USER, hash_check_password("secret1"))
        for _ in range(3):
            await DExecute.record_withdraw_password_failure(USER)

        message = FakeMessage(f"/resetpin {USER}")
        with mock.patch.object(self.admin_h, "_is_admin", lambda uid: True):
            await self.admin_h.call_resetpin(message)

        user = await DExecute.select_user_all_info(USER)
        self.assertIsNone(user.withdraw_password_hash)
        self.assertIsNone(user.withdraw_password_locked_until)
        self.assertEqual(user.withdraw_password_attempts, 0)
        self.assertIn("has been reset", message.answers[-1][0])
        message.bot.send_message.assert_awaited_once()
        notified_text = message.bot.send_message.await_args.args[1]
        self.assertIn("reset by an administrator", notified_text)

    async def test_resetpin_usage_and_unknown_user(self):
        with mock.patch.object(self.admin_h, "_is_admin", lambda uid: True):
            bad = FakeMessage("/resetpin")
            await self.admin_h.call_resetpin(bad)
            self.assertIn("Usage:", bad.answers[-1][0])

            unknown = FakeMessage("/resetpin 424242")
            await self.admin_h.call_resetpin(unknown)
            self.assertIn("not found", unknown.answers[-1][0])

    async def test_non_admin_ignored(self):
        await DExecute.set_withdraw_password_hash(USER, hash_check_password("secret1"))
        message = FakeMessage(f"/resetpin {USER}")
        with mock.patch.object(self.admin_h, "_is_admin", lambda uid: False):
            await self.admin_h.call_resetpin(message)
        self.assertEqual(message.answers, [])
        user = await DExecute.select_user_all_info(USER)
        self.assertIsNotNone(user.withdraw_password_hash)


class SecurityRegistrationTests(unittest.TestCase):
    def test_security_handlers_use_shared_router_and_dispatch(self):
        # Same regression class as the dead Withdraw button: handlers
        # on a private router never included in the dispatcher are
        # unreachable in production even when direct calls work.
        import loader
        from src.handlers.user import crypto_withdraw, security

        self.assertIs(security.router, loader.router)
        self.assertIs(crypto_withdraw.router, loader.router)

        def collect(router, seen, found):
            if id(router) in seen:
                return
            seen.add(id(router))
            for obs_name in ("callback_query", "message"):
                obs = getattr(router, obs_name, None)
                for h in getattr(obs, "handlers", []) or []:
                    cb = getattr(h, "callback", None) or getattr(h, "handler", None)
                    found.add((obs_name, getattr(cb, "__name__", None)))
            for sub in getattr(router, "sub_routers", []) or []:
                collect(sub, seen, found)

        found = set()
        collect(loader.dp, set(), found)
        self.assertIn(("callback_query", "security_menu"), found)
        self.assertIn(("callback_query", "security_toggle_required"), found)
        self.assertIn(("message", "security_set_password_input"), found)
        self.assertIn(("message", "withdraw_password"), found)


if __name__ == "__main__":
    unittest.main()
