import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

import importlib
from types import SimpleNamespace

import src.settings.config as _config

importlib.reload(
    _config
)  # config may already be loaded with an empty token by earlier test modules
import main


def fake_event(exception, update):
    return SimpleNamespace(exception=exception, update=update)


class GlobalErrorHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def test_returns_true_and_logs_the_exception(self):
        update = SimpleNamespace(update_id=7, message=None, callback_query=None)
        with self.assertLogs("main", level="ERROR") as logs:
            result = await main.global_error_handler(
                fake_event(RuntimeError("boom"), update)
            )
        self.assertTrue(result)
        joined = "\n".join(logs.output)
        self.assertIn("Unhandled exception", joined)
        self.assertIn("RuntimeError", joined)
        self.assertIn("boom", joined)

    async def test_unknown_update_type_still_returns_true(self):
        with self.assertLogs("main", level="ERROR"):
            self.assertTrue(
                await main.global_error_handler(fake_event(ValueError("x"), None))
            )


if __name__ == "__main__":
    unittest.main()
