"""Настройки бота из переменных окружения / файла .env.

Секреты (токен бота, пароль БД) больше не хранятся в коде.
Порядок загрузки: реальные переменные окружения имеют приоритет над .env.
"""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]


def _load_dotenv(path: Path) -> None:
    """Подгрузить .env, не затирая уже заданные переменные окружения."""
    if not path.is_file():
        return
    try:
        from dotenv import load_dotenv

        load_dotenv(path, override=False)
        return
    except ImportError:
        pass  # минимальный fallback-парсер KEY=VALUE ниже

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_dotenv(BASE_DIR / ".env")
if Path.cwd() != BASE_DIR:
    _load_dotenv(Path.cwd() / ".env")

BOT_TOKEN: str = os.getenv("BOT_TOKEN", "").strip()


def _build_database_url() -> str:
    direct = os.getenv("DATABASE_URL") or os.getenv("DB_URL")
    if direct:
        return direct

    user = os.getenv("POSTGRES_USER") or os.getenv("DB_USER") or "postgres"
    password = os.getenv("POSTGRES_PASSWORD") or os.getenv("DB_PASSWORD") or ""
    host = os.getenv("POSTGRES_HOST") or os.getenv("DB_HOST") or "localhost"
    port = os.getenv("POSTGRES_PORT") or os.getenv("DB_PORT") or "5432"
    name = os.getenv("POSTGRES_DB") or os.getenv("DB_NAME") or "p2p_market"
    auth = f"{user}:{password}" if password else user
    return f"postgresql+asyncpg://{auth}@{host}:{port}/{name}"


DATABASE_URL: str = _build_database_url()

# Обратная совместимость: dbsession/старый код импортируют именно `url`.
url = DATABASE_URL


def require_bot_token() -> str:
    """Fail fast with an actionable message instead of a cryptic aiogram error."""
    if not BOT_TOKEN:
        raise RuntimeError(
            "BOT_TOKEN is not set. Copy .env.example to .env "
            "(cp .env.example .env) and fill in a fresh token from @BotFather."
        )
    return BOT_TOKEN
