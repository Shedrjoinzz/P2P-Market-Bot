"""P2P Market -> My profile: stats, username, blacklist, reviews."""

import os
import re
import sys
import unittest
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from src.database.dbase import DExecute
from src.database.model import Models
from src.states.state import P2PProfile
from tests.dbsupport import AsyncDbTestCase

USER = 980001
OTHER = 980002


async def _insert_user(case, user_id, **extra):
    values = dict(
        id_user=user_id,
        username=f"@user{user_id}",
        date=date(2024, 1, 1),
        lang_code="en",
        currency="usd",
        positive_reviews=0,
        negative_reviews=0,
    )
    values.update(extra)
    await case._insert(Models.Users, **values)


async def _insert_order(case, status, created_at, updated_at, amount="72"):
    await case._insert(
        Models.Orders,
        buyer_id=USER,
        seller_id=OTHER,
        status=status,
        type_order="sell",
        crypto="USDT",
        currency="USD",
        crypto_rate=Decimal("1"),
        count=Decimal(str(amount)),
        amount_fiat=Decimal(str(amount)),
        payment_id=1,
        time_deals=15,
        expires_at=created_at,
        created_at=created_at,
        updated_at=updated_at,
    )


class FakeMessage:
    def __init__(self, text=None, user_id=USER):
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
    def __init__(self, data, user_id=USER):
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


def _callbacks(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row]


def _labels(markup):
    return [b.text for row in markup.inline_keyboard for b in row]


class P2PProfileRepoTests(AsyncDbTestCase):
    async def test_username_validation_uniqueness_and_missing(self):
        await _insert_user(self, USER)
        await _insert_user(self, OTHER)
        self.assertEqual(await DExecute.set_p2p_username(USER, "ab"), "invalid")
        self.assertEqual(await DExecute.set_p2p_username(USER, "1bad_name"), "invalid")
        self.assertEqual(await DExecute.set_p2p_username(USER, "@trader_one"), "ok")
        self.assertEqual(
            (await DExecute.select_user_all_info(USER)).p2p_username, "trader_one"
        )
        self.assertEqual(await DExecute.set_p2p_username(OTHER, "trader_one"), "taken")
        self.assertEqual(
            await DExecute.set_p2p_username(999999, "trader_two"), "missing"
        )

    async def test_random_name_assignment_lookup_and_force(self):
        await _insert_user(self, USER)
        name = await DExecute.assign_random_p2p_username(USER)
        self.assertIsNotNone(name)
        self.assertTrue(re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", name))
        # Idempotent without force; lookup is case-insensitive.
        self.assertEqual(await DExecute.assign_random_p2p_username(USER), name)
        found = await DExecute.select_user_by_p2p_username(name.upper())
        self.assertIsNotNone(found)
        self.assertEqual(found.id_user, USER)
        self.assertIsNone(await DExecute.select_user_by_p2p_username("no_such_name"))
        # Force (the dice button) rotates to a different name.
        changed = await DExecute.assign_random_p2p_username(USER, force=True)
        self.assertIsNotNone(changed)
        self.assertNotEqual(changed, name)
        self.assertIsNone(await DExecute.assign_random_p2p_username(999999))

    async def test_touch_user_last_seen_throttled_and_missing(self):
        await _insert_user(self, USER)
        self.assertIsNone((await DExecute.select_user_all_info(USER)).last_seen)

        first = datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc)
        self.assertTrue(await DExecute.touch_user_last_seen(USER, first))
        stored = (await DExecute.select_user_all_info(USER)).last_seen
        self.assertIsNotNone(stored)

        # Inside the 5-minute write throttle the stamp is left alone.
        self.assertFalse(
            await DExecute.touch_user_last_seen(USER, first + timedelta(minutes=1))
        )
        self.assertTrue(
            await DExecute.touch_user_last_seen(USER, first + timedelta(minutes=6))
        )
        self.assertFalse(
            await DExecute.touch_user_last_seen(999999, first + timedelta(hours=1))
        )

    async def test_blacklist_statuses_and_list(self):
        await _insert_user(self, USER)
        await _insert_user(self, OTHER)
        self.assertEqual(await DExecute.add_user_to_blacklist(USER, USER), "self")
        self.assertEqual(
            await DExecute.add_user_to_blacklist(USER, 999999), "not_found"
        )
        self.assertEqual(await DExecute.add_user_to_blacklist(USER, OTHER), "ok")
        self.assertEqual(await DExecute.add_user_to_blacklist(USER, OTHER), "already")
        self.assertEqual(await DExecute.select_user_blacklist(USER), [OTHER])
        self.assertTrue(await DExecute.is_user_blacklisted(USER, OTHER))
        self.assertFalse(await DExecute.is_user_blacklisted(OTHER, USER))
        self.assertTrue(await DExecute.remove_user_from_blacklist(USER, OTHER))
        self.assertFalse(await DExecute.remove_user_from_blacklist(USER, OTHER))
        self.assertEqual(await DExecute.select_user_blacklist(USER), [])


