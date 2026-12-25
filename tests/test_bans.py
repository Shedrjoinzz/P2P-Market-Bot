import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.dbsupport import AsyncDbTestCase

from src.database.dbase import DExecute
from src.database.model import Models
from src.system.ban_system import is_ban_expired, is_ban_user


class BanExpiryPureTests(unittest.TestCase):
    today = date(2026, 1, 15)

    def test_expiry_boundaries(self):
        self.assertTrue(is_ban_expired(self.today - timedelta(days=1), self.today))
        # On the expiry date itself the ban is lifted (add_in_ban stores today+days).
        self.assertTrue(is_ban_expired(self.today, self.today))
        self.assertFalse(is_ban_expired(self.today + timedelta(days=1), self.today))

    def test_none_expiry_is_not_expired(self):
        self.assertFalse(is_ban_expired(None, self.today))


class BanExpiryDbTests(AsyncDbTestCase):
    async def _ban(self, user, expiry):
        await self._insert(
            Models.BanSystem, id_user=user, discription="spam", date=expiry
        )

    async def test_no_ban_row(self):
        self.assertFalse(await is_ban_user(404))

    async def test_future_ban_is_active_and_kept(self):
        await self._ban(1, date.today() + timedelta(days=3))
        self.assertTrue(await is_ban_user(1))
        self.assertIsNotNone(await DExecute.is_user_ban(1))

    async def test_expired_ban_is_lifted_and_deleted(self):
        await self._ban(1, date.today() - timedelta(days=1))
        self.assertFalse(await is_ban_user(1))
        self.assertIsNone(await DExecute.is_user_ban(1))

    async def test_ban_expiring_today_is_lifted(self):
        await self._ban(1, date.today())
        self.assertFalse(await is_ban_user(1))
        self.assertIsNone(await DExecute.is_user_ban(1))

    async def test_missed_expiry_day_no_longer_bans_forever(self):
        # Regression: the old middleware only unbanned when expiry == today.
        await self._ban(1, date.today() - timedelta(days=30))
        self.assertFalse(await is_ban_user(1))

    async def test_update_data_in_ban_extends_from_latest_date(self):
        expiry = date.today() + timedelta(days=10)
        await self._ban(1, expiry)
        self.assertTrue(await DExecute.update_data_in_ban_user(1, "again", 5))
        user = await DExecute.is_user_ban(1)
        self.assertEqual(user[2], expiry + timedelta(days=5))
        self.assertEqual(user[1], "again")

    async def test_update_data_in_ban_on_expired_ban_rebases_to_today(self):
        await self._ban(1, date.today() - timedelta(days=2))
        self.assertTrue(await DExecute.update_data_in_ban_user(1, "again", 3))
        user = await DExecute.is_user_ban(1)
        self.assertEqual(user[2], date.today() + timedelta(days=3))

    async def test_update_data_in_ban_missing_user_and_bad_days(self):
        self.assertFalse(await DExecute.update_data_in_ban_user(999, "x", 5))
        await self._ban(1, date.today() + timedelta(days=1))
        self.assertFalse(await DExecute.update_data_in_ban_user(1, "x", -1))


if __name__ == "__main__":
    unittest.main()
