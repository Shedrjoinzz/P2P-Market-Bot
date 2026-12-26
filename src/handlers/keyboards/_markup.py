from aiogram.types import InlineKeyboardMarkup


class _MarkupBuilder:
    """Collects buttons with aiogram 2 ``add``/``insert`` packing semantics.

    aiogram 3 ``InlineKeyboardMarkup`` only accepts a ready-made
    ``inline_keyboard`` grid (no ``row_width``/``add``/``insert``).
    This builder reproduces the v2 layout exactly: buttons flow into
    the last row while it has fewer than ``row_width`` buttons, then a
    new row starts. Call ``.build()`` to get the markup.
    """

    def __init__(self, row_width: int = 1):
        self.row_width = row_width
        self.rows: list[list] = []

    def _push(self, button):
        if not self.rows or len(self.rows[-1]) >= self.row_width:
            self.rows.append([])
        self.rows[-1].append(button)
        return self

    def add(self, *buttons):
        for button in buttons:
            self._push(button)
        return self

    def insert(self, button):
        return self._push(button)

    def build(self):
        return InlineKeyboardMarkup(inline_keyboard=self.rows)