class P2PProfileHandlerTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await _insert_user(
            self,
            USER,
            name="Pompous",
            lastname="Lamb",
            positive_reviews=3,
            negative_reviews=1,
        )
        await _insert_user(self, OTHER, name="Other", lastname="User")

        now = datetime.now(timezone.utc)
        await _insert_order(
            self,
            "completed",
            now - timedelta(days=2),
            now - timedelta(days=2) + timedelta(seconds=30),
            "72",
        )
        await _insert_order(
            self, "cancelled", now - timedelta(days=1), now - timedelta(days=1), "10"
        )
        await _insert_order(
            self,
            "completed",
            now - timedelta(days=40),
            now - timedelta(days=40) + timedelta(minutes=10),
            "28",
        )

        from src.handlers.user import p2p_profile as profile_h

        self.profile_h = profile_h
        self.state = FakeState()

    async def test_market_menu_links_to_profile(self):
        from src.handlers.keyboards.inline_keyboards import market_menu

        markup = await market_menu("en", USER)
        self.assertIn("p2p_profile", _callbacks(markup))

    async def test_market_menu_layout_buy_sell_share_first_row(self):
        from src.handlers.keyboards.inline_keyboards import market_menu

        markup = await market_menu("en", USER)
        rows = [
            [button.callback_data for button in row] for row in markup.inline_keyboard
        ]
        self.assertEqual(
            rows,
            [
                ["buy", "sell"],
                ["order_history"],
                ["myOffersPage_1"],
                ["payment_currency"],
                ["p2p_profile"],
                ["back_menu"],
            ],
        )

    async def test_profile_default_30_days(self):
        call = FakeCall("p2p_profile")
        await self.profile_h.p2p_profile(call, self.state)
        text, markup = call.message.edits[-1]
        assigned_name = (await DExecute.select_user_all_info(USER)).p2p_username
        self.assertIsNotNone(assigned_name)
        self.assertIn(assigned_name, text)
        self.assertNotIn("Pompous Lamb", text)
        self.assertNotIn(f"@{assigned_name}", text.splitlines()[0])
        self.assertIn("Registered 1 January 2024", text)
        self.assertIn("30 days", text)
        self.assertIn("<b>1</b>", text)
        self.assertIn("<b>50%</b>", text)
        self.assertIn("72 USD", text)
        self.assertIn("less than a minute", text)
        self.assertEqual(
            _callbacks(markup),
            [
                "profile_period_30",
                "profile_period_all",
                "myOffersPage_1",
                "profile_set_username",
                "profile_blacklist",
                "profile_reviews",
                "market",
            ],
        )
        labels = _labels(markup)
        self.assertTrue(any(label.startswith("• ") for label in labels[:2]))
        self.assertTrue(any("My reviews · 3 · 👍 75%" == label for label in labels))

    async def test_profile_all_time(self):
        call = FakeCall("profile_period_all")
        await self.profile_h.profile_period_all(call, self.state)
        text = call.message.edits[-1][0]
        self.assertIn("all time", text)
        self.assertIn("<b>2</b>", text)
        self.assertIn("<b>67%</b>", text)
        self.assertIn("100 USD", text)
        self.assertIn("5 min", text)

    async def test_random_username_button_changes_name(self):
        call = FakeCall("profile_random_username")
        await self.profile_h.profile_random_username(call, self.state)
        name = (await DExecute.select_user_all_info(USER)).p2p_username
        self.assertIsNotNone(name)
        text, markup = call.message.edits[-1]
        self.assertIn(name, text)
        self.assertEqual(_callbacks(markup)[0], "profile_period_30")

    async def test_reviews_screen(self):
        call = FakeCall("profile_reviews")
        await self.profile_h.profile_reviews(call, self.state)
        text, markup = call.message.edits[-1]
        self.assertIn("<b>3</b>", text)
        self.assertIn("<b>1</b>", text)
        self.assertIn("<b>75%</b>", text)
        self.assertEqual(_callbacks(markup), ["p2p_profile"])

    async def test_username_flow(self):
        prompt = FakeCall("profile_set_username")
        await self.profile_h.profile_set_username(prompt, self.state)
        self.assertEqual(self.state.state, P2PProfile.username.state)
        self.assertIn("Enter a username", prompt.message.edits[-1][0])

        bad = FakeMessage("ab")
        await self.profile_h.profile_username_input(bad, self.state)
        self.assertIn("Invalid username", bad.answers[-1][0])
        self.assertEqual(self.state.state, P2PProfile.username.state)

        await DExecute.set_p2p_username(OTHER, "taken_name")
        taken = FakeMessage("taken_name")
        await self.profile_h.profile_username_input(taken, self.state)
        self.assertIn("already taken", taken.answers[-1][0])

        ok = FakeMessage("@new_trader")
        await self.profile_h.profile_username_input(ok, self.state)
        self.assertIsNone(self.state.state)
        self.assertIn("new_trader", ok.answers[-1][0])
        self.assertNotIn("@new_trader", ok.answers[-1][0])
        self.assertEqual(
            (await DExecute.select_user_all_info(USER)).p2p_username, "new_trader"
        )

    async def test_blacklist_flow(self):
        listing = FakeCall("profile_blacklist")
        await self.profile_h.profile_blacklist(listing, self.state)
        text, markup = listing.message.edits[-1]
        self.assertIn("Blacklist", text)
        self.assertIn("empty", text)
        self.assertEqual(_callbacks(markup), ["profile_blacklist_add", "p2p_profile"])

        prompt = FakeCall("profile_blacklist_add")
        await self.profile_h.profile_blacklist_add(prompt, self.state)
        self.assertEqual(self.state.state, P2PProfile.blacklist_add.state)

        added = FakeMessage(str(OTHER))
        await self.profile_h.profile_blacklist_add_input(added, self.state)
        self.assertIsNone(self.state.state)
        self.assertEqual(await DExecute.select_user_blacklist(USER), [OTHER])
        text, markup = added.answers[-1]
        self.assertIn(f"profile_unblock_{OTHER}", _callbacks(markup))

        await self.state.set_state(P2PProfile.blacklist_add.state)
        duplicate = FakeMessage(str(OTHER))
        await self.profile_h.profile_blacklist_add_input(duplicate, self.state)
        self.assertIn("already on the blacklist", duplicate.answers[-1][0])

        unblock = FakeCall(f"profile_unblock_{OTHER}")
        await self.profile_h.profile_unblock(unblock, self.state)
        self.assertEqual(await DExecute.select_user_blacklist(USER), [])
        self.assertIn("empty", unblock.message.edits[-1][0])
        self.assertIn("removed", unblock.answers[-1][0])

    async def test_blacklist_blocks_order_creation(self):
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
        ad_ok = await DExecute.add_advertisement(
            crypto="BTC",
            currency="RUB",
            crypto_rates=60000,
            count="1.0",
            payment_method=[1],
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=True,
            status=False,
            id_user=USER,
            type_add="sell",
            limit_deals=[100, 100000],
        )
        self.assertTrue(ad_ok)
        from sqlalchemy import select

        from src.database import dbsession

        pool = await dbsession.create_session_pool()
        async with pool.begin() as session:
            result = await session.execute(
                select(Models.Advertisement.id).order_by(Models.Advertisement.id.desc())
            )
            ad_id = result.scalars().first()

        await DExecute.add_user_to_blacklist(OTHER, USER)
        self.assertIsNone(await DExecute.create_order(ad_id, OTHER, "0.1", 1))

        await DExecute.remove_user_from_blacklist(OTHER, USER)
        order = await DExecute.create_order(ad_id, OTHER, "0.1", 1)
        self.assertIsNotNone(order)


