"""体检（lint）：只读地找出库里「结构上已经坏了」的地方。

为什么需要：AI 每次 ingest 会同时改十几页，人手看不过来。真正让知识库慢性死亡的
不是内容错，而是**结构烂掉**——链接指向不存在的页、页没进索引、索引里挂着死链、
人写的页被覆盖、旧的「待验收」永远没人点头。这些都不会报错，只会慢慢让库不可信。

设计原则：
1. **只读**。lint 不修任何东西，修是另一个动作（而且必须人看过）。
2. **能给出定位**。每条问题都带相对路径，人能直接跳过去。
3. **可解释**。九项检查一一对应 `90-系统/规范.md` C 节的九项，面试时能讲清每一项为什么存在。

用法：
    kb lint              # 全量
    kb lint --days 7     # 「待验收」超过 7 天就算超期
    kb lint --json       # 给别的程序吃
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date

from . import search
from .fs import Vault

# ---------------------------------------------------------------- 常量

LEGAL_TYPES = {
    "项目",
    "领域",
    "实体",
    "概念",
    "对比",
    "综述",
    "问题",
    "来源",
    "产出",
    "决策",
    "日志",
    "系统",
    "账目",
}
LEGAL_STATUS = {"草稿", "待验收", "已验收", "已过期", "休眠", "已完成", "已砍掉"}

# 需要登记进索引的目录（原始资料只读、日志不登记、系统页自己就是索引）
INDEXED_DIRS = ("20-事务/", "30-知识/", "40-产出/")

# 这些页不要求被别的页链接，也不要求进索引
SKIP_ORPHAN = {"首页.md", "索引.md", "欢迎.md"}
SKIP_PREFIX = ("90-系统/", "10-原始资料/")

# 模板与欢迎页是示范文本，里面的 [[]] 不是真链接；整页跳过
SKIP_PAGE_PREFIX = ("90-系统/模板/",)
SKIP_PAGE_EXACT = {"欢迎.md"}

# 日志类是只追加的历史，里面的坏链是「当时的痕迹」，只提示不报错
HISTORY_PREFIX = ("50-日志/", "90-系统/操作日志.md")

# 检查 type 时必须有 sources 的类型
NEED_SOURCE_TYPES = {"概念", "综述", "对比", "来源"}

LINK_RE = re.compile(r"\[\[([^\[\]]+?)\]\]")
FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
# Markdown 行内代码：允许 `` `` 包 ` ` 这种反引号数量不等的写法，靠反向引用配平
CODE_SPAN_RE = re.compile(r"(`+)(?:(?!\1).)+?\1", re.DOTALL)

LEVEL_ERROR = "error"
LEVEL_WARN = "warn"
LEVEL_INFO = "info"


@dataclass
class Issue:
    code: str
    level: str
    rel: str
    message: str
    hint: str = ""


@dataclass
class Report:
    issues: list[Issue] = field(default_factory=list)
    pages: int = 0
    links: int = 0

    def add(self, *args, **kwargs) -> None:
        self.issues.append(Issue(*args, **kwargs))

    def by_level(self, level: str) -> list[Issue]:
        return [i for i in self.issues if i.level == level]

    @property
    def ok(self) -> bool:
        return not self.by_level(LEVEL_ERROR)

    def counts(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for issue in self.issues:
            out[issue.code] = out.get(issue.code, 0) + 1
        return dict(sorted(out.items(), key=lambda kv: -kv[1]))


# ---------------------------------------------------------------- 小工具


def _links(text: str) -> list[str]:
    """抽 `[[页名]]` / `[[页名|别名]]` / `[[页名#小节]]` 里的页名。

    先去掉代码块与行内代码——文档里写「格式是 ``[[页名]]``」这种示范不该算真链接。
    """
    clean = FENCE_RE.sub("", text)
    clean = CODE_SPAN_RE.sub("", clean)
    names: list[str] = []
    for raw in LINK_RE.findall(clean):
        name = raw.split("|", 1)[0].split("#", 1)[0].strip()
        if name:
            names.append(name)
    return names


def _basename(rel: str) -> str:
    return rel.rsplit("/", 1)[-1][:-3]


def _days_since(value: str) -> int | None:
    m = DATE_RE.search(value or "")
    if not m:
        return None
    try:
        then = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    return (date.today() - then).days


def _skipped(rel: str) -> bool:
    return rel.startswith(SKIP_PREFIX) or rel.rsplit("/", 1)[-1] in SKIP_ORPHAN


# ---------------------------------------------------------------- 主流程


def run(vault: Vault | None = None, *, stale_days: int = 14) -> Report:
    vault = vault or Vault()
    pages = search.load_pages(vault)
    report = Report(pages=len(pages))

    by_name: dict[str, list[search.Page]] = {}
    for page in pages:
        # Obsidian 的 [[X]] 按**文件名**解析，不是按 h1 标题——这里必须一致
        for key in {_basename(page.rel), page.rel[:-3]}:
            by_name.setdefault(key, []).append(page)

    # 索引页是「登记」的唯一来源
    index_page = next((p for p in pages if p.rel == "90-系统/索引.md"), None)
    index_links = set(_links(index_page.body)) if index_page else set()

    # 文件名重复（[[X]] 靠文件名解析，重名会让链接指向不确定）
    # 例外：`10-原始资料/X` 与 `30-知识/来源/X` 同名是规范要求的配对（原文 + 它的摘要页）
    dup_names: dict[str, list[str]] = {}
    for page in pages:
        dup_names.setdefault(_basename(page.rel), []).append(page.rel)
    cleaned: dict[str, list[str]] = {}
    for name, rels in dup_names.items():
        if len(rels) < 2:
            continue
        has_raw = [r for r in rels if r.startswith("10-原始资料/")]
        has_sum = [r for r in rels if r.startswith("30-知识/来源/")]
        if has_raw and has_sum and len(rels) == 2:
            continue  # 原文 + 摘要页，成对出现是设计如此
        cleaned[name] = sorted(rels)
    dup_names = cleaned

    inbound: dict[str, int] = {p.rel: 0 for p in pages}
    broken: dict[str, list[str]] = {}
    link_total = 0
    for page in pages:
        if page.rel.startswith(SKIP_PAGE_PREFIX) or page.rel in SKIP_PAGE_EXACT:
            continue
        for name in _links(page.body):
            link_total += 1
            targets = by_name.get(name, [])
            if not targets:
                broken.setdefault(name, []).append(page.rel)
                continue
            for target in targets:
                if target.rel != page.rel:
                    inbound[target.rel] = inbound.get(target.rel, 0) + 1
    report.links = link_total

    # 悬空链接按「目标」聚合：一次改名会牵动十几页，逐条列没人看得下去
    for name, sources in sorted(broken.items(), key=lambda kv: -len(kv[1])):
        sample = "、".join(sources[:3]) + ("…" if len(sources) > 3 else "")
        # 只追加的日志里出现已删页，是历史痕迹，不是坏账
        level = (
            LEVEL_INFO
            if all(s.startswith(HISTORY_PREFIX) for s in sources)
            else LEVEL_ERROR
        )
        report.add(
            "broken_link",
            level,
            sources[0],
            f"[[{name}]] 指向不存在的页，被 {len(sources)} 页引用",
            f"改过名或还没建；引用它的：{sample}",
        )

    # 索引里挂的死链
    if index_page:
        index_body_names = set(by_name)
        for name in sorted(index_links - index_body_names):
            report.add(
                "index_dead",
                LEVEL_ERROR,
                index_page.rel,
                f"索引登记了 [[{name}]]，但这一页不存在",
                "页被删/改名了，索引没跟上",
            )

    for page in pages:
        # 模板与欢迎页是示范文本，不是真内容，整页跳过
        if page.rel.startswith(SKIP_PAGE_PREFIX) or page.rel in SKIP_PAGE_EXACT:
            continue

        # 1. frontmatter 合法性
        if not page.front:
            report.add(
                "bad_front",
                LEVEL_ERROR,
                page.rel,
                "没有 frontmatter",
                "按 规范 §3.1 补 type/status/author",
            )
        else:
            if not page.ptype:
                report.add("bad_front", LEVEL_ERROR, page.rel, "frontmatter 缺 type")
            elif page.ptype not in LEGAL_TYPES:
                report.add(
                    "bad_front",
                    LEVEL_ERROR,
                    page.rel,
                    f"type「{page.ptype}」不在枚举里",
                    "见 规范 §3.1 的十二个取值",
                )
            if page.status and page.status not in LEGAL_STATUS:
                report.add(
                    "bad_status",
                    LEVEL_WARN,
                    page.rel,
                    f"status「{page.status}」不在枚举里",
                    "八种状态里挑一个",
                )

        # 2. 同名页（按文件名判断，因为 [[X]] 靠文件名解析）
        dup = dup_names.get(_basename(page.rel))
        if dup and page.rel == dup[0]:
            report.add(
                "dup_name",
                LEVEL_WARN,
                page.rel,
                f"文件名「{_basename(page.rel)}」在 {len(dup)} 个目录里重复",
                "[[页名]] 会指到哪一页不确定： " + "、".join(dup),
            )

        if _skipped(page.rel):
            continue

        # 3. 孤儿页
        if inbound.get(page.rel, 0) == 0:
            report.add(
                "orphan",
                LEVEL_WARN,
                page.rel,
                "没有任何页链接到它",
                "孤岛页 = 以后不会再被打开",
            )

        # 4. 没登记进索引（索引里的链接同样按文件名写）
        in_index = _basename(page.rel) in index_links or page.rel[:-3] in index_links
        if page.rel.startswith(INDEXED_DIRS) and not in_index:
            report.add(
                "not_in_index",
                LEVEL_WARN,
                page.rel,
                "没登记进 90-系统/索引.md",
                "等于搜不到、想不起来",
            )

        # 5. 待验收超期
        if page.status == "待验收":
            days = _days_since(
                page.front.get("updated") or page.front.get("created", "")
            )
            if days is not None and days >= stale_days:
                report.add(
                    "stale_pending",
                    LEVEL_WARN,
                    page.rel,
                    f"待验收已 {days} 天",
                    "要么点头改成 已验收，要么说明为什么不验收",
                )

        # 6. 正文过薄
        body = page.body.strip()
        if page.ptype != "日志" and len(body) < 120:
            report.add(
                "thin_page",
                LEVEL_INFO,
                page.rel,
                f"正文只有 {len(body)} 字",
                "薄页多半是占位，宁可先不建",
            )

        # 7. 该有出处的没有
        if page.ptype in NEED_SOURCE_TYPES and not page.front.get("sources"):
            report.add(
                "no_source",
                LEVEL_WARN,
                page.rel,
                f"{page.ptype}页没有 sources",
                "结论要有来源，否则和编造分不开",
            )

    return report


def render(report: Report) -> str:
    """给人看的纯文本报告（CLI 自己负责上色）。"""
    lines = [
        (
            f"体检完成：{report.pages} 页 · {report.links} 条链接 · "
            f"{len(report.by_level(LEVEL_ERROR))} 个必须修 · {len(report.by_level(LEVEL_WARN))} 个建议修"
        ),
    ]
    if not report.issues:
        lines.append("没有发现问题。")
        return "\n".join(lines)
    for level, title in (
        (LEVEL_ERROR, "必须修"),
        (LEVEL_WARN, "建议修"),
        (LEVEL_INFO, "参考"),
    ):
        items = report.by_level(level)
        if not items:
            continue
        lines.append("")
        lines.append(f"— {title}（{len(items)}）—")
        for issue in items:
            lines.append(f"  [{issue.code}] {issue.rel}")
            lines.append(
                f"      {issue.message}" + (f" —— {issue.hint}" if issue.hint else "")
            )
    lines.append("")
    lines.append(
        "按类型：" + " · ".join(f"{k} {v}" for k, v in report.counts().items())
    )
    return "\n".join(lines)


def to_json(report: Report) -> str:
    return json.dumps(
        {
            "pages": report.pages,
            "links": report.links,
            "ok": report.ok,
            "counts": report.counts(),
            "issues": [
                {
                    "code": i.code,
                    "level": i.level,
                    "rel": i.rel,
                    "message": i.message,
                    "hint": i.hint,
                }
                for i in report.issues
            ],
        },
        ensure_ascii=False,
        indent=2,
    )


__all__ = [
    "LEVEL_ERROR",
    "LEVEL_INFO",
    "LEVEL_WARN",
    "Issue",
    "Report",
    "render",
    "run",
    "to_json",
]
