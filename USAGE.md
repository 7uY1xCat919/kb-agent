# 本地用法（接自己的库）

一句话：双击桌面「知识库 Agent」→ 浏览器里问 → 答案带 `[[出处]]`，点「看原文」展开那页正文 → 30 分钟没人用，服务自己退。

## 每天怎么用

| 想做的事 | 做法 |
| --- | --- |
| 打开问答页 | 双击桌面「知识库 Agent」（冷启动约 5–8 秒） |
| 只起服务 | `uv run kb serve`（或 `.venv\Scripts\kb.exe serve`），默认 8000，`--port` 可改 |
| 停掉服务 | `powershell -File tools\stop-kb.ps1` |
| 命令行问一句 | `uv run kb ask "简历现在还缺什么？"` |
| 只检索不调模型 | `uv run kb search "放哪里"` |
| 体检 | `uv run kb lint`（`--cross` 加一次 LLM 复核，费 token，默认不开） |

- 快捷方式背后是 `tools\open-kb.vbs` → `tools\launch-kb.ps1`：先探 `127.0.0.1:8000`，没起就在后台拉起 `kb serve`（隐藏窗口，不弹黑框），再开浏览器。
- 页面关掉后服务不会一直占着：前端每分钟 `GET /api/ping` 一次，超过 `KB_WEB_IDLE_SEC`（默认 1800 秒）没有请求就自动退出；设 `KB_WEB_IDLE_SEC=0` 可常驻。
- 页面接口：`POST /api/ask`（问答）、`GET /api/page?rel=`（点出处展开原文，只在内存索引里找页，不拼路径）、`GET /api/stats`、`GET /api/ping`。
- 页面里 `[[出处]]` 可点，底部「读了这几页 / 检索命中」都能「看原文 →」；展开后右上角「复制全文」，答案卡右上角「复制答案」（出处会还原成页名）。
- 分享截图：链接后加 `&open=页名`，答完自动展开那页，例如 `/?q=简历现在还缺什么？&open=简历素材库`。

## 环境

- 库：`.env` 里的 `KB_VAULT` 指向 Obsidian 库目录（例如 `D:\path\to\your-vault`）；不设就走 `demo-vault/`。
- 模型：`.env` 里的 `DEEPSEEK_API_KEY`。
- 本仓库自带 `.venv\`，`kb.exe` 就在里面，不用每次 `uv run`。

## 接 MCP（让别的 agent 直接用这个库）

```json
{
  "mcpServers": {
    "kb-agent": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/kb-agent", "kb", "mcp"],
      "env": { "KB_VAULT": "/path/to/your-vault" }
    }
  }
}
```

三个工具：`ask_vault`（带出处问答）、`search_vault`（只检索）、`lint_vault`（体检）。stdio 传输，日志全走 stderr。

## 评测

```bash
.venv\Scripts\python.exe evals\run.py --cases evals\cases.private.jsonl --tag nightly  # 全量 20 条
.venv\Scripts\python.exe evals\run.py --only q03,q10                                   # 单条，不写 results.md
.venv\Scripts\python.exe evals\run.py --no-tools                                      # 单轮对照
```

- 每次全量写 `evals/runs/<时间戳>.md`，并追加 `evals/results.md`；`--only` 只出单条报告。
- 最近一次全量（20 条私有集）：**20/20**，答案 16/16，出处 16/16，拒答 4/4，平均入 5,874 / 出 304。
- 同一份代码做过 4 次全量：5,461 / 5,385 / 5,822 / 5,851，**均值 5,630，波动约 ±4%** —— 单次比分数别下结论，至少跑两次。
- 夜间自迭代规则在 `evals/nightly.md`，账本在 `evals/ITERATIONS.md`（每轮写假设、改动、单条、全量、接受或回滚）。

## 我自己的库

- 我本机用的是自己的 Obsidian 库（已在 Obsidian 里注册，直接打开）；路径因人而异。
- 本工具**只读**：不改库；`10-原始资料/`、`90-系统/` 整目录拒写；唯一写盘路径是 `ingest`，且默认 dry-run，先出方案再落盘。

## 目录

```
kb/            agent / search / tools / llm / fs / ingest / lint / web（serve 与 MCP）
evals/         20 条私有用例 + 8 条 demo 用例 + run.py + nightly.md + ITERATIONS.md
tools/         桌面快捷方式脚本（open-kb.vbs / launch-kb.ps1 / stop-kb.ps1）与 kb.ico
docs/          截图（README 用）
USAGE.md       本文
demo-vault/    虚构演示库（9 页），克隆即可跑
scripts/       生成 demo 库、MCP 冒烟测试
```
