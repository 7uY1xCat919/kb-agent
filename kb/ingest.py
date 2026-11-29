"""ingest：一份原始资料进库（plan-then-execute）。

为什么是 plan-then-execute 而不是边想边写：
一次入库要动十几页，边写边错会留下**写了一半的库**。所以先让模型产出一份
完整的 JSON 计划，本地逐条校验（路径合法 / 不覆盖人写的页 / 不碰只读区），
全部通过才落盘。计划本身可打印、可 dry-run、可人工改。

三段落盘：
1. pages   —— 新建或更新 wiki 页
2. index   —— 往 [[索引]] 的某个分区里插几行
3. log     —— 往 [[操作日志]] 末尾追加一条
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date

from . import search
from .fs import Vault
from .llm import LLM, LLMError

INDEX_REL = "90-系统/索引.md"
LOG_REL = "90-系统/操作日志.md"
ALLOWED_PREFIXES = ("30-知识/", "40-产出/")
FORBIDDEN_PREFIXES = ("10-原始资料/", "90-系统/", "50-日志/", "00-收件箱/")

# 索引里的分区名（和 90-系统/索引.md 里的标题对不上时按别名找）
INDEX_SECTIONS = ["实体", "概念", "对比", "综述", "开放问题", "来源摘要", "产出"]
SECTION_ALIASES = {
    "来源": "来源摘要",
    "来源摘要": "来源摘要",
    "问题": "开放问题",
    "开放问题": "开放问题",
    "产出": "产出",
    "实体": "实体",
    "概念": "概念",
    "对比": "对比",
    "综述": "综述",
}

PLANNER_PROMPT = """你在维护一个个人知识库（Obsidian + markdown）。现在要把一份原始资料"入库"。

入库规矩（照抄知识库的规范）：
1. **来源页**：`30-知识/来源/` 下建一页，写清这份资料讲什么、关键点、可信度。一页。
2. **实体/概念页**：只有当资料里出现了**值得长期维护**的实体（公司、产品、人、组织）或概念（方法、术语、模型）时才建。宁少勿多。已经在库里的概念不要重复建，改成在计划里说明"更新已有页"。
   **每一页正文必须写满 300 字以上**。写不到 300 字的，不要单独建页，把内容并进来源页——被砍掉的是浪费时间。
3. **frontmatter 必填**：type / status（一律"待验收"）/ author（一律 ai）/ created / updated / confidence（高/中/低）/ tags / sources（指向来源页的 [[标题]]）。
4. **不要编造**：资料里没有的数字、结论、人名一个都不许写。资料没说的就写"资料未提及"。
5. **来源页正文用中文**，结构参考：一句话 / 关键点 / 对我的意义 / 原文在哪。

现在给你：
- 这份资料的正文
- 库里已有的页面清单（标题｜类型），你可以用 [[标题]] 引用它们

请只输出一个 JSON 对象，不要任何解释文字：

{
  "source_page": {
    "rel": "30-知识/来源/<文件名>.md",
    "title": "<页标题>",
    "body": "<markdown 正文，不含 frontmatter>"
  },
  "wiki_pages": [
    {
      "rel": "30-知识/实体/或 30-知识/概念/<文件名>.md",
      "title": "<页标题>",
      "type": "实体|概念|对比|综述|问题",
      "confidence": "高|中|低",
      "body": "<markdown 正文>",
      "reason": "<为什么建这一页，一句话>"
    }
  ],
  "index_entries": [
    {"section": "来源摘要", "line": "- [[页名]] —— 一句摘要"}
  ],
  "log_lines": ["- 入库后一句话说明，可以多条"]
}

