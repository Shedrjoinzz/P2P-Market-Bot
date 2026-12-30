"""Bot settings: key-value toggles edited from the admin panel.

Besides plain toggles (captcha) this repo owns the two
admin-editable money settings, stored as bot_settings rows:

- ``withdraw_fee:{COIN}:{NETWORK}`` — per-route withdrawal fee
  override; absent/invalid means the WITHDRAW_FEES config
  default. ``get_withdraw_fee`` is the effective-fee resolver
  used by the whole withdraw flow, and it never fails: a
  settings read error falls back to the config tariff, so a
  broken settings table cannot break withdrawals.
- ``hot_min:{NETWORK}`` — hot-wallet balance alert threshold
  (native coin units) shown in the admin Wallet section.
"""

import logging
from decimal import Decimal, InvalidOperation

from sqlalchemy import insert, select, update

from src.settings.config import (
    SWEEP_INTERVAL_SECONDS,
    SWEEPS_ENABLED,
    WITHDRAW_FEES,
)

from .dbsession import create_session_pool
from .model import Models

logger = logging.getLogger(__name__)


def _parse_setting_decimal(value) -> Decimal | None:
    """Stored bot_settings value as a non-negative Decimal."""
    if value is None:
        return None
    try:
        parsed = Decimal(str(value).strip().replace(",", "."))
    except InvalidOperation:
        return None
    return parsed if parsed >= 0 else None


def _format_setting_decimal(value: Decimal) -> str:
    return format(value.normalize(), "f")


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

    # -- withdrawal fee overrides -------------------------------------------

    @staticmethod
    def _withdraw_fee_key(coin: str, network: str) -> str:
        return f"withdraw_fee:{coin}:{network}"

    @staticmethod
    async def get_withdraw_fee_override(coin: str, network: str) -> Decimal | None:
        """Admin-panel fee for a route, or None when unset/invalid."""
        try:
            value = await SettingsRepo.get_bot_setting(
                SettingsRepo._withdraw_fee_key(coin, network)
            )
        except Exception:
            logger.debug("withdraw fee override read failed", exc_info=True)
            return None
        return _parse_setting_decimal(value)

    @staticmethod
    async def get_withdraw_fee(coin: str, network: str) -> Decimal | None:
        """Effective withdrawal fee: admin override else config default.

        Never raises — a settings failure must not break the money
        path, so any read error degrades to the WITHDRAW_FEES tariff.
        Returns None only for routes with no configured fee at all.
        """
        override = await SettingsRepo.get_withdraw_fee_override(coin, network)
        if override is not None:
            return override
        return WITHDRAW_FEES.get((coin, network))

    @staticmethod
    async def set_withdraw_fee_override(coin: str, network: str, fee: Decimal) -> None:
        await SettingsRepo.set_bot_setting(
            SettingsRepo._withdraw_fee_key(coin, network),
            _format_setting_decimal(fee),
        )

    @staticmethod
    async def clear_withdraw_fee_override(coin: str, network: str) -> None:
        await SettingsRepo.set_bot_setting(
            SettingsRepo._withdraw_fee_key(coin, network), None
        )

    # -- hot wallet alert thresholds ----------------------------------------

    @staticmethod
    def _hot_min_key(network: str) -> str:
        return f"hot_min:{network}"

    @staticmethod
    async def get_hot_min_balance(network: str) -> Decimal | None:
        """Alert threshold (native coin) for a hot wallet, or None."""
        try:
            value = await SettingsRepo.get_bot_setting(
                SettingsRepo._hot_min_key(network)
            )
        except Exception:
            logger.debug("hot min balance read failed", exc_info=True)
            return None
        return _parse_setting_decimal(value)

    @staticmethod
    async def set_hot_min_balance(network: str, value: Decimal | None) -> None:
        await SettingsRepo.set_bot_setting(
            SettingsRepo._hot_min_key(network),
            None if value is None else _format_setting_decimal(value),
        )

    # -- sweep worker runtime settings ---------------------------------------
    #
    # Overrides editable from the admin panel (Settings section);
    # the env values in config remain the defaults when unset.

    @staticmethod
    async def get_sweeps_enabled() -> bool:
        """Effective sweep on/off: panel override else SWEEPS_ENABLED."""
        try:
            value = await SettingsRepo.get_bot_setting("sweeps_enabled")
        except Exception:
            logger.debug("sweeps_enabled read failed", exc_info=True)
            return SWEEPS_ENABLED
        if value == "1":
            return True
        if value == "0":
            return False
        return SWEEPS_ENABLED

    @staticmethod
    async def set_sweeps_enabled(enabled: bool) -> None:
        await SettingsRepo.set_bot_setting("sweeps_enabled", "1" if enabled else "0")

    @staticmethod
    async def get_sweep_interval_seconds() -> int:
        """Effective sweep interval (30..86400), panel override aware."""
        try:
            value = await SettingsRepo.get_bot_setting("sweep_interval_seconds")
        except Exception:
            logger.debug("sweep interval read failed", exc_info=True)
            return SWEEP_INTERVAL_SECONDS
        try:
            seconds = int(str(value).strip())
        except (TypeError, ValueError):
            return SWEEP_INTERVAL_SECONDS
        return seconds if 30 <= seconds <= 86400 else SWEEP_INTERVAL_SECONDS

    @staticmethod
    async def set_sweep_interval_seconds(seconds: int) -> None:
        await SettingsRepo.set_bot_setting("sweep_interval_seconds", str(seconds))
