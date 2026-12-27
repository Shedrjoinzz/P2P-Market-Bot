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


def paginate(items, page=1, per_page=10):
    """Slice ``items`` for a 1-based page; returns (page_items, page,
    total_pages) with the page clamped into range."""
    items = list(items)
    total_pages = max(1, -(-len(items) // per_page))
    page = min(max(1, page), total_pages)
    start = (page - 1) * per_page
    return items[start : start + per_page], page, total_pages


def nav_row(prev_data=None, next_data=None):
    """One pagination row with ⬅️/➡️ buttons for the given callback data."""
    from aiogram.types import InlineKeyboardButton

    row = []
    if prev_data:
        row.append(InlineKeyboardButton(text="⬅️", callback_data=prev_data))
    if next_data:
        row.append(InlineKeyboardButton(text="➡️", callback_data=next_data))
    return row
