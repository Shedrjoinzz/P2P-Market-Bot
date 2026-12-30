"""Settings -> Fees and limits: read-only tariffs screen.

Wallet numbers must match src.settings.config (WITHDRAW_FEES /
WITHDRAW_MIN); P2P numbers must match the config percents and the
filters.limits fiat range for the user's bot currency, plus the
optional admin-set maximum ad volume when configured.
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

from src.database.dbase import DExecute
from src.database.model import Models
from src.settings.config import WITHDRAW_FEES, WITHDRAW_MIN
from tests.dbsupport import AsyncDbTestCase

USER = 970001
USER_USD = 970002


async def _insert_user(case, user_id, currency="rub"):
    await case._insert(
        Models.Users,
        id_user=user_id,
        username=f"user{user_id}",
        date=date(2024, 1, 1),
        lang_code="en",
        currency=currency,
    )


async def _insert_listing(case, name):
    await case._insert(
        Models.Listing,
        name=name,
        date=date(2024, 1, 1),
        status=True,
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


class FeesSettingsTests(AsyncDbTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await _insert_user(self, USER)
        await _insert_user(self, USER_USD, currency="usd")
        await _insert_listing(self, "USDT")
        await _insert_listing(self, "BTC")

        from src.handlers.user import fees as fees_h

        self.fees_h = fees_h

    async def test_settings_menu_has_fees_button(self):
        from src.handlers.keyboards.inline_keyboards import setting_menu

        markup = await setting_menu("en", "RUB")
        self.assertIn("fees_menu", _callbacks(markup))
        self.assertTrue(any("Fees and limits" in label for label in _labels(markup)))

    async def test_root_and_wallet_navigation(self):
        root = FakeCall("fees_menu")
        await self.fees_h.fees_menu(root)
        text, markup = root.message.edits[-1]
        self.assertIn("Choose a section", text)
        self.assertEqual(_callbacks(markup), ["fees_wallet", "fees_p2p", "setting"])

        wallet = FakeCall("fees_wallet")
        await self.fees_h.fees_wallet(wallet)
        text, markup = wallet.message.edits[-1]
        self.assertIn("Choose a cryptocurrency", text)
        self.assertEqual(
            _callbacks(markup),
            [
                "fees_wallet_coin_BTC",
                "fees_wallet_coin_LTC",
                "fees_wallet_coin_USDT",
                "fees_wallet_coin_ETH",
                "fees_wallet_coin_TRX",
                "fees_wallet_coin_USDC",
                "fees_wallet_coin_XAUT",
                "fees_wallet_coin_GRAM",
                "fees_menu",
            ],
        )

    async def test_wallet_single_network_view_uses_config(self):
        call = FakeCall("fees_wallet_coin_BTC")
        await self.fees_h.fees_wallet_coin(call)
        text, markup = call.message.edits[-1]
        fee = WITHDRAW_FEES[("BTC", "BTC")]
        minimum = WITHDRAW_MIN["BTC"]
        self.assertIn("BTC", text)
        self.assertIn(format(fee.normalize(), "f"), text)
        self.assertIn(format(minimum.normalize(), "f"), text)
        self.assertIn("no minimum limit", text)
        self.assertEqual(_callbacks(markup), ["fees_wallet"])

    async def test_wallet_usdt_network_picker_and_view(self):
        picker = FakeCall("fees_wallet_coin_USDT")
        await self.fees_h.fees_wallet_coin(picker)
        text, markup = picker.message.edits[-1]
        self.assertIn("Choose a network for USDT", text)
        self.assertEqual(
            _callbacks(markup),
            [
                "fees_wallet_net_USDT_TRON",
                "fees_wallet_net_USDT_ETH",
                "fees_wallet_net_USDT_BSC",
                "fees_wallet",
            ],
        )

        view = FakeCall("fees_wallet_net_USDT_TRON")
        await self.fees_h.fees_wallet_network(view)
        text, markup = view.message.edits[-1]
        self.assertIn("USDT", text)
        self.assertIn("TRON (TRC-20)", text)
        self.assertIn(format(WITHDRAW_FEES[("USDT", "TRON")].normalize(), "f"), text)
        self.assertEqual(_callbacks(markup), ["fees_wallet_coin_USDT"])

    async def test_p2p_navigation_and_view_rub(self):
        picker = FakeCall("fees_p2p")
        await self.fees_h.fees_p2p(picker)
        text, markup = picker.message.edits[-1]
        self.assertIn("view its commission and limits", text)
        self.assertEqual(
            _callbacks(markup),
            ["fees_p2p_coin_USDT", "fees_p2p_coin_BTC", "fees_menu"],
        )

        view = FakeCall("fees_p2p_coin_USDT")
        await self.fees_h.fees_p2p_coin(view)
        text, markup = view.message.edits[-1]
        self.assertIn("Tether (USDT)", text)
        self.assertIn("To buy: <b>0%</b>", text)
        self.assertIn("To sell: <b>0%</b>", text)
        self.assertIn("100 RUB", text)
        self.assertIn("5 000 000 RUB", text)
        self.assertEqual(_callbacks(markup), ["fees_p2p"])

    async def test_p2p_view_usd_range_and_admin_max_line(self):
        await DExecute.set_limitations_crypto("USDT", Decimal("1000"), Decimal("500"))
        view = FakeCall("fees_p2p_coin_USDT", user_id=USER_USD)
        await self.fees_h.fees_p2p_coin(view)
        text = view.message.edits[-1][0]
        self.assertIn("2 USD", text)
        self.assertIn("100 000 USD", text)
        self.assertIn("1000 USDT", text)
        self.assertIn("500 USDT", text)

    async def test_unknown_coin_or_route_ignored(self):
        bad_coin = FakeCall("fees_wallet_coin_BNB")
        await self.fees_h.fees_wallet_coin(bad_coin)
        self.assertEqual(bad_coin.message.edits, [])

        bad_route = FakeCall("fees_wallet_net_USDT_TON")
        await self.fees_h.fees_wallet_network(bad_route)
        self.assertEqual(bad_route.message.edits, [])

        bad_p2p = FakeCall("fees_p2p_coin_GRAM")
        await self.fees_h.fees_p2p_coin(bad_p2p)
        self.assertEqual(bad_p2p.message.edits, [])


if __name__ == "__main__":
    unittest.main()
