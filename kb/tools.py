"""给 agent 用的工具集。

一个工具 = 一段 JSON schema（给模型看）+ 一段执行代码（给程序跑）。
两种东西写在一起，改的时候不会只改到一半。

今晚只开放**只读**工具。写盘能力等到第 3 晚跟 ingest 一起接进来 ——
先让它学会查、再让它学会改，出问题时才分得清是检索的锅还是写入的锅。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from . import config, search
from .fs import Vault

MAX_TOOL_CHARS = 12000  # 单个工具返回值上限；v0 的页大多 <7k 字，4000 会把关键段落截掉（q10 badcase）
EXCERPT_MIN = 6000  # 超过这么多字的页，才值得用 focus 摘段


@dataclass
class ToolOutcome:
    name: str
    content: str


SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "search_pages",
            "description": "在知识库里按关键词检索页，返回页名、路径、相关性分数和一句摘要。找事实、找数字、不知道有没有这页时先用它。",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "中文或英文关键词，用空格分开多个词",
                    },
                    "k": {
                        "type": "integer",
                        "description": "返回几条，默认 6，最多 10",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_page",
            "description": "按路径读整页正文。只在 search_pages 给出候选、且需要细节时才调用。页很长时，只查一件事可传 focus 只摘相关段落。",
            "parameters": {
                "type": "object",
                "properties": {
                    "rel": {
                        "type": "string",
                        "description": "相对库根的路径，如 40-产出/简历素材库.md",
                    },
                    "focus": {
                        "type": "string",
                        "description": "可选。只查一件事时填关键词（如 lint / 收件箱 / 2,834），只摘含这些词的段落；要整页就别传",
                    },
                },
                "required": ["rel"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_pages",
            "description": "按 type / status 列出页。适合「有哪些项目」「哪些页还没验收」这类结构性问题。",
            "parameters": {
                "type": "object",
                "properties": {
                    "type": {
                        "type": "string",
                        "description": "如 项目 / 领域 / 产出 / 概念 / 实体",
                    },
                    "status": {
                        "type": "string",
                        "description": "如 待验收 / 已验收 / 草稿",
                    },
                },
            },
        },
    },
]


class ToolBox:
    def __init__(self, pages: list[search.Page], vault: Vault | None = None) -> None:
        self.pages = pages
        self.vault = vault or Vault()
        self.calls = 0

    # ---------- 给模型看的 ----------

    def schemas(self) -> list[dict]:
        return SCHEMAS

    # ---------- 给程序跑的 ----------

    def run(self, name: str, raw_args: str | dict) -> str:
        self.calls += 1
        args = raw_args if isinstance(raw_args, dict) else _safe_json(raw_args)
        handler = getattr(self, f"_tool_{name}", None)
        if handler is None:
            return f"没有这个工具：{name}"
        try:
            return _clip(handler(**args))
        except TypeError as exc:
            return f"参数不对：{exc}"
        except Exception as exc:  # noqa: BLE001 —— 工具层兜底，别让一次报错搞死整个 agent
            return f"工具执行失败：{type(exc).__name__}: {exc}"

    def _tool_search_pages(self, query: str, k: int = config.TOP_K) -> str:
        hits = search.search(self.pages, query, k=min(int(k), 10))
        if not hits:
            return "没有命中任何页。可以换个说法再搜，或者直接说库里没有。"
        lines = [f"命中 {len(hits)} 页（按相关性降序）："]
        for i, hit in enumerate(hits, 1):
            lines.append(
                f"{i}. {hit.page.title}　路径：{hit.page.rel}　"
                f"类型：{hit.page.ptype or '-'}　正文 {len(hit.page.body or '')} 字　分数：{hit.score}\n"
                f"   摘要：{hit.snippet}"
            )
        if any(len(h.page.body or "") > EXCERPT_MIN for h in hits):
            lines.append(
                "注：长页整页读很贵。只查一件事时给 read_page 传 focus=关键词，只摘相关段落。"
            )
        return "\n".join(lines)

    def _tool_read_page(self, rel: str, focus: str = "") -> str:
        try:
            text = self.vault.read(rel)
        except FileNotFoundError:
            return f"没有这一页：{rel}"
        head = f"# 路径：{rel}\n\n"
        if focus and len(text) > EXCERPT_MIN:
            excerpt = _focus_excerpt(text, focus)
            if excerpt:
                return head + excerpt
        return head + text

    def _tool_list_pages(
        self, type: str | None = None, status: str | None = None
    ) -> str:
        rows = self.pages
        if type:
            rows = [p for p in rows if p.ptype == type]
        if status:
            rows = [p for p in rows if p.status == status]
        if not rows:
            return "没有符合条件的页。"
        lines = [f"共 {len(rows)} 页："]
        for page in rows:
            lines.append(f"- {page.title}（{page.rel}）状态：{page.status or '-'}")
        return "\n".join(lines)


def _focus_excerpt(text: str, focus: str, budget: int = 5000) -> str:
    """长页按 focus 摘段：收含关键词的段落（带上它后面一段做上下文），按文档顺序拼，超预算就跳过。"""
    terms = [t.lower() for t in search.tokenize(str(focus)) if len(t) >= 2]
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text)]
    titles, title = [], ""
    for block in blocks:
        if block.startswith("#"):
            title = block
        titles.append(title)
    hits = {
        i
        for i, b in enumerate(blocks)
        if b and not b.startswith("#") and any(t in b.lower() for t in terms)
    }
    want = {j for i in hits for j in range(i, min(len(blocks), i + 2))}
    picked: list[str] = []
    used = 0
    for i in sorted(want):
        block = blocks[i]
        if not block:
            continue
        piece = (
            f"{titles[i]}\n\n{block}"
            if titles[i] and not block.startswith("#")
            else block
        )
        if used + len(piece) <= budget:
            picked.append(piece)
            used += len(piece)
    if not picked:
        return ""
    return (
        f"（整页 {len(text)} 字，按 focus「{focus}」摘了 {len(picked)} 段共 {used} 字；"
        f"没摘到的位置可能有用，对不上就再读一次不带 focus）\n\n" + "\n\n".join(picked)
    )


def _safe_json(raw: str) -> dict:
    text = (raw or "").strip() or "{}"
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def _clip(text: str) -> str:
    if len(text) <= MAX_TOOL_CHARS:
        return text
    return text[:MAX_TOOL_CHARS] + "\n……（内容过长已截断）"
