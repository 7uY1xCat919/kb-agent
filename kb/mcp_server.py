"""把知识库暴露成一个 MCP server（stdio，JSON-RPC 2.0 换行分隔）。

为什么值得写：MCP 是「让别的 agent 用上我这个库」的标准口子。写完之后，
Claude Desktop / Cursor / 任何支持 MCP 的客户端都能不写一行代码地问我的库。

为什么只有一百多行：MCP 的 stdio 传输就是**一行一个 JSON-RPC**，没有握手包、
没有帧头。自己实现反而比引 SDK 更好读——也顺便证明「协议没那么神秘」。

跑：`kb mcp`（客户端一般会在配置里写 `{"command":"kb","args":["mcp"]}`）
"""

from __future__ import annotations

import json
import sys
from typing import Any

from . import __version__, config, lint, search
from .agent import Agent
from .fs import Vault
from .tools import ToolBox

PROTOCOL = "2024-11-05"

TOOLS: list[dict[str, Any]] = [
    {
        "name": "ask_vault",
        "description": "在知识库里问一个问题。答案只来自库里的笔记，会带 [[页名]] 出处；查不到就说查不到。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "要问的问题"},
                "max_steps": {
                    "type": "integer",
                    "description": "最多走几轮，默认 8",
                    "minimum": 1,
                    "maximum": 16,
                },
            },
            "required": ["question"],
        },
    },
    {
        "name": "search_vault",
        "description": "只做检索，不调模型。返回命中的页面、分数和摘要，适合先看看库里有没有相关材料。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "k": {
                    "type": "integer",
                    "description": "返回几条，默认 6",
                    "minimum": 1,
                    "maximum": 20,
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "lint_vault",
        "description": "体检：只读地找出库里结构上坏了的地方（死链、孤岛、缺出处、待验收超期）。不改任何东西。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "stale_days": {
                    "type": "integer",
                    "description": "待验收超过几天算超期，默认 14",
                }
            },
        },
    },
]


def _pages() -> list[search.Page]:
    return search.load_pages(Vault())


def call_tool(name: str, args: dict[str, Any]) -> str:
    if name == "ask_vault":
        question = str(args.get("question", "")).strip()
        if not question:
            return "问题不能为空。"
        steps = int(args.get("max_steps", config.MAX_STEPS))
        run = Agent(ToolBox(_pages()), max_steps=steps).run(question)
        footer = f"\n\n—— {run.steps} 轮 · 工具 {len(run.tool_log)} 次 · token 入 {run.usage.prompt_tokens} / 出 {run.usage.completion_tokens}"
        return run.answer + footer

    if name == "search_vault":
        query = str(args.get("query", "")).strip()
        k = int(args.get("k", config.TOP_K))
        hits = search.search(_pages(), query, k=k)
        if not hits:
            return "没有命中。"
        return "\n".join(
            f"- {h.page.title}（{h.page.rel}）score={h.score:.2f}\n  {h.snippet}"
            for h in hits
        )

    if name == "lint_vault":
        report = lint.run(Vault(), stale_days=int(args.get("stale_days", 14)))
        return lint.render(report)

    raise KeyError(name)


def _reply(msg_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _error(msg_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def handle(msg: dict[str, Any]) -> dict[str, Any] | None:
    # 协议层不能因为一条坏消息就崩：stdin 上任何一行都可能不是对象
    if not isinstance(msg, dict):
        return _error(None, -32600, "消息必须是 JSON-RPC 对象")
    method = msg.get("method")
    msg_id = msg.get("id")

    if method == "initialize":
        return _reply(
            msg_id,
            {
                "protocolVersion": PROTOCOL,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "kb-agent", "version": __version__},
            },
        )

    if method in ("notifications/initialized", "initialized"):
        return None  # 通知没有 id，不回

    if method == "ping":
        return _reply(msg_id, {})

    if method == "tools/list":
        return _reply(msg_id, {"tools": TOOLS})

    if method == "tools/call":
        params = msg.get("params") or {}
        name = params.get("name", "")
        args = params.get("arguments") or {}
        try:
            text = call_tool(name, args)
        except KeyError:
            return _error(msg_id, -32602, f"没有这个工具：{name}")
        # 工具内部出错也要回一条，别让客户端干等：协议层不能崩
        except Exception as exc:  # noqa: BLE001
            return _error(msg_id, -32603, f"{type(exc).__name__}: {exc}")
        return _reply(
            msg_id, {"content": [{"type": "text", "text": text}], "isError": False}
        )

    if msg_id is None:
        return None  # 未知通知，静默丢掉
    return _error(msg_id, -32601, f"不支持的方法：{method}")


def main() -> None:
    # 日志一定走 stderr：stdout 是协议通道，混进一个字客户端就解析失败
    print(
        f"kb-agent mcp · vault={config.VAULT_DIR} · protocol={PROTOCOL}",
        file=sys.stderr,
        flush=True,
    )
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            print(
                json.dumps(
                    _error(None, -32700, f"JSON 解析失败：{exc}"), ensure_ascii=False
                ),
                flush=True,
            )
            continue
        out = handle(msg)
        if out is not None:
            print(json.dumps(out, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