`index_entries[].section` 只能取这几个值之一：实体 / 概念 / 对比 / 综述 / 开放问题 / 来源摘要 / 产出。
（来源页一律进「来源摘要」，实体进「实体」，概念进「概念」。）
"""


@dataclass
class PlannedPage:
    rel: str
    title: str
    body: str
    ptype: str = ""
    confidence: str = ""
    reason: str = ""


@dataclass
class IngestPlan:
    source: PlannedPage
    pages: list[PlannedPage] = field(default_factory=list)
    index_entries: list[dict] = field(default_factory=list)
    log_lines: list[str] = field(default_factory=list)


# ---------------------------------------------------------------- 计划


def _existing_brief(pages: list[search.Page], limit: int = 200) -> str:
    rows = [f"- {p.title}｜{p.ptype or '无类型'}" for p in pages]
    return "\n".join(rows[:limit])


def _strip_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text
        text = text.rsplit("```", 1)[0]
    return text


def make_plan(llm: LLM, vault: Vault, source_rel: str) -> IngestPlan:
    raw = vault.read(source_rel)
    pages = search.load_pages(vault)
    user = (
        f"## 资料路径\n{source_rel}\n\n"
        f"## 资料正文\n{raw}\n\n"
        f"## 库里已有页面\n{_existing_brief(pages)}"
    )
    reply = llm.chat(
        [
            {"role": "system", "content": PLANNER_PROMPT},
            {"role": "user", "content": user},
        ],
        temperature=0.1,
        max_tokens=4000,
        json_mode=True,
    )
    try:
        data = json.loads(_strip_fence(reply.content))
    except json.JSONDecodeError as exc:
        raise LLMError(f"入库计划不是合法 JSON：{reply.content[:300]}") from exc

    src = data.get("source_page") or {}
    plan = IngestPlan(
        source=PlannedPage(
            rel=str(src.get("rel") or "").strip(),
            title=str(src.get("title") or "").strip(),
            body=str(src.get("body") or "").strip(),
            ptype="来源",
            confidence=str(src.get("confidence") or "中"),
        ),
        index_entries=[
            e for e in (data.get("index_entries") or []) if isinstance(e, dict)
        ],
        log_lines=[str(x) for x in (data.get("log_lines") or [])],
    )
    for item in data.get("wiki_pages") or []:
        if not isinstance(item, dict):
            continue
        plan.pages.append(
            PlannedPage(
                rel=str(item.get("rel") or "").strip(),
                title=str(item.get("title") or "").strip(),
                body=str(item.get("body") or "").strip(),
                ptype=str(item.get("type") or "").strip(),
                confidence=str(item.get("confidence") or "中").strip(),
                reason=str(item.get("reason") or "").strip(),
            )
        )
    return plan


# ---------------------------------------------------------------- 校验


def prune_plan(plan: IngestPlan, *, min_body: int = 250) -> list[str]:
    """先砍一遍再校验：太薄的页不值得单独存在，空链接的索引行一律丢掉。

    这是「靠工程不靠提示词」的一半——提示词说了"宁少勿多"，但模型还是会
    给 qmd / Dataview 这种 150 字的工具壳建页。所以这里硬砍。
    """
    notes: list[str] = []
    kept: list[PlannedPage] = []
    for page in plan.pages:
        if len(page.body.strip()) < min_body:
            notes.append(
                f"丢掉太薄的一页：{page.rel}（正文 {len(page.body)} 字符 < {min_body}）"
            )
            continue
        kept.append(page)
    dropped = {p.title for p in plan.pages if p not in kept}
    plan.pages = kept

    good: list[dict] = []
    for entry in plan.index_entries:
        line = str(entry.get("line") or "")
        if re.search(r"\[\[\s*\]\]", line):
            notes.append(f"丢掉空链接的索引行：{line}")
            continue
        if any(f"[[{title}]]" in line for title in dropped):
            notes.append(f"丢掉指向已砍页面的索引行：{line}")
            continue
        good.append(entry)
    plan.index_entries = good
    return notes


def validate(plan: IngestPlan, vault: Vault) -> list[str]:
    """本地硬校验。任何一条不过，整份计划都不执行。"""
    issues: list[str] = []
    targets = [plan.source, *plan.pages]
    seen: set[str] = set()

    for page in targets:
        rel = page.rel.replace("\\", "/").lstrip("/")
        if not rel:
            issues.append("有一页没给路径")
            continue
        if not rel.endswith(".md"):
            issues.append(f"不是 .md：{rel}")
        if ".." in rel or rel.startswith("/"):
            issues.append(f"路径非法：{rel}")
        if rel.startswith(FORBIDDEN_PREFIXES):
            issues.append(f"不许写这个目录：{rel}")
        elif not rel.startswith(ALLOWED_PREFIXES):
            issues.append(f"只能写 30-知识/ 或 40-产出/：{rel}")
        if rel in seen:
            issues.append(f"同一份计划里重复写同一页：{rel}")
        seen.add(rel)
        if not page.title:
            issues.append(f"缺标题：{rel}")
        if not page.body:
            issues.append(f"正文为空：{rel}")
        if vault.is_readonly(rel):
            issues.append(f"只读区：{rel}")
        if "[[索引]]" in page.body and page.ptype != "来源":
            pass  # 允许引用，不拦

        # 不覆盖人写的页
        try:
            old = vault.read(rel)
        except OSError:
            old = ""
        if old and re.search(r"^author:\s*human\s*$", old, re.MULTILINE):
            issues.append(f"这页是 author: human，模型不许覆盖：{rel}")

    if not plan.index_entries:
        issues.append("计划里没有索引条目（入库必须更新索引）")
    return issues


# ---------------------------------------------------------------- 渲染正文


def _frontmatter(page: PlannedPage, today: str, source_title: str) -> str:
    tags = ["来源"] if page.ptype == "来源" else [page.ptype] if page.ptype else []
    tag_block = "\n".join(f"  - {t}" for t in tags) if tags else ""
    lines = [
        "---",
        f"type: {page.ptype or '概念'}",
        "status: 待验收",
        "author: ai",
        f"created: {today}",
        f"updated: {today}",
        f"confidence: {page.confidence or '中'}",
    ]
    if tag_block:
        lines.append("tags:")
        lines.append(tag_block)
    if page.ptype != "来源":
        lines.append("sources:")
        lines.append(f'  - "[[{source_title}]]"')
    lines.append("---")
    lines.append("")
    body = page.body
    if not body.lstrip().startswith("#"):
        body = f"# {page.title}\n\n{body}"
    return "\n".join(lines) + "\n" + body.rstrip() + "\n"


def _norm_head(line: str) -> str:
    return line.lstrip("#").strip().rstrip("：:")


def _insert_index(text: str, section: str, line: str) -> str:
    """把一行插进索引里对应分区的末尾。找不到该分区就原样返回。"""
    target = SECTION_ALIASES.get(section.strip(), section.strip())
    lines = text.splitlines()
    start = None
    for i, raw in enumerate(lines):
        if raw.lstrip().startswith("#") and _norm_head(raw) == target:
            start = i
            break
    if start is None:
        for i, raw in enumerate(lines):
            if raw.lstrip().startswith("#") and _norm_head(raw).startswith(target):
                start = i
                break
    if start is None:
        return text
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if lines[j].lstrip().startswith("#"):
            end = j
            break
    insert_at = end
    while insert_at > start + 1 and not lines[insert_at - 1].strip():
        insert_at -= 1
    if lines[insert_at - 1].strip() == line.strip():
        return text  # 已经有这一行，别重复插
    lines.insert(insert_at, line)
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- 落盘


@dataclass
class ApplyResult:
    lines: list[str] = field(default_factory=list)
    written: int = 0


def apply_plan(
    plan: IngestPlan,
    vault: Vault,
    source_rel: str,
    *,
    dry_run: bool = True,
) -> ApplyResult:
    today = date.today().isoformat()
    result = ApplyResult()
    targets = [(plan.source, "来源页"), *[(p, p.ptype or "知识页") for p in plan.pages]]

    for page, label in targets:
        text = _frontmatter(page, today, plan.source.title)
        result.lines.append(
            f"  {label}　{vault.write(page.rel, text, dry_run=dry_run)}"
        )
        result.written += 1

    # 索引
    index_text = vault.read(INDEX_REL)
    before = index_text
    for entry in plan.index_entries:
        section = str(entry.get("section") or "").strip()
        line = str(entry.get("line") or "").strip()
        if section and line:
            index_text = _insert_index(index_text, section, line)
    if index_text != before:
        result.lines.append(
            f"  索引　{vault.write(INDEX_REL, index_text, dry_run=dry_run)}"
        )
    else:
        result.lines.append("  索引　（没有找到对应分区，跳过）")

    # 操作日志
    log_text = vault.read(LOG_REL).rstrip() + "\n"
    header = f"## [{today}] 入库 | {plan.source.title}"
    bullets = plan.log_lines or ["（模型没给说明）"]
    block = "\n".join(
        [
            header,
            "",
            f"- 原始资料：`{source_rel}`",
            *[f"- {b.lstrip('- ')}" for b in bullets],
            "",
        ]
    )
    new_log = log_text + "\n" + block
    result.lines.append(f"  日志　{vault.write(LOG_REL, new_log, dry_run=dry_run)}")
    return result


def preview(plan: IngestPlan, vault: Vault) -> str:
    rows = [
        f"来源页：{plan.source.rel}（{plan.source.title}）",
        f"　正文 {len(plan.source.body)} 字符",
    ]
    for page in plan.pages:
        exists = ""
        try:
            vault.read(page.rel)
            exists = "，**将覆盖已有页**"
        except OSError:
            exists = "，新建"
        rows.append(f"{page.ptype or '知识页'}：{page.rel}（{page.title}）{exists}")
        rows.append(f"　理由：{page.reason or '（未给）'}　正文 {len(page.body)} 字符")
    rows.append(f"索引条目 {len(plan.index_entries)} 行：")
    for entry in plan.index_entries:
        rows.append(f"　[{entry.get('section')}] {entry.get('line')}")
    rows.append(f"日志 {len(plan.log_lines)} 行")
    return "\n".join(rows)
