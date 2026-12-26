"""Multilingual layer: catalog parity, placeholders, code-referenced keys,
language-code normalization (read/write), localized bot commands."""

import os
import re
import sys
import unittest
from pathlib import Path
from string import Formatter
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

from src.database.dbase import DExecute
from src.database.model import (
    SUPPORTED_LANG_CODES,
    Models,
    normalize_lang_code,
)
from src.settings.set_commands import set_default_commands
from src.system.message_system import _messages
from tests.dbsupport import AsyncDbTestCase

ROOT = Path(__file__).resolve().parents[1]
_FORMATTER = Formatter()


def _placeholders(text):
    # Sorted list (multiset), not a set: positional {} count matters —
    # a translation dropping one {} shifts every following value.
    return sorted(
        field for _, field, _, _ in _FORMATTER.parse(text) if field is not None
    )


class CatalogParityTests(unittest.TestCase):
    def test_all_sections_cover_supported_languages(self):
        for section, langs in _messages.items():
            self.assertEqual(set(langs), set(SUPPORTED_LANG_CODES), section)

    def test_key_parity_across_languages(self):
        for section, langs in _messages.items():
            key_sets = [set(catalog) for catalog in langs.values()]
            for other in key_sets[1:]:
                self.assertEqual(key_sets[0], other, section)

    def test_placeholder_parity_across_languages(self):
        for section, langs in _messages.items():
            all_keys = set().union(*(set(c) for c in langs.values()))
            for key in all_keys:
                signatures = {
                    lang: _placeholders(catalog[key])
                    for lang, catalog in langs.items()
                    if key in catalog
                }
                values = list(signatures.values())
                if values and any(v != values[0] for v in values[1:]):
                    self.fail(f"{section}/{key} placeholder mismatch: {signatures}")


class ReferencedKeysTests(unittest.TestCase):
    """Every literal _messages key used in src/ must exist in all languages."""

    _PAT_FULL = re.compile(r'\["(message|button)"\]\[[^\]]+\]\["([A-Za-z0-9_]+)"\]')
    _PAT_LOCAL = re.compile(r"\bmessages\[\"([A-Za-z0-9_]+)\"\]")

    def _referenced(self):
        found = {"message": set(), "button": set()}
        for path in (ROOT / "src").rglob("*.py"):
            text = path.read_text(errors="ignore")
            if "_messages" not in text and "messages" not in text:
                continue
            for section, key in self._PAT_FULL.findall(text):
                found[section].add(key)
            for key in self._PAT_LOCAL.findall(text):
                found["message"].add(key)
        return found

    def test_all_referenced_keys_exist_in_every_language(self):
        for section, keys in self._referenced().items():
            for lang, catalog in _messages[section].items():
                missing = keys - set(catalog)
                self.assertEqual(
                    missing,
                    set(),
                    f"{section}/{lang} missing keys referenced in code: {sorted(missing)}",
                )


class NormalizeLangCodeTests(unittest.TestCase):
    def test_supported_pass_through(self):
        self.assertEqual(normalize_lang_code("ru"), "ru")
        self.assertEqual(normalize_lang_code("en"), "en")
        self.assertEqual(normalize_lang_code("uk"), "uk")
        self.assertEqual(normalize_lang_code("kk"), "kk")
        self.assertEqual(normalize_lang_code("es"), "es")
        self.assertEqual(normalize_lang_code("uz"), "uz")
        self.assertEqual(normalize_lang_code("az"), "az")
        self.assertEqual(normalize_lang_code("tr"), "tr")
        self.assertEqual(normalize_lang_code("pt"), "pt")
        self.assertEqual(normalize_lang_code("id"), "id")

    def test_case_and_region_variants_normalize(self):
        self.assertEqual(normalize_lang_code("RU"), "ru")
        self.assertEqual(normalize_lang_code("ru-RU"), "ru")
        self.assertEqual(normalize_lang_code("uk-UA"), "uk")
        self.assertEqual(normalize_lang_code("es_ES"), "es")
        self.assertEqual(normalize_lang_code(" kk-KZ "), "kk")
        self.assertEqual(normalize_lang_code("PT-BR"), "pt")
        self.assertEqual(normalize_lang_code("uz-UZ"), "uz")
        self.assertEqual(normalize_lang_code("TR"), "tr")

    def test_unsupported_fall_back_to_en(self):
        for bad in (None, "", "de", "xx-YY", 42, ["ru"]):
            self.assertEqual(normalize_lang_code(bad), "en", repr(bad))


class LangDbTests(AsyncDbTestCase):
    async def _insert_user(self, uid=1, lang="en"):
        await self._insert(
            Models.Users,
            id_user=uid,
            name="A",
            lastname=None,
            username="@a",
            positive_reviews=0,
            negative_reviews=0,
            date=None,
            lang_code=lang,
            currency="usd",
        )

    async def test_legacy_lang_normalized_on_read(self):
        await self._insert_user(lang="xx")  # legacy unsupported value in DB
        user = await DExecute.select_user_all_info(1)
        self.assertEqual(user.lang_code, "en")

    async def test_add_new_user_normalizes(self):
        await DExecute.add_new_user((1, "A", None, "@a", 0, 0, None, "xx", "usd"))
        user = await DExecute.select_user_all_info(1)
        self.assertEqual(user.lang_code, "en")

    async def test_update_language_refuses_unsupported(self):
        await self._insert_user(lang="ru")
        await DExecute.update_language_bot(1, "xx")
        self.assertEqual((await DExecute.select_user_all_info(1)).lang_code, "ru")
        await DExecute.update_language_bot(1, "en")
        self.assertEqual((await DExecute.select_user_all_info(1)).lang_code, "en")


class SetCommandsTests(unittest.IsolatedAsyncioTestCase):
    async def test_registers_per_language_and_default(self):
        dp = SimpleNamespace(bot=SimpleNamespace(set_my_commands=mock.AsyncMock()))
        await set_default_commands(dp, _messages.get("commands", {}))
        calls = dp.bot.set_my_commands.await_args_list
        languages = {call.kwargs.get("language_code") for call in calls}
        self.assertEqual(
            languages,
            {"ru", "en", "uk", "kk", "es", "uz", "az", "tr", "pt", "id", None},
        )
        descriptions = {
            call.kwargs.get("language_code"): call.args[0][0].description
            for call in calls
        }
        self.assertEqual(descriptions["en"], _messages["commands"]["en"]["start"])
        self.assertEqual(descriptions[None], _messages["commands"]["ru"]["start"])


if __name__ == "__main__":
    unittest.main()
