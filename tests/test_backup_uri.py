"""pg_dump credential handling: password must not end up in argv."""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)

from scripts.backup_postgres import split_libpq


class SplitLibpqTests(unittest.TestCase):
    def test_password_moved_out_of_uri(self):
        uri, password = split_libpq(
            "postgresql+asyncpg://user:p%40ss@db.example.com:5432/market"
        )
        self.assertEqual(uri, "postgresql://user@db.example.com:5432/market")
        self.assertEqual(password, "p@ss")
        self.assertNotIn("p%40ss", uri)
        self.assertNotIn("p@ss", uri)

    def test_no_password(self):
        uri, password = split_libpq("postgresql+asyncpg://user@db.example.com/market")
        self.assertEqual(uri, "postgresql://user@db.example.com/market")
        self.assertIsNone(password)

    def test_plain_password_and_port(self):
        uri, password = split_libpq("postgresql://user:secret@localhost:5432/db")
        self.assertEqual(uri, "postgresql://user@localhost:5432/db")
        self.assertEqual(password, "secret")


if __name__ == "__main__":
    unittest.main()
