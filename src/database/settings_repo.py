"""Bot settings: key-value toggles edited from the admin panel."""

import logging

from sqlalchemy import insert, select, update

from .dbsession import create_session_pool
from .model import Models

logger = logging.getLogger(__name__)


class SettingsRepo:
    @staticmethod
    async def get_bot_setting(key: str) -> str | None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.BotSettings.value).where(
                        Models.BotSettings.key == key
                    )
                )
                return result.scalar_one_or_none()
            finally:
                await session.aclose()

    @staticmethod
    async def set_bot_setting(key: str, value: str | None) -> None:
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                updated = await session.execute(
                    update(Models.BotSettings)
                    .where(Models.BotSettings.key == key)
                    .values(value=value)
                )
                if updated.rowcount != 1:
                    await session.execute(
                        insert(Models.BotSettings).values(key=key, value=value)
                    )
                await session.commit()
            finally:
                await session.aclose()
