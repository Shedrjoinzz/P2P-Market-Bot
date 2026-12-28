"""Admin wallet screens: distinguish missing vs invalid HD seed and
show actionable setup guidance instead of a bare technical string."""

import os
import sys
import unittest
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from src.database.model import Models
from src.system import wallet_hd
from tests.dbsupport import AsyncDbTestCase

ADMIN_ID = 730001
TEST_MNEMONIC = (
    "abandon abandon abandon abandon abandon abandon abandon "
    "abandon abandon abandon abandon about"
)


def _patch_wallet(stack: ExitStack, seed, wallet=None):
    stack.enter_context(mock.patch.object(wallet_hd, "HD_WALLET_SEED", seed))
    stack.enter_context(mock.patch.object(wallet_hd, "_wallet", wallet))
    stack.enter_context(mock.patch.object(wallet_hd, "_wallet_invalid_logged", True))


class WalletStatusTests(unittest.TestCase):
    def test_not_configured_when_seed_empty(self):
        with ExitStack() as stack:
            _patch_wallet(stack, None)
            self.assertEqual(wallet_hd.wallet_status(), "not_configured")
            self.assertIsNone(wallet_hd.get_wallet())

    def test_invalid_when_phrase_unusable(self):
        with ExitStack() as stack:
            _patch_wallet(stack, "only three words")
            self.assertEqual(wallet_hd.wallet_status(), "invalid")

    def test_configured_when_wallet_loaded(self):
        wallet = wallet_hd.HdWallet(TEST_MNEMONIC)
        with ExitStack() as stack:
            _patch_wallet(stack, None, wallet=wallet)
            self.assertEqual(wallet_hd.wallet_status(), "configured")


class WalletPanelViewTests(unittest.IsolatedAsyncioTestCase):
    async def test_panel_shows_setup_steps_when_seed_missing(self):
        from src.handlers.user.admin_panel import _wallets_view

        with ExitStack() as stack:
            _patch_wallet(stack, None)
            text, markup = await _wallets_view("ru")
        self.assertIn("HD_WALLET_SEED", text)
        self.assertIn("перезапустите бота", text)
        self.assertIn(".env.example", text)
        self.assertNotEqual(text.strip(), "HD_WALLET_SEED is not configured")
        self.assertIsNotNone(markup)

    async def test_panel_shows_invalid_guidance_for_bad_phrase(self):
        from src.handlers.user.admin_panel import _wallets_view

        with ExitStack() as stack:
            _patch_wallet(stack, "only three words")
            text, _markup = await _wallets_view("en")
        self.assertIn("invalid", text)
        self.assertIn("12, 15, 18, 21, or 24 words", text)


class WalletCommandTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self._insert(
            Models.Users,
            id_user=ADMIN_ID,
            name="Admin",
            lastname="Test",
            username="admin730001",
            date=date(2024, 1, 1),
            lang_code="ru",
            currency="rub",
            positive_reviews=0,
            negative_reviews=0,
        )

    def _message(self):
        return SimpleNamespace(
            from_user=SimpleNamespace(id=ADMIN_ID),
            answer=mock.AsyncMock(),
        )

    async def test_hot_and_mainwallet_explain_missing_seed(self):
        from src.handlers.user import admin as admin_h

        message = self._message()
        with (
            ExitStack() as stack,
            mock.patch.object(admin_h, "ADMIN_IDS", {ADMIN_ID}),
        ):
            _patch_wallet(stack, None)
            await admin_h.call_hotwallet(message)
            await admin_h.call_mainwallet(message)

        texts = [c.args[0] for c in message.answer.await_args_list]
        self.assertEqual(len(texts), 2)
        for text in texts:
            self.assertIn("Ончейн-кошелёк не настроен", text)
            self.assertIn("HD_WALLET_SEED", text)
            self.assertNotIn("bc1q", text)

    async def test_hotwallet_explains_invalid_seed(self):
        from src.handlers.user import admin as admin_h

        message = self._message()
        with (
            ExitStack() as stack,
            mock.patch.object(admin_h, "ADMIN_IDS", {ADMIN_ID}),
        ):
            _patch_wallet(stack, "only three words")
            await admin_h.call_hotwallet(message)

        text = message.answer.await_args.args[0]
        self.assertIn("недействителен", text)
        self.assertIn("12, 15, 18, 21 или 24", text)


if __name__ == "__main__":
    unittest.main()
