"""Alembic migration 0001 against a legacy DB copy with duplicates.

Builds a pre-constraints SQLite database (duplicate id_user/crypto rows,
NULL keys, CSV payment_method), runs ``alembic upgrade head`` in a
subprocess and verifies dedupe + constraints + JSON conversion + ledger.
Also covers the fresh-database path and a downgrade/upgrade round-trip.
"""

import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.database.dbase import DExecute
from src.database.model import Models
from tests.dbsupport import AsyncDbTestCase

REPO_ROOT = Path(__file__).resolve().parents[1]

LEGACY_SCHEMA = """
CREATE TABLE users (
    id INTEGER PRIMARY KEY, id_user BIGINT, name TEXT, lastname TEXT,
    username TEXT, positive_reviews INTEGER, negative_reviews INTEGER,
    date DATE, lang_code TEXT, currency TEXT
);
CREATE TABLE cryptocurrency_rates (
    crypto TEXT, id INTEGER PRIMARY KEY, price REAL
);
CREATE TABLE crypto_balance (
    id INTEGER PRIMARY KEY, crypto TEXT, balance NUMERIC, id_user BIGINT
);
CREATE TABLE advertisement (
    id INTEGER PRIMARY KEY, crypto TEXT, currency TEXT, crypto_rates REAL,
    count NUMERIC, payment_method TEXT, amount_time INTEGER, date DATE,
    advertisement BOOLEAN, status BOOLEAN, id_user BIGINT, type_add TEXT,
    limit_deals_min REAL, limit_deals_max REAL
);
CREATE TABLE payments_sell_method (
    id INTEGER PRIMARY KEY, id_user BIGINT, payment_method TEXT,
    payment_type TEXT, payment_data TEXT, payment_title TEXT, payment_currency TEXT
);
"""


def _seed_legacy(conn):
    conn.executescript(LEGACY_SCHEMA)
    # users: duplicate id_user=100, plus a NULL-key junk row.
    conn.executemany(
        "INSERT INTO users (id, id_user, name) VALUES (?, ?, ?)",
        [(1, 100, "first"), (2, 100, "dupe"), (3, 200, "other"), (4, None, "junk")],
    )
    # rates: duplicate BTC rows.
    conn.executemany(
        "INSERT INTO cryptocurrency_rates (id, crypto, price) VALUES (?, ?, ?)",
        [(1, "BTC", 60000), (2, "BTC", 61000), (3, "ETH", 3000)],
    )
    # balances: duplicate (1, BTC) rows, one NULL balance.
    conn.executemany(
        "INSERT INTO crypto_balance (id, crypto, balance, id_user) VALUES (?, ?, ?, ?)",
        [
            (1, "BTC", 1.5, 1),
            (2, "BTC", 2.5, 1),
            (3, "BTC", None, 1),
            (4, "ETH", 3.0, 1),
        ],
    )
    # advertisements: CSV, already-JSON and NULL payment methods.
    conn.executemany(
        "INSERT INTO advertisement (id, crypto, payment_method) VALUES (?, ?, ?)",
        [(1, "BTC", "3,7"), (2, "ETH", "[1]"), (3, "USDT", None)],
    )
    conn.executemany(
        "INSERT INTO payments_sell_method (id, id_user, payment_method) VALUES (?, ?, ?)",
        [(3, 1, "Sberbank"), (7, 1, "Tinkoff")],
    )
    conn.commit()


def _unique_columns(conn, table):
    """Sets of column-tuples covered by a UNIQUE index/constraint."""
    result = set()
    for row in conn.execute(f"PRAGMA index_list({table})"):
        # row: seq, name, unique, origin, partial
        if not row[2]:
            continue
        cols = tuple(r[2] for r in conn.execute(f"PRAGMA index_info({row[1]})"))
        result.add(cols)
    return result


