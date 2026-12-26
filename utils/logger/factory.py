from logging import getLogger
from typing import Any


class LoggerFactory:
    """Attribute access returns a logger: ``loggers.database.pool`` ->
    ``logging.getLogger("database.pool")``.

    Uses ``__getattr__`` (only called when normal lookup fails) instead of
    the old ``__getattribute__`` override, which intercepted *every*
    attribute access including dunders and broke copy/pickle/introspection.
    """

    def __getattr__(self, name: str) -> Any:
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        return getLogger(name=name.replace("_", "."))


# Backwards-compatible alias (the original class name was misspelled).
LoggerFavtory = LoggerFactory

loggers = LoggerFactory()
