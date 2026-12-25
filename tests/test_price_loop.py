"""Price-parsing loop: fetch, error tolerance, cancellation, one full cycle.

The loop (src/system/middlwares_bot/update_currency.py) talks to Binance
through aiohttp; here the HTTP layer is faked so the behaviour of the
module itself is verified deterministically.
"""

import asyncio
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)

from src.system.middlwares_bot import update_currency as uc


class FakeResponse:
    def __init__(self, payload=None, exc=None):
        self._payload = payload
        self._exc = exc

    async def __aenter__(self):
        if self._exc is not None:
            raise self._exc
        return self

    async def __aexit__(self, *args):
        return False

    async def json(self):
        return self._payload


class FakeSession:
    """Minimal stand-in for aiohttp.ClientSession.get(...)."""

    def __init__(self, handler):
        self._handler = handler

    def get(self, url, timeout=None):
        part = url.rsplit("symbol=", 1)[-1]
        return self._handler(part)


class FetchOnePriceTests(unittest.IsolatedAsyncioTestCase):
    async def test_valid_response(self):
        session = FakeSession(
            lambda part: FakeResponse({"symbol": part, "price": "123.45"})
        )
        result = await uc._fetch_one_price(session, "SOLUSDT")
        self.assertEqual(result, ("SOLUSDT", 123.45))

    async def test_binance_error_payload_returns_none(self):
        # Invalid symbol: Binance answers 200/4xx with {"code":..,"msg":..}
        # and no "price" key. Must degrade to None, not raise.
        session = FakeSession(
            lambda part: FakeResponse({"code": -1121, "msg": "Invalid symbol."})
        )
        self.assertIsNone(await uc._fetch_one_price(session, "FAKEUSDT"))

    async def test_network_error_returns_none(self):
        session = FakeSession(lambda part: FakeResponse(exc=asyncio.TimeoutError()))
        self.assertIsNone(await uc._fetch_one_price(session, "SOLUSDT"))

    async def test_cancellation_propagates(self):
        # Shutdown cancels the task; the fetch must not swallow
        # CancelledError or `await task` in on_shutdown would hang.
        session = FakeSession(lambda part: FakeResponse(exc=asyncio.CancelledError()))
        with self.assertRaises(asyncio.CancelledError):
            await uc._fetch_one_price(session, "SOLUSDT")


class FakeClientSession:
    def __init__(self, handler):
        self._handler = handler

    async def __aenter__(self):
        return FakeSession(self._handler)

    async def __aexit__(self, *args):
        return False


class UpdatePricesTests(unittest.IsolatedAsyncioTestCase):
    async def test_mixed_results_keep_only_valid(self):
        def handler(part):
            if part.startswith("SOL"):
                return FakeResponse({"symbol": part, "price": "150.0"})
            return FakeResponse({"code": -1121, "msg": "Invalid symbol."})

        with mock.patch.object(
            uc.aiohttp, "ClientSession", lambda: FakeClientSession(handler)
        ):
            rates = await uc.update_cryptocurrency_price(["SOLUSDT", "FAKEUSDT"])
        self.assertEqual(rates, {"SOLUSDT": 150.0})


class OneShotFlag:
    """Loop flag that allows exactly one iteration."""

    def __init__(self):
        self.checks = 0

    def __bool__(self):
        self.checks += 1
        return self.checks == 1


class FullCycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_one_cycle_builds_parts_derives_and_upserts(self):
        captured = {}

        async def fake_fetch(parts):
            captured["parts"] = list(parts)
            return {
                "SOLUSDT": 150.0,
                "BTCUSDT": 60000.0,
                "USDTRUB": 90.0,
                "USDTUAH": 41.0,
                "USDTEUR": 0.92,
            }

        async def fake_select_listing():
            return ["SOL", "USDT", "BTC"]

        stored = {}

        async def fake_update(rates):
            stored.update(rates)

        with (
            mock.patch.object(
                uc.datapro, "processing_select_listing_crypto", fake_select_listing
            ),
            mock.patch.object(uc, "update_cryptocurrency_price", fake_fetch),
            mock.patch.object(uc.datapro, "processing_update_currency", fake_update),
            mock.patch("asyncio.sleep", new=mock.AsyncMock(return_value=None)),
        ):
            await uc.while_method_update(OneShotFlag())

        parts = captured["parts"]
        self.assertNotIn("USDTUSDT", parts)
        self.assertEqual(
            set(parts),
            {
                "SOLRUB",
                "SOLUSDT",
                "SOLUAH",
                "SOLEUR",
                "USDTRUB",
                "USDTUAH",
                "USDTEUR",
                "BTCRUB",
                "BTCUSDT",
                "BTCUAH",
                "BTCEUR",
            },
        )
        # Direct pairs pass through; missing fiat pairs are derived.
        self.assertEqual(stored["SOLUSDT"], 150.0)
        self.assertEqual(stored["SOLRUB"], 150.0 * 90.0)
        self.assertEqual(stored["SOLUAH"], 150.0 * 41.0)
        self.assertAlmostEqual(stored["SOLEUR"], 150.0 * 0.92)
        self.assertEqual(stored["BTCRUB"], 60000.0 * 90.0)
        self.assertEqual(stored["USDTRUB"], 90.0)


if __name__ == "__main__":
    unittest.main()
