"""pg_dump backup of the bot database with rotation.

Usage (from the repository root):
    python -m scripts.backup_postgres [--dir backups] [--keep 14]

Reads DATABASE_URL from the app config, converts it to a libpq URI
(drops the SQLAlchemy dialect suffix), streams ``pg_dump`` output
through gzip into ``<dir>/db-YYYYMMDD-HHMMSS.sql.gz`` and deletes older
backups beyond ``--keep``.

Schedule with cron, e.g. daily at 03:00 (adjust paths):
    0 3 * * * cd /path/to/P2P-Market-Bot && .venv/bin/python -m scripts.backup_postgres >> backups/backup.log 2>&1
"""

import argparse
import gzip
import logging
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote, urlparse, urlunparse

from src.settings.config import require_database_url

logger = logging.getLogger(__name__)


def libpq_uri(url: str) -> str:
    """Strip the SQLAlchemy dialect so libpq/pg_dump accepts the URI."""
    return url.replace("+asyncpg", "").replace("+aiosqlite", "")


def split_libpq(url: str):
    """(URI without password, password or None) for the pg_dump call.

    The password must not travel in argv (visible in `ps` to every local
    user); the caller passes it via the PGPASSWORD environment variable.
    """
    parsed = urlparse(libpq_uri(url))
    password = unquote(parsed.password) if parsed.password else None
    netloc = parsed.hostname or ""
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    if parsed.username:
        netloc = f"{parsed.username}@{netloc}"
    return urlunparse(parsed._replace(netloc=netloc)), password


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", default="backups", help="backup directory")
    parser.add_argument("--keep", type=int, default=14, help="backups to keep")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s"
    )

    pg_dump = shutil.which("pg_dump")
    if pg_dump is None:
        logger.error("pg_dump not found in PATH; install postgresql-client")
        return 2

    backup_dir = Path(args.dir)
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / ("db-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".sql.gz")

    logger.info("pg_dump -> %s", target)
    try:
        db_uri, db_password = split_libpq(require_database_url())
        pg_env = dict(os.environ)
        if db_password:
            pg_env["PGPASSWORD"] = db_password
        with gzip.open(target, "wb", compresslevel=6) as gz:
            proc = subprocess.run(
                [pg_dump, "--dbname", db_uri, "--format", "plain"],
                stdout=gz,
                stderr=subprocess.PIPE,
                text=True,
                env=pg_env,
            )
    except FileNotFoundError:
        logger.error("pg_dump not found in PATH; install postgresql-client")
        return 2

    if proc.returncode != 0:
        logger.error("pg_dump failed (rc=%s): %s", proc.returncode, proc.stderr.strip())
        target.unlink(missing_ok=True)
        return proc.returncode or 1

    backups = sorted(
        backup_dir.glob("db-*.sql.gz"), key=lambda p: p.stat().st_mtime, reverse=True
    )
    for old in backups[args.keep :]:
        logger.info("rotating out %s", old)
        old.unlink(missing_ok=True)

    logger.info("backup complete: %s (%s bytes)", target, target.stat().st_size)
    return 0


if __name__ == "__main__":
    sys.exit(main())
