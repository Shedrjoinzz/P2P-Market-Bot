import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.database import dbsession


class FakeEngine:
    def __init__(self, url, **kwargs):
        self.url = url
        self.kwargs = kwargs
        self.disposed = False

    async def dispose(self):
        self.disposed = True


class SessionmakerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.created_engines = []
        self._orig_create = dbsession.create_async_engine
        self._orig_sessionmaker = dbsession.async_sessionmaker

        def fake_create(url, **kwargs):
            engine = FakeEngine(url, **kwargs)
            self.created_engines.append(engine)
            return engine

        dbsession.create_async_engine = fake_create
        dbsession.async_sessionmaker = lambda bind, class_, **kw: ("sessionmaker", bind)
        dbsession._engine = None
        dbsession._sessionmaker = None

    def tearDown(self):
        dbsession.create_async_engine = self._orig_create
        dbsession.async_sessionmaker = self._orig_sessionmaker
        dbsession._engine = None
        dbsession._sessionmaker = None

    async def test_single_engine_and_sessionmaker_are_reused(self):
        first = dbsession.get_sessionmaker()
        second = await dbsession.create_session_pool()
        third = dbsession.get_sessionmaker()

        self.assertIs(first, second)
        self.assertIs(first, third)
        self.assertEqual(len(self.created_engines), 1)
        self.assertTrue(self.created_engines[0].kwargs.get("pool_pre_ping"))

    async def test_dispose_resets_singleton(self):
        dbsession.get_engine()
        await dbsession.dispose_engine()
        self.assertTrue(self.created_engines[0].disposed)
        self.assertIsNone(dbsession._engine)
        self.assertIsNone(dbsession._sessionmaker)

        dbsession.get_engine()
        self.assertEqual(len(self.created_engines), 2)


if __name__ == "__main__":
    unittest.main()
