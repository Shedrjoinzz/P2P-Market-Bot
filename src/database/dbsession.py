from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.settings.config import require_database_url

# Один engine и один sessionmaker на процесс (раньше create_async_engine
# вызывался на каждый запрос в DExecute, а pool никогда не диспоузился).
_engine = None
_sessionmaker = None


def get_engine():
    global _engine, _sessionmaker
    if _engine is None:
        _engine = create_async_engine(
            require_database_url(),
            pool_pre_ping=True,
        )
        _sessionmaker = async_sessionmaker(
            bind=_engine,
            class_=AsyncSession,
            expire_on_commit=False,
        )
    return _engine


def get_sessionmaker():
    get_engine()
    return _sessionmaker


async def create_session_pool():
    """Backwards-compatible async accessor used throughout DExecute.

    Returns the process-wide singleton sessionmaker instead of building a
    new engine on every call.
    """
    return get_sessionmaker()


async def dispose_engine() -> None:
    global _engine, _sessionmaker
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _sessionmaker = None
