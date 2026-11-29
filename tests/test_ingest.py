"""kb.ingest 的计划校验：写入范围、覆盖保护、索引要求（纯函数，不调模型）。"""

import tempfile
import unittest
from pathlib import Path

from kb.fs import Vault
from kb.ingest import IngestPlan, PlannedPage, validate


def _plan(**over: object) -> IngestPlan:
    page = PlannedPage(
        rel="30-知识/来源/测试来源.md",
        title="测试来源",
        body="正文",
        ptype="来源",
        confidence="中",
    )
    kid = PlannedPage(rel="30-知识/概念/测试概念.md", title="测试概念", body="正文")
    plan = IngestPlan(
        source=page,
        pages=[kid],
        index_entries=[{"section": "来源摘要", "line": "- [[测试来源]] 一句摘要"}],
    )
    for k, v in over.items():
        setattr(plan, k, v)
    return plan


class ValidateTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        (self.root / "30-知识" / "概念").mkdir(parents=True)
        self.vault = Vault(self.root)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_ok_plan_has_no_issues(self) -> None:
        self.assertEqual(validate(_plan(), self.vault), [])

    def test_forbidden_prefix(self) -> None:
        plan = _plan(source=PlannedPage(rel="10-原始资料/x.md", title="x", body="b"))
        issues = validate(plan, self.vault)
        self.assertTrue(any("不许写" in i for i in issues), issues)

    def test_40output_allowed(self) -> None:
        plan = _plan(source=PlannedPage(rel="40-产出/x.md", title="x", body="b"))
        self.assertEqual(validate(plan, self.vault), [])

    def test_outside_allowed_prefix(self) -> None:
        plan = _plan(source=PlannedPage(rel="00-收件箱/x.md", title="x", body="b"))
        issues = validate(plan, self.vault)
        self.assertTrue(any("只能写" in i or "不许写" in i for i in issues), issues)

    def test_traversal_rejected(self) -> None:
        plan = _plan(pages=[PlannedPage(rel="30-知识/../x.md", title="x", body="b")])
        issues = validate(plan, self.vault)
        self.assertTrue(any("路径非法" in i for i in issues), issues)

    def test_missing_index_entries(self) -> None:
        plan = _plan(index_entries=[])
        issues = validate(plan, self.vault)
        self.assertTrue(any("没有索引条目" in i for i in issues), issues)

    def test_duplicate_targets(self) -> None:
        dup = PlannedPage(rel="30-知识/概念/测试概念.md", title="重复", body="b")
        issues = validate(_plan(pages=[dup, dup]), self.vault)
        self.assertTrue(any("重复" in i for i in issues), issues)

    def test_empty_body(self) -> None:
        plan = _plan(pages=[PlannedPage(rel="30-知识/概念/空.md", title="空", body="")])
        issues = validate(plan, self.vault)
        self.assertTrue(any("正文为空" in i for i in issues), issues)

    def test_human_page_not_overwritten(self) -> None:
        target = self.root / "30-知识" / "概念" / "有人写的.md"
        target.write_text("---\nauthor: human\n---\n正文\n", encoding="utf-8")
        plan = _plan(
            pages=[PlannedPage(rel="30-知识/概念/有人写的.md", title="t", body="b")]
        )
        issues = validate(plan, self.vault)
        self.assertTrue(any("author: human" in i for i in issues), issues)


if __name__ == "__main__":
    unittest.main()
