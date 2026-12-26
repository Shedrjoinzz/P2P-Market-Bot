from aiogram import types


async def set_default_commands(dp, localized=None):
    """Register the /start description per supported language (+ default).

    `localized` is _messages["commands"] passed from main.py so this
    settings module stays a leaf (no system imports).
    """
    localized = localized or {}
    for lang_code, texts in localized.items():
        await dp.bot.set_my_commands(
            [types.BotCommand("start", texts["start"])], language_code=lang_code
        )
    default_text = localized.get("ru", {}).get("start", "▶️ Запустить бота")
    await dp.bot.set_my_commands([types.BotCommand("start", default_text)])
