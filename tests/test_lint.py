"""kb.lint 的特征测试：链接抽取要忽略代码块/行内代码，体检要能跑通 demo 库。"""

import unittest
from pathlib import Path

from kb.fs import Vault
from kb.lint import Report, _links, run

DEMO = Path(__file__).resolve().parent.parent / "demo-vault"


class LinksTest(unittest.TestCase):
    def test_plain_wikilink(self) -> None:
        self.assertEqual(_links("见 [[项目页]]。"), ["项目页"])

    def test_alias_and_section(self) -> None:
        self.assertEqual(
            _links("[[项目页|别名]] 和 [[项目页#小节]]"), ["项目页", "项目页"]
        )

    def test_inline_code_ignored(self) -> None:
        self.assertEqual(_links("格式是 `[[不要算]]`"), [])

    def test_fenced_code_ignored(self) -> None:
        text = "```\n[[代码块里]]\n```\n真正的 [[链接]]"
        self.assertEqual(_links(text), ["链接"])

    def test_empty_brackets_ignored(self) -> None:
        self.assertEqual(_links("[[ ]]"), [])


class ReportTest(unittest.TestCase):
    def test_counts_and_ok(self) -> None:
        report = Report()
        report.add("orphan", "warn", "a.md", "孤岛")
        self.assertEqual(report.counts(), {"orphan": 1})
        self.assertTrue(report.ok)  # 只有 warn 不算坏
        report.add("deadlink", "error", "b.md", "死链")
        self.assertFalse(report.ok)
        self.assertEqual(report.counts(), {"orphan": 1, "deadlink": 1})


class DemoVaultTest(unittest.TestCase):
    def test_run_on_demo_vault(self) -> None:
        report = run(Vault(DEMO))
        self.assertGreater(report.pages, 0)
        self.assertIsInstance(report.counts(), dict)
        self.assertIn("orphan", report.counts())


if __name__ == "__main__":
    unittest.main()
