"""MCP server 冒烟测试：真的起一个子进程、走 stdio、按协议说话。

不引 SDK 的原因和 server 一样：协议就四步，看得见比封装好。
跑：`uv run python scripts/mcp_smoke.py`
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def send(proc: subprocess.Popen, msg: dict) -> dict:
    return send_raw(proc, json.dumps(msg, ensure_ascii=False))


def send_raw(proc: subprocess.Popen, text: str) -> dict:
    """发一行原始文本，并把下一行回复按 JSON 解析。

    stdout 是协议通道：回复行如果不是 JSON，这里会直接炸——
    这就是「stdout 只有 JSON」那条断言。
    """
    proc.stdin.write(text + "\n")
    proc.stdin.flush()
    line = proc.stdout.readline()
    if not line:
        raise SystemExit("server 没回话（可能崩了，看它的 stderr）")
    return json.loads(line)


def main() -> int:
    cmd = [sys.executable, "-m", "kb.mcp_server"]
    # 固定用 demo-vault，结果可复现，也不碰用户真实库
    env = dict(os.environ, KB_VAULT=str(ROOT / "demo-vault"))
    proc = subprocess.Popen(
        cmd,
        cwd=ROOT,
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    try:
        init = send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05", "capabilities": {}},
            },
        )
        assert init["result"]["serverInfo"]["name"] == "kb-agent", init
        print("initialize ✅", init["result"]["serverInfo"])

        proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n"
        )
        proc.stdin.flush()

        tools = send(proc, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = [t["name"] for t in tools["result"]["tools"]]
        print("tools/list ✅", names)
        assert names == ["ask_vault", "search_vault", "lint_vault"], names

        found = send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "search_vault",
                    "arguments": {"query": "个人网站", "k": 2},
                },
            },
        )
        text = found["result"]["content"][0]["text"]
        print("search_vault ✅ 头一行：", text.splitlines()[0][:80])
        assert "个人网站计划" in text, text

        asked = send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 4,
                "method": "tools/call",
                "params": {
                    "name": "ask_vault",
                    "arguments": {"question": "个人网站计划里定了哪几个时间点？"},
                },
            },
        )
        answer = asked["result"]["content"][0]["text"]
        print("ask_vault ✅ 长度", len(answer), "· 带出处：", "[[" in answer)
        assert "2027" in answer or "2026-12" in answer, answer

        bad = send(
            proc,
            {
                "jsonrpc": "2.0",
                "id": 5,
                "method": "tools/call",
                "params": {"name": "no_such_tool", "arguments": {}},
            },
        )
        print("未知工具 ✅ 返回错误码", bad["error"]["code"])
        assert bad["error"]["code"] == -32602

        # 非 JSON 的一行：server 不能崩，且回复必须仍是 JSON（-32700）
        garbage = send_raw(proc, "这不是 JSON")
        print("坏行 ✅ 返回错误码", garbage["error"]["code"])
        assert garbage["error"]["code"] == -32700, garbage

        print("\n全部通过：4 个工具调用 / 2 个错误路径（坏工具 + 非 JSON 输入）")
        return 0
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
        err = proc.stderr.read()
        if err.strip():
            print("\n--- server stderr ---")
            print(err.strip()[:800])


if __name__ == "__main__":
    raise SystemExit(main())
