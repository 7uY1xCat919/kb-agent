"""跨页矛盾检测：lint 里唯一一项「静态规则查不出来」的检查。

为什么单独一个模块：
- `lint.py` 是纯本地的（不联网、秒回、可进 CI）；这一项要调模型、花 token、会慢。
- 所以要显式开关（`kb lint --cross`），默认不开。

它查的是同一件事的两个说法不一致，例如：
- A 页说「每月固定支出 1,180」，B 页说「每月固定支出 1,500」
- A 页说「评测 10 条」，B 页说「评测 20 条」
- A 页说「周末窗口 12/26」，B 页说「12/26 已撤销」

静态规则做不到，因为数值和结论散落在自然语言里。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import lint as lint_mod
from . import search
from .llm import LLM

# 只比对「有结论」的页；日志/模板/索引不参与（日志本来就是流水账，会有历史差异）
#
# 「产出」与「问题」是 2026-11-29 加进来的：第一次只查前五类，在 74 页的真实库上
# 报了 0 条；把产出加进来立刻抓到 11 条口径漂移（同一份简历里评测集 10 条 vs 20 条、
# 同一家公司一页说不投另一页还列着）。**结论页才是漂移的高发区**，代价是 token 翻倍。
CROSS_TYPES = {"综述", "概念", "项目", "领域", "来源", "产出", "问题"}
MAX_PAGES_PER_BATCH = 4

# 「值得比对的句子」：带数字、金额、日期、百分比的行
FACT_RE = re.compile(r"(\d|%|－|—|元|月|日|条|页|次|小时|分钟)")

PROMPT = """你在做知识库的跨页一致性检查。

下面给你几页笔记（来自同一个人的个人知识库）。请找出**明确互相矛盾**的地方。

## 第一步：先逐页抽出这几类事实

- **日期与时间点**（截止日、事件日、窗口期）
- **金额与数量**（多少钱、几笔、几条、几页、几个小时）
- **状态**（已做 / 未做 / 撤销 / 计划中 / 已完成）
- **结论句**（某件事的最终判断）

## 第二步：逐项比对

同一个对象在不同页有不同说法就是矛盾。判断「是不是同一个对象」时**从宽**：
讲同一件事、同一个项目、同一个数字的，都算同一对象——不要因为措辞不同就放过。

**必须报的情况**（举几个例子，不是全部）：
- 同一个截止时间写成两个不同日期
- 同一笔钱/同一个余额写成两个不同数
- 同一个东西一页说「未做」「计划中」，另一页说「已完成」
- 同一件事一页说「撤销了」，另一页还在当计划执行

**不要报的情况**：
- 一页明确写着「上次说 X，实际是 Y」——这是有意保留的更正记录
- 一个说「计划/目标」，另一个说「实际完成」，且时间点不同
- 措辞不同但意思相同

只报你有把握的；**但不要因为「看起来不重要」就不报**——矛盾本身就是问题。

{pages}

严格按这个 JSON 返回（没有矛盾就返回空数组）：
{{"contradictions": [{{"a": "页面 A 的相对路径", "b": "页面 B 的相对路径",
  "claim_a": "A 页的原话（照抄，别改写）", "claim_b": "B 页的原话",
  "why": "为什么这两句不能同时为真", "fix": "建议改哪一页、改成什么"}}]}}
"""


@dataclass
class CrossResult:
    issues: list[lint_mod.Issue] = field(default_factory=list)
    batches: int = 0
    pages_checked: int = 0
    tokens_in: int = 0
    tokens_out: int = 0


def _digest(page: search.Page, *, limit: int = 1500) -> str:
    """把一页压成「只留可能有事实的行」。

    踩过的坑：`limit=900` 太小，前面几行废话就把后面「整体截止 2027-03-31」挤掉了，
    注入一条 2027-06-30 的假矛盾它都看不见。宁可多给两行，也不要截断。
    """
    kept: list[str] = []
    used = 0
    for raw in page.body.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if len(line) < 6:
            continue
        if not FACT_RE.search(line):
            continue
        kept.append(line)
        used += len(line)
        if used >= limit:
            break
    if not kept:
        kept = [page.body.strip()[:limit]]
    return f"### {page.rel}（{page.ptype or '无类型'}）\n" + "\n".join(kept)


def _batches(
    pages: list[search.Page], size: int = MAX_PAGES_PER_BATCH
) -> list[list[search.Page]]:
    """按第一个 tag 排序后顺序切块。

    早先按 tag 分桶再切，结果是「每个桶只有一页」——一页一桶就会被当成无效批次跳过，
    实际等于什么都没查（demo 库上 9 页只查了 3 页、token 为 0）。排序不分组才对。
    """
    ordered = sorted(pages, key=lambda p: ((p.tags[0] if p.tags else "_无标签"), p.rel))
    return [ordered[i : i + size] for i in range(0, len(ordered), size)]


def run(
    vault,
    *,
    llm: LLM | None = None,
    max_batches: int = 12,
    types: set[str] | None = None,
) -> CrossResult:
    """跑一遍跨页矛盾检测。批次超过 max_batches 就截断，并在结果里说明。"""
    pages = [p for p in search.load_pages(vault) if p.ptype in (types or CROSS_TYPES)]
    pages = [p for p in pages if len(p.body.strip()) >= 200]  # 太薄的页没有可比的事实
    pages.sort(key=lambda p: p.rel)

    result = CrossResult()
    if len(pages) < 2:
        return result

    engine = llm or LLM()
    batches = _batches(pages)
    truncated = len(batches) > max_batches
    for batch in batches[:max_batches]:
        result.batches += 1
        result.pages_checked += len(batch)
        if len(batch) < 2:
            continue
        body = "\n\n".join(_digest(p) for p in batch)
        messages = [{"role": "user", "content": PROMPT.format(pages=body)}]
        data = engine.chat_json(messages, max_tokens=1200)
        for item in data.get("contradictions") or []:
            a = str(item.get("a") or "").strip()
            b = str(item.get("b") or "").strip()
            if not a or not b:
                continue
            claim_a = str(item.get("claim_a") or "").strip()
            claim_b = str(item.get("claim_b") or "").strip()
            why = str(item.get("why") or "").strip()
            fix = str(item.get("fix") or "").strip()
            result.issues.append(
                lint_mod.Issue(
                    code="cross_claim",
                    level=lint_mod.LEVEL_WARN,
                    rel=a,
                    message=f"和 {b} 说法不一致：A「{claim_a}」 / B「{claim_b}」"
                    + (f" —— {why}" if why else ""),
                    hint=fix
                    or "同一件事只能有一个说法；旧说法要改成「上次说 X，实际是 Y」",
                )
            )

    result.tokens_in = engine.total.prompt_tokens
    result.tokens_out = engine.total.completion_tokens
    if truncated:
        result.issues.append(
            lint_mod.Issue(
                code="cross_truncated",
                level=lint_mod.LEVEL_INFO,
                rel="",
                message=f"页数超过预算，只查了 {result.batches} 批（{result.pages_checked}/{len(pages)} 页）",
                hint="调大 --cross-batches 再跑一次，或先处理前几批",
            )
        )
    return result


__all__ = ["CROSS_TYPES", "CrossResult", "run"]
