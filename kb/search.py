"""检索层：关键词打分，不引向量库。

为什么不上向量库（面试会被问）：库只有几百页，每页都有 frontmatter 结构，
关键词命中 + 字段加权在这个量级已经够用；向量索引带来的提升抵不过一个
100MB 级依赖和冷启动开销。等库到几千页、且出现「换个说法就搜不到」的
真实 badcase，再换 embedding——**先有 badcase 再换技术**。

打分规则（可解释，便于调）：
    标题命中        × 3
    tags / type 命中 × 2
    正文命中次数     × 1，按页长归一
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import jieba

from .fs import Vault

jieba.setLogLevel(60)  # 关掉 jieba 的加载日志

_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


@dataclass
class Page:
    rel: str
    title: str
    front: dict[str, str] = field(default_factory=dict)
    tags: list[str] = field(default_factory=list)
    body: str = ""

    @property
    def ptype(self) -> str:
        return self.front.get("type", "")

    @property
    def status(self) -> str:
        return self.front.get("status", "")


@dataclass
class Hit:
    page: Page
    score: float
    snippet: str


def parse_frontmatter(text: str) -> tuple[dict[str, str], list[str], str]:
    """解析 Obsidian frontmatter。只支持 `key: value` 与 `- item` 列表，够用。"""
    if not text.startswith("---"):
        return {}, [], text
    lines = text.splitlines()
    front: dict[str, str] = {}
    tags: list[str] = []
    end = 0
    current_key = ""
    for i, line in enumerate(lines[1:], start=1):
        if line.strip() == "---":
            end = i
            break
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("- "):
            item = stripped[2:].strip()
            if current_key == "tags":
                tags.append(item)
            elif current_key:
                # 列表型字段（sources 等）也收进来，用逗号拼成字符串——
                # 只收 tags 会让 lint 误判「来源页没有 sources」
                prev = front.get(current_key, "")
                front[current_key] = f"{prev},{item}" if prev else item
            continue
        if ":" in stripped:
            key, _, value = stripped.partition(":")
            key = key.strip()
            value = value.strip()
            current_key = key
            if value:
                front[key] = value
            else:
                front.setdefault(key, "")
    return front, tags, "\n".join(lines[end + 1 :])


def load_pages(vault: Vault) -> list[Page]:
    pages: list[Page] = []
    for rel in vault.iter_pages():
        try:
            text = vault.read(rel)
        except (OSError, UnicodeDecodeError):
            continue
        front, tags, body = parse_frontmatter(text)
        title = rel.rsplit("/", 1)[-1][:-3]
        h1 = re.search(r"^#\s+(.+)$", body, re.MULTILINE)
        if h1:
            title = h1.group(1).strip()
        pages.append(Page(rel=rel, title=title, front=front, tags=tags, body=body))
    return pages


def tokenize(text: str) -> list[str]:
    """英文按词切、中文走 jieba，统一小写。"""
    text = text.lower()
    tokens = _WORD_RE.findall(text)
    if _CJK_RE.search(text):
        tokens += [w for w in jieba.cut(text) if _CJK_RE.search(w)]
    return [t for t in tokens if len(t) > 1 or _CJK_RE.match(t)]


def _snippet(body: str, terms: list[str], width: int = 90) -> str:
    flat = re.sub(r"\s+", " ", body)
    for term in terms:
        idx = flat.lower().find(term.lower())
        if idx >= 0:
            start = max(0, idx - width // 3)
            return flat[start : start + width].strip()
    return flat[:width].strip()


def search(pages: list[Page], query: str, k: int = 6) -> list[Hit]:
    terms = tokenize(query)
    if not terms:
        return []
    scored: list[Hit] = []
    for page in pages:
        title = page.title.lower()
        tagline = " ".join(page.tags + [page.ptype, page.status]).lower()
        body = page.body.lower()
        title_hits = sum(1 for t in terms if t in title)
        tag_hits = sum(1 for t in terms if t in tagline)
        body_hits = sum(body.count(t) for t in terms)
        if not (title_hits or tag_hits or body_hits):
            continue
        length_norm = 1.0 + len(body) / 3000.0  # 长页别靠堆字数赢
        score = (title_hits * 3.0 + tag_hits * 2.0 + body_hits * 1.0) / length_norm
        if score <= 0:
            continue
        scored.append(
            Hit(page=page, score=round(score, 2), snippet=_snippet(page.body, terms))
        )
    scored.sort(key=lambda h: h.score, reverse=True)
    return scored[:k]
