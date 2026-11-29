"""手写的 ReAct 循环：问模型 → 执行工具 → 把结果塞回去 → 再问。

为什么不引 LangChain：这个循环本体只有六十来行，自己写能完全掌控
**轮数、token、每一步的落点**；框架反而把这些挡起来，出问题不好定位。

安全开关：
- `max_steps` 卡死轮数，防止模型自我循环烧钱；
- 工具全是只读的，写盘要等 ingest 那步单独接。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from . import config
from .llm import LLM, Reply, Usage
from .tools import ToolBox

SYSTEM_PROMPT = """你是这个 Obsidian 知识库的助手，可以调用工具去查资料。规矩：

1. 回答只能来自工具返回的内容。你自己知道的、猜的，一律不许写。
2. 要事实、数字、结论，先 search_pages；知道是哪一页了要细节，再 read_page。
3. 一段结论**末尾统一标一次出处**，格式 [[页名]]。不要每句话后面都挂一串，
   更不要同一页在一段里标三遍。**但每一段（哪怕只有一句）都至少要有一个出处**——
   整篇答案不能一个 [[ ]] 都没有，那等于没出处。
4. 查不到就直说「库里没有相关的页」，不要编，也不要说「根据常识」。
5. 如果问题问的是具体数字、隐私/密钥、未来预测，而 search 摘要里没有：直接拒答，
   不要为了找证据再 read_page；拒答题不需要凑出处。
6. 一次只发一条 search_pages，多个意思用空格拼进同一个 query（k 给 8）；别同时发好几条近义搜索。
7. 工具最多调 8 次，够用就停，不要反复搜同一个词。

中文，简短直接，不要客套话。"""


@dataclass
class AgentRun:
    answer: str
    steps: int
    usage: Usage = field(default_factory=Usage)
    tool_log: list[str] = field(default_factory=list)
    truncated: bool = False


class Agent:
    def __init__(
        self, toolbox: ToolBox, llm: LLM | None = None, max_steps: int | None = None
    ) -> None:
        self.toolbox = toolbox
        self.llm = llm or LLM()
        self.max_steps = max_steps or config.MAX_STEPS

    def run(self, question: str, *, verbose: bool = False) -> AgentRun:
        messages: list[dict] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": question},
        ]
        usage = Usage()
        tool_log: list[str] = []
        steps = 0

        while steps < self.max_steps:
            steps += 1
            reply: Reply = self.llm.chat(
                messages,
                tools=self.toolbox.schemas(),
                temperature=config.TEMPERATURE,
                max_tokens=1500,
            )
            usage.add(reply.usage)

            if not reply.tool_calls:
                return AgentRun(
                    answer=reply.content, steps=steps, usage=usage, tool_log=tool_log
                )

            # 把模型的「我要调工具」原样记回对话，否则下一轮它会不知道自己说过什么
            messages.append(
                {
                    "role": "assistant",
                    "content": reply.content or "",
                    "tool_calls": reply.tool_calls,
                }
            )

            for call in reply.tool_calls:
                fn = call.get("function") or {}
                name = fn.get("name") or ""
                args = fn.get("arguments") or "{}"
                result = self.toolbox.run(name, args)
                summary = f"{name}({args}) → {result.splitlines()[0][:80]}"
                tool_log.append(summary)
                if verbose:
                    print(f"  · {summary}")
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.get("id") or name,
                        "content": result,
                    }
                )

        # 轮数用光：拿现有对话强行收口，别让它无限转
        messages.append(
            {
                "role": "user",
                "content": "工具调用次数已用完。现在只用上面已经拿到的材料回答；拿不到就说库里没有。",
            }
        )
        final = self.llm.chat(messages, temperature=0.1, max_tokens=1200)
        usage.add(final.usage)
        return AgentRun(
            answer=final.content,
            steps=steps,
            usage=usage,
            tool_log=tool_log,
            truncated=True,
        )