class RandomP2PNameGenerationTests(unittest.TestCase):
    def test_generated_names_match_username_rules(self):
        from src.database.users_repo import generate_p2p_name, normalize_p2p_username

        for _ in range(200):
            name = generate_p2p_name()
            self.assertEqual(normalize_p2p_username(name), name)


if __name__ == "__main__":
    unittest.main()


class PublicProfileTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await _insert_user(self, USER, name="Viewer", lastname="One")
        await _insert_user(
            self,
            OTHER,
            name="Other",
            lastname="User",
            positive_reviews=15,
            negative_reviews=0,
            last_seen=datetime.now(timezone.utc) - timedelta(days=730),
        )
        now = datetime.now(timezone.utc)
        await _insert_order(
            self,
            "completed",
            now - timedelta(days=2),
            now - timedelta(days=2) + timedelta(seconds=30),
            "72",
        )
        await _insert_order(
            self, "cancelled", now - timedelta(days=1), now - timedelta(days=1), "10"
        )
        await _insert_order(
            self,
            "completed",
            now - timedelta(days=40),
            now - timedelta(days=40) + timedelta(minutes=10),
            "28",
        )

    async def test_show_public_profile_30_days(self):
        from src.handlers.user.p2p_profile import show_public_profile

        message = FakeMessage(user_id=USER)
        sent = await show_public_profile(message, USER, OTHER, 5)
        self.assertIsNotNone(sent)
        text, markup = message.answers[-1]
        self.assertIn("Other User", text)
        self.assertNotIn("@user980002", text.splitlines()[0])
        self.assertIn("1 January 2024", text)
        self.assertIn("Last active 2 yr ago", text)
        self.assertIn("1 deals · 50% completed · $72", text)
        self.assertIn("less than a minute", text)
        callbacks = _callbacks(markup)
        self.assertIn(f"pubProfilePeriod_all_{OTHER}_5", callbacks)
        self.assertIn(f"pubProfileBlock_{OTHER}_5_30", callbacks)
        self.assertIn("viewOffer_5", callbacks)
        self.assertIn("No ads", _labels(markup))

    async def test_period_switch_and_toggle_block(self):
        from src.handlers.user import p2p_profile as profile_h

        state = FakeState()
        call = FakeCall(f"pubProfilePeriod_all_{OTHER}_0")
        await profile_h.pub_profile_period(call, state)
        text, _markup = call.message.edits[-1]
        self.assertIn("2 deals · 66.67% completed · $100", text)

        block_call = FakeCall(f"pubProfileBlock_{OTHER}_0_all")
        await profile_h.pub_profile_block(block_call, state)
        self.assertEqual(await DExecute.select_user_blacklist(USER), [OTHER])
        self.assertIn("Unblock user", _labels(block_call.message.edits[-1][1]))

        again = FakeCall(f"pubProfileBlock_{OTHER}_0_all")
        await profile_h.pub_profile_block(again, state)
        self.assertEqual(await DExecute.select_user_blacklist(USER), [])
        self.assertIn("Block user", _labels(again.message.edits[-1][1]))

    async def test_reviews_and_ads_alerts(self):
        from src.handlers.user import p2p_profile as profile_h

        reviews_call = FakeCall(f"pubProfileReviews_{OTHER}")
        await profile_h.pub_profile_reviews(reviews_call)
        self.assertIn("15 reviews · 100% positive", reviews_call.answers[-1][0])

        ads_call = FakeCall(f"pubProfileAds_{OTHER}")
        await profile_h.pub_profile_ads(ads_call)
        self.assertIn("no active ads", ads_call.answers[-1][0].lower())

    async def test_userinfo_deep_link_opens_public_profile(self):
        from unittest import mock

        from src.handlers.user import start_handler

        await DExecute.set_p2p_username(OTHER, "other_trader")
        message = FakeMessage(text="/start userinfo_other_trader", user_id=USER)
        message.chat = SimpleNamespace(id=USER)
        message.message_id = 123
        with (
            mock.patch.object(start_handler.nav_tracker, "activate", mock.AsyncMock()),
            mock.patch.object(start_handler, "bot", SimpleNamespace()),
        ):
            sent = await start_handler.start_handler(message, FakeState())
        self.assertIsNotNone(sent)
        text = message.answers[-1][0]
        self.assertIn("other_trader", text)
        self.assertIn("Registered 1 January 2024", text)

    async def test_last_seen_relative_buckets(self):
        from src.handlers.user.p2p_profile import _last_seen_line

        now = datetime(2026, 1, 31, 12, 0, tzinfo=timezone.utc)
        cases = [
            (timedelta(seconds=30), "Last active just now."),
            (timedelta(minutes=5), "Last active 5 min ago."),
            (timedelta(hours=3), "Last active 3 h ago."),
            (timedelta(days=4), "Last active 4 d ago."),
            (timedelta(days=60), "Last active 2 mo ago."),
            (timedelta(days=730), "Last active 2 yr ago."),
        ]
        for delta, expected in cases:
            user = SimpleNamespace(last_seen=now - delta)
            self.assertEqual(_last_seen_line(user, "en", now=now), expected)
        self.assertIsNone(
            _last_seen_line(SimpleNamespace(last_seen=None), "en", now=now)
        )
