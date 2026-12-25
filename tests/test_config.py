import importlib
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import src.settings.config as config


class ConfigTests(unittest.TestCase):
    def _reload_with(self, updates, removes=()):
        saved = {k: os.environ.get(k) for k in set(updates) | set(removes)}
        try:
            for k in removes:
                os.environ.pop(k, None)
            os.environ.update(updates)
            importlib.reload(config)
            try:
                required = config.require_bot_token()
                require_error = None
            except RuntimeError as exc:
                required = None
                require_error = str(exc)
            try:
                db_required = config.require_database_url()
                db_error = None
            except RuntimeError as exc:
                db_required = None
                db_error = str(exc)
            return {
                **{k: getattr(config, k) for k in ("BOT_TOKEN", "DATABASE_URL", "url")},
                "required": required,
                "require_error": require_error,
                "db_required": db_required,
                "db_error": db_error,
            }
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
            importlib.reload(config)

    def test_env_vars_win_and_url_alias(self):
        values = self._reload_with(
            {
                "BOT_TOKEN": "123:test-token",
                "DATABASE_URL": "postgresql+asyncpg://u:p@db:5432/prod",
            }
        )
        self.assertEqual(values["BOT_TOKEN"], "123:test-token")
        self.assertEqual(
            values["DATABASE_URL"], "postgresql+asyncpg://u:p@db:5432/prod"
        )
        self.assertEqual(values["url"], values["DATABASE_URL"])
        self.assertEqual(values["required"], "123:test-token")

    def test_database_url_built_from_postgres_parts(self):
        values = self._reload_with(
            {
                "POSTGRES_USER": "alice",
                "POSTGRES_PASSWORD": "secret",
                "POSTGRES_HOST": "db.local",
                "POSTGRES_PORT": "5433",
                "POSTGRES_DB": "p2p",
            },
            removes=("DATABASE_URL", "DB_URL"),
        )
        self.assertEqual(
            values["DATABASE_URL"],
            "postgresql+asyncpg://alice:secret@db.local:5433/p2p",
        )

    def test_missing_database_url_is_none_and_require_raises(self):
        # No localhost defaults any more: without DATABASE_URL/POSTGRES_*
        # the URL stays None and require_database_url() explains what to set.
        values = self._reload_with(
            {},
            removes=(
                "DATABASE_URL",
                "DB_URL",
                "POSTGRES_USER",
                "POSTGRES_PASSWORD",
                "POSTGRES_HOST",
                "POSTGRES_DB",
                "POSTGRES_PORT",
                "DB_USER",
                "DB_PASSWORD",
                "DB_HOST",
                "DB_NAME",
                "DB_PORT",
            ),
        )
        self.assertIsNone(values["DATABASE_URL"])
        self.assertIsNone(values["db_required"])
        self.assertIn("DATABASE_URL", values["db_error"])
        self.assertIn(".env.example", values["db_error"])

    def test_postgres_password_is_url_quoted(self):
        values = self._reload_with(
            {
                "POSTGRES_USER": "alice",
                "POSTGRES_PASSWORD": "p@ss:word",
                "POSTGRES_HOST": "db.local",
                "POSTGRES_DB": "p2p",
            },
            removes=("DATABASE_URL", "DB_URL"),
        )
        self.assertEqual(
            values["DATABASE_URL"],
            "postgresql+asyncpg://alice:p%40ss%3Aword@db.local:5432/p2p",
        )

    def test_missing_token_raises_actionable_error(self):
        values = self._reload_with({"BOT_TOKEN": ""})
        self.assertIsNone(values["required"])
        self.assertIn(".env.example", values["require_error"])


if __name__ == "__main__":
    unittest.main()
