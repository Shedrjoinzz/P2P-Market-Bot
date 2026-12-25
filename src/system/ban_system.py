"""Ban checks with lazy expiry.

BanSystem.date stores the ban *expiry* date (see DExecute.add_in_ban_user:
today + days). A ban is active only while expiry > today; on the expiry
date itself the user is free again. Expired rows are deleted lazily here,
on first check — the old code only unbanned when ``expiry == today``
exactly, so a ban whose expiry day was missed (bot down / user absent)
stayed in force forever, and handlers using is_ban_user never expired
bans at all.
"""
import logging
from datetime import date

from src.database.dbase import DExecute

logger = logging.getLogger(__name__)


def is_ban_expired(expiry, today: date | None = None) -> bool:
    """True if a ban with this expiry date is no longer in force."""
    if expiry is None:
        return False
    if today is None:
        today = date.today()
    try:
        return expiry <= today
    except TypeError:
        # Unexpected stored type: fail closed (treat as still banned).
        logger.warning("Uncomparable ban expiry value: %r", expiry)
        return False


async def is_ban_user(id_user: int) -> bool:
    """True only for a currently-active ban; lazily removes expired bans."""
    user = await DExecute.is_user_ban(id_user)
    if not user:
        return False
    # is_user_ban returns (id_user, discription, date)
    expiry = user[2] if len(user) >= 3 else None
    if is_ban_expired(expiry):
        logger.info("Ban expired for user %s (expiry=%s); removing it", id_user, expiry)
        await DExecute.delete_in_ban_user(id_user)
        return False
    return True
