"""kb.web 的页面缓存：库里加页/改页后不用重启服务也能看到新内容。"""

import tempfile
import time
import unittest
from pathlib import Path

from kb.web import main


class PagesCacheTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self._write("a.md", "正文 A")
        self._old_dir = main.config.VAULT_DIR
        main.config.VAULT_DIR = self.root
        main._pages = None
        main._vault_sig = (-1, -1)

    def tearDown(self) -> None:
        main.config.VAULT_DIR = self._old_dir
        main._pages = None
        main._vault_sig = (-1, -1)
        self._tmp.cleanup()

    def _write(self, name: str, body: str) -> None:
        (self.root / name).write_text(
            f"---\ntype: 概念\n---\n\n# {name}\n\n{body}\n", encoding="utf-8"
        )

    def _body(self, rel: str) -> str:
        return next(p for p in main.pages() if p.rel == rel).body

    def test_new_page_visible_without_restart(self) -> None:
        self.assertEqual(len(main.pages()), 1)
        self._write("b.md", "正文 B")
        self.assertEqual(len(main.pages()), 2)

    def test_edited_page_visible_without_restart(self) -> None:
        self.assertIn("正文 A", self._body("a.md"))
        time.sleep(0.02)  # 保证 mtime 变化
        self._write("a.md", "正文 A 改过")
        self.assertIn("正文 A 改过", self._body("a.md"))


if __name__ == "__main__":
    unittest.main()
