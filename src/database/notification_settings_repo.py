"""Per-user notification preferences for Settings -> Notifications.

One lazily-created row per user. Reading settings for a user without
a row returns the defaults (every category enabled, every sound off)
without writing anything; the first toggle creates the row. Covered
senders (admin broadcasts, the new-referral notice) ask this repo
whether to send and whether delivery should be silent
(``disable_notification=True`` in Telegram terms).
"""

import logging

from sqlalchemy import insert, or_, select, update
from sqlalchemy.exc import IntegrityError

from .dbsession import create_session_pool
from .model import Models, NotificationSettingsInfo

logger = logging.getLogger(__name__)

NOTIFICATION_NEWS = "news"
NOTIFICATION_MARKETING = "marketing"
NOTIFICATION_REFERRAL_REWARDS = "referral_rewards"

NOTIFICATION_CATEGORIES = (
    NOTIFICATION_NEWS,
    NOTIFICATION_MARKETING,
    NOTIFICATION_REFERRAL_REWARDS,
)

# category -> (enabled column, sound column)
_NOTIFICATION_COLUMNS = {
    NOTIFICATION_NEWS: (
        Models.UserNotificationSettings.news_enabled,
        Models.UserNotificationSettings.news_sound,
    ),
    NOTIFICATION_MARKETING: (
        Models.UserNotificationSettings.marketing_enabled,
        Models.UserNotificationSettings.marketing_sound,
    ),
    NOTIFICATION_REFERRAL_REWARDS: (
        Models.UserNotificationSettings.referral_rewards_enabled,
        Models.UserNotificationSettings.referral_rewards_sound,
    ),
}

_DEFAULT_VALUES = {
    "news_enabled": True,
    "news_sound": False,
    "marketing_enabled": True,
    "marketing_sound": False,
    "referral_rewards_enabled": True,
    "referral_rewards_sound": False,
}


def _info(row) -> NotificationSettingsInfo:
    def flag(column_name, default):
        value = getattr(row, column_name)
        return default if value is None else bool(value)

    return NotificationSettingsInfo(
        row.id_user,
        flag("news_enabled", True),
        flag("news_sound", False),
        flag("marketing_enabled", True),
        flag("marketing_sound", False),
        flag("referral_rewards_enabled", True),
        flag("referral_rewards_sound", False),
        row.updated_at,
    )


def _defaults(user_id: int) -> NotificationSettingsInfo:
    return NotificationSettingsInfo(
        user_id,
        True,
        False,
        True,
        False,
        True,
        False,
        None,
    )


class NotificationSettingsRepo:
    @staticmethod
    async def get_notification_settings(user_id: int) -> NotificationSettingsInfo:
        """Stored settings, or the defaults when nothing was toggled yet."""
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.UserNotificationSettings).where(
                        Models.UserNotificationSettings.id_user == user_id
                    )
                )
                row = result.scalar_one_or_none()
                return _info(row) if row is not None else _defaults(user_id)
            finally:
                await session.aclose()

    @staticmethod
    async def set_notification_setting(
        user_id: int,
        category: str,
        enabled: bool | None = None,
        sound: bool | None = None,
    ) -> NotificationSettingsInfo | None:
        """Set one category's enabled/sound flags, creating the row with
        defaults for everything else. None for an unknown category or
        when neither flag is given."""
        columns = _NOTIFICATION_COLUMNS.get(category)
        if columns is None or (enabled is None and sound is None):
            return None
        enabled_col, sound_col = columns
        values = {}
        if enabled is not None:
            values[enabled_col.key] = bool(enabled)
        if sound is not None:
            values[sound_col.key] = bool(sound)

        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.UserNotificationSettings)
                    .where(Models.UserNotificationSettings.id_user == user_id)
                    .with_for_update()
                )
                row = result.scalar_one_or_none()
                if row is not None:
                    updated = await session.execute(
                        update(Models.UserNotificationSettings)
                        .where(Models.UserNotificationSettings.id_user == user_id)
                        .values(**values)
                        .returning(Models.UserNotificationSettings)
                    )
                    info = _info(updated.scalar_one())
                    await session.commit()
                    return info
                try:
                    inserted = await session.execute(
                        insert(Models.UserNotificationSettings)
                        .values(
                            **{**_DEFAULT_VALUES, **values},
                            id_user=user_id,
                        )
                        .returning(Models.UserNotificationSettings)
                    )
                    info = _info(inserted.scalar_one())
                    await session.commit()
                    return info
                except IntegrityError:
                    # A concurrent first toggle created the row; update
                    # that row instead of failing the tap.
                    await session.rollback()
                    updated = await session.execute(
                        update(Models.UserNotificationSettings)
                        .where(Models.UserNotificationSettings.id_user == user_id)
                        .values(**values)
                        .returning(Models.UserNotificationSettings)
                    )
                    changed = updated.scalar_one_or_none()
                    await session.commit()
                    return _info(changed) if changed is not None else None
            finally:
                await session.aclose()

    @staticmethod
    async def notification_recipients(category: str) -> list:
        """[(user_id, sound_enabled)] allowed to receive `category`.

        Users without a settings row count as enabled with sound off
        (the defaults). Unknown categories yield no recipients.
        """
        columns = _NOTIFICATION_COLUMNS.get(category)
        if columns is None:
            return []
        enabled_col, sound_col = columns
        pool = await create_session_pool()
        async with pool.begin() as session:
            try:
                result = await session.execute(
                    select(Models.Users.id_user, sound_col)
                    .outerjoin(
                        Models.UserNotificationSettings,
                        Models.UserNotificationSettings.id_user == Models.Users.id_user,
                    )
                    .where(
                        or_(enabled_col.is_(None), enabled_col == True)
                    )  # noqa: E712
                    .order_by(Models.Users.id_user)
                )
                return [
                    (user_id, bool(sound) if sound is not None else False)
                    for user_id, sound in result.all()
                ]
            finally:
                await session.aclose()
