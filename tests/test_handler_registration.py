"""Handler registration guard.

Registration in this bot is an import side effect: src/handlers/__init__.py
imports every handler module. Forgetting to add a new module there makes
its handlers silently dead — this test fails instead.
"""

import ast
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("BOT_TOKEN", "123456:" + "A" * 35)
os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://u:p@localhost/db")

ROOT = Path(__file__).resolve().parents[1]


class HandlerRegistrationTests(unittest.TestCase):
    def _handler_files(self):
        files = set()
        for sub in ("user", "CRUD"):
            for f in (ROOT / "src" / "handlers" / sub).glob("*.py"):
                if f.name != "__init__.py":
                    files.add(f.stem)
        return files

    def _registered_names(self):
        init_path = ROOT / "src" / "handlers" / "__init__.py"
        tree = ast.parse(init_path.read_text())
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 1:
                for alias in node.names:
                    names.add(alias.asname or alias.name)
        return names

    def test_every_handler_module_is_registered(self):
        files = self._handler_files()
        registered = self._registered_names()
        missing = sorted(files - registered)
        self.assertEqual(
            missing,
            [],
            f"handler modules not imported by src/handlers/__init__.py: {missing}",
        )

    def test_handlers_actually_register_on_router(self):
        import src.handlers  # noqa: F401  (registration side effect)
        from loader import router

        callbacks = len(router.callback_query.handlers)
        messages = len(router.message.handlers)
        self.assertGreaterEqual(callbacks, 70)
        self.assertGreaterEqual(callbacks + messages, 90)


if __name__ == "__main__":
    unittest.main()
