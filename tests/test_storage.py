"""FSM storage selection: Redis when REDIS_URL is set, memory otherwise.

The Redis round-trip test runs against fakeredis (shared FakeServer
between two storage instances simulates two bot processes); it is
skipped when fakeredis is not installed.
"""

import importlib.util
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from aiogram.contrib.fsm_storage.memory import MemoryStorage
from aiogram.contrib.fsm_storage.redis import RedisStorage2

import loader


class StorageSelectionTests(unittest.TestCase):
    def test_unset_url_is_memory(self):
        self.assertIsInstance(loader.create_fsm_storage(None), MemoryStorage)
        self.assertIsInstance(loader.create_fsm_storage(""), MemoryStorage)

    def test_redis_url_parsing(self):
        storage = loader.create_fsm_storage("redis://:secret@redis-host:6380/3")
        self.assertIsInstance(storage, RedisStorage2)
        kwargs = storage._redis.connection_pool.connection_kwargs
        self.assertEqual(kwargs["host"], "redis-host")
        self.assertEqual(kwargs["port"], 6380)
        self.assertEqual(kwargs["db"], 3)
        self.assertEqual(kwargs["password"], "secret")

    def test_rediss_url_enables_ssl_and_defaults(self):
        storage = loader.create_fsm_storage("rediss://redis-host")
        kwargs = storage._redis.connection_pool.connection_kwargs
        self.assertEqual(kwargs["port"], 6379)
        self.assertEqual(kwargs["db"], 0)
        pool = storage._redis.connection_pool
        self.assertEqual(pool.connection_class.__name__, "SSLConnection")

    def test_bad_scheme_rejected(self):
        with self.assertRaises(RuntimeError):
            loader.create_fsm_storage("http://localhost:6379/0")


@unittest.skipUnless(
    importlib.util.find_spec("fakeredis") is not None, "fakeredis not installed"
)
class RedisStorageRoundTripTests(unittest.IsolatedAsyncioTestCase):
    async def test_state_and_data_shared_between_instances(self):
        from fakeredis import FakeServer
        from fakeredis.aioredis import FakeRedis

        server = FakeServer()

        def fake_redis_factory(**kwargs):
            return FakeRedis(server=server, **kwargs)

        with mock.patch("redis.asyncio.Redis", fake_redis_factory):
            first = loader.create_fsm_storage("redis://localhost:6379/0")
            second = loader.create_fsm_storage("redis://localhost:6379/0")
            try:
                await first.set_state(chat=123, user=123, state="DealAccept:amount")
                await first.update_data(chat=123, user=123, offer_id=5, payment_id=2)

                # A second "process" sees the first one's FSM state.
                self.assertEqual(
                    await second.get_state(chat=123, user=123), "DealAccept:amount"
                )
                self.assertEqual(
                    await second.get_data(chat=123, user=123),
                    {"offer_id": 5, "payment_id": 2},
                )

                await second.reset_state(chat=123, user=123)
                self.assertIsNone(await first.get_state(chat=123, user=123))
            finally:
                await first.close()
                await second.close()


if __name__ == "__main__":
    unittest.main()
