"""kb.fs 的路径边界：库根之外的读写一律拒绝（回归：曾用前缀比较被兄弟目录骗过）。"""

import tempfile
import unittest
from pathlib import Path

from kb.fs import Vault


class VaultPathTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        base = Path(self._tmp.name)
        self.root = base / "vault"
        self.root.mkdir()
        (self.root / "ok.md").write_text("# ok\n", encoding="utf-8")
        # 兄弟目录的前缀和库根相同：<root>/vault-evil
        evil = base / "vault-evil"
        evil.mkdir()
        (evil / "secret.md").write_text("SECRET\n", encoding="utf-8")
        self.vault = Vault(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_read_inside_root(self) -> None:
        self.assertIn("ok", self.vault.read("ok.md"))

    def test_sibling_prefix_escape_blocked(self) -> None:
        with self.assertRaises(ValueError):
            self.vault.read("../vault-evil/secret.md")

    def test_absolute_escape_blocked(self) -> None:
        with self.assertRaises(ValueError):
            self.vault.read("../../../../Windows/win.ini")

    def test_missing_page_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            self.vault.read("nope.md")

    def test_write_readonly_dir_refused(self) -> None:
        with self.assertRaises(PermissionError):
            self.vault.write("10-原始资料/x.md", "hi", dry_run=False)

    def test_write_outside_root_refused(self) -> None:
        with self.assertRaises(ValueError):
            self.vault.write("../vault-evil/new.md", "hi", dry_run=False)


if __name__ == "__main__":
    unittest.main()
