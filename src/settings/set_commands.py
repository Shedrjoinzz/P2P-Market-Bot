from aiogram import types


async def set_default_commands(bot, localized=None):
    """Register the /start description per supported language (+ default).

    `localized` is _messages["commands"] passed from main.py so this
    settings module stays a leaf (no system imports).
    """
    localized = localized or {}
    for lang_code, texts in localized.items():
        await bot.set_my_commands(
            [types.BotCommand(command="start", description=texts["start"])],
            language_code=lang_code,
        )
    default_text = localized.get("ru", {}).get("start", "▶️ Запустить бота")
    await bot.set_my_commands(
        [types.BotCommand(command="start", description=default_text)]
    )