@unittest.skipUnless(
    importlib.util.find_spec("alembic") is not None,
    "alembic required: pip install -r requirements.txt",
)
class MigrationTests(unittest.TestCase):
    def _alembic(self, db_path, *args):
        env = dict(os.environ)
        env["ALEMBIC_DATABASE_URL"] = f"sqlite:///{db_path}"
        env.pop("DATABASE_URL", None)
        return subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=180,
        )

    def _tmp_db(self, seed=False):
        fd, path = tempfile.mkstemp(suffix=".sqlite")
        os.close(fd)
        self.addCleanup(lambda: Path(path).unlink(missing_ok=True))
        if seed:
            conn = sqlite3.connect(path)
            try:
                _seed_legacy(conn)
            finally:
                conn.close()
        return path

    def test_upgrade_on_legacy_db_with_duplicates(self):
        path = self._tmp_db(seed=True)
        proc = self._alembic(path, "upgrade", "head")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        conn = sqlite3.connect(path)
        try:
            # Duplicates collapsed to the MIN(id) row; NULL keys gone.
            users = conn.execute(
                "SELECT id, name FROM users WHERE id_user = 100"
            ).fetchall()
            self.assertEqual(users, [(1, "first")])
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM users WHERE id_user IS NULL"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(
                conn.execute(
                    "SELECT COUNT(*) FROM cryptocurrency_rates WHERE crypto = 'BTC'"
                ).fetchone()[0],
                1,
            )
            balances = conn.execute(
                "SELECT balance FROM crypto_balance WHERE id_user = 1 AND crypto = 'BTC'"
            ).fetchall()
            self.assertEqual(len(balances), 1)

            # UNIQUE coverage on the key columns.
            self.assertIn(("id_user",), _unique_columns(conn, "users"))
            self.assertIn(("crypto",), _unique_columns(conn, "cryptocurrency_rates"))
            self.assertIn(
                ("id_user", "crypto"), _unique_columns(conn, "crypto_balance")
            )

            # CSV -> JSON conversion (NULL becomes "[]").
            ads = dict(
                conn.execute("SELECT id, payment_method FROM advertisement").fetchall()
            )
            self.assertEqual(ads[1], "[3, 7]")
            self.assertEqual(ads[2], "[1]")
            self.assertEqual(ads[3], "[]")
            self.assertEqual(json.loads(ads[1]), [3, 7])

            # Ledger table exists and starts empty.
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertIn("ledger_transactions", tables)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM ledger_transactions").fetchone()[0],
                0,
            )
        finally:
            conn.close()

    def test_upgrade_on_fresh_database_creates_schema(self):
        path = self._tmp_db(seed=False)
        proc = self._alembic(path, "upgrade", "head")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        from src.database.model import Base

        conn = sqlite3.connect(path)
        try:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertTrue(set(Base.metadata.tables) <= tables)
        finally:
            conn.close()

    def test_downgrade_then_upgrade_roundtrip(self):
        path = self._tmp_db(seed=True)
        proc = self._alembic(path, "upgrade", "head")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        proc = self._alembic(path, "downgrade", "base")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

        conn = sqlite3.connect(path)
        try:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table'"
                )
            }
            self.assertNotIn("ledger_transactions", tables)
            raw = conn.execute(
                "SELECT payment_method FROM advertisement WHERE id = 1"
            ).fetchone()[0]
            self.assertEqual(raw, "3,7")  # back to CSV
        finally:
            conn.close()

        proc = self._alembic(path, "upgrade", "head")
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)


if __name__ == "__main__":
    unittest.main()


class NumericColumnsTests(AsyncDbTestCase):
    """Post-0004 value types: rates/limits round-trip as Decimal."""

    async def test_ad_and_rates_roundtrip_decimal(self):
        from datetime import date
        from decimal import Decimal

        await self._insert(
            Models.Payments,
            id=1,
            id_user=1,
            payment_method="Sberbank",
            payment_type="card",
            payment_data="1111222233334444",
            payment_title="t",
            payment_currency="RUB",
        )
        ok = await DExecute.add_advertisement(
            crypto="BTC",
            currency="USDT",
            crypto_rates=Decimal("65000.12345678"),
            count=Decimal("0.5"),
            payment_method=[1],
            amount_time=15,
            date=date(2024, 1, 1),
            advertisement=False,
            status=False,
            id_user=1,
            type_add="buy",
            limit_deals=[Decimal("100.5"), Decimal("5000.25")],
        )
        self.assertTrue(ok)
        ads = await DExecute.select_advertisement(1)
        offer = await DExecute.select_offer(ads[0].id)
        self.assertIsInstance(offer.crypto_rates, Decimal)
        self.assertEqual(offer.crypto_rates, Decimal("65000.12345678"))
        self.assertEqual(offer.limit_deals_min, Decimal("100.5"))
        self.assertEqual(offer.limit_deals_max, Decimal("5000.25"))

        # Price-feed path: float input is converted at the upsert boundary.
        await DExecute.update_currency({"BTCUSDT": 65000.1})
        price = await DExecute.select_one_crypto_rates("BTCUSDT")
        self.assertIsInstance(price, Decimal)
        self.assertEqual(price, Decimal("65000.1"))
