# 夜间自迭代 · 单轮执行说明

你在 `D:\work\workspace\kb-agent` 工作。只做 1 轮：夜间 ≤45 分钟，白天 ≤20 分钟。先读 `evals/ITERATIONS.md` 和 `evals/README.md`。

> 真实回归必须用 `--cases evals/cases.private.jsonl`（20 条）；`evals/cases.jsonl` 是 8 条 demo，别用它跑夜间。

## 0. 基线

- 跑 `.venv\Scripts\python.exe evals\run.py --cases evals\cases.private.jsonl --tag nightly-<YYYYMMDD-HHMM>`。
- 开跑前看 `kb\agent.py` / `kb\tools.py` 的修改时间；10 分钟内有变动，说明另一个会话在改，只跑基线，不改代码。
- 记录通过数、平均 token、每条 token；报告在 `evals/runs/`。
- 如果有 FAIL：先判断是 agent 错，还是用例与知识库脱节。若是后者（答案引用了新页、旧页已改名 / 数字变了），只改 `evals/cases.private.jsonl` 并重跑，本轮结束，记为「用例校准」。
- 如果 20/20，进入下一步。

## 1. 选目标

- 优先：失败用例。
- 否则：token 最高的通过用例（先看报告每条的 token）。
- 只选 1 条。

## 2. 假设 + 改动

- 先看 `--trace` 或报告里的答案，写 1 句假设：为什么这条多花 token / 为什么答错。
- 只改 1 个文件、≤30 行；优先 `kb/agent.py` 的 prompt、`kb/tools.py` 的截断 / 参数、`kb/search.py` 的召回。
- 改前：`New-Item -ItemType Directory -Force evals\.snapshots\<ts>`；`Copy-Item <file> evals\.snapshots\<ts>\`。
- 不碰你自己的知识库内容；不改 eval 的判断逻辑（除非 drift）；不加依赖。

## 3. 验收

- 每轮先跑单条 + 3 条 smoke；只有目标改善且 smoke 不降，才跑全量 20。
- 全量基线用 `ITERATIONS.md` 最新一条；只有基线超过 24 小时、或 `kb/` 有改动，才重跑全量基线。
- 单条：`evals\run.py --cases evals\cases.private.jsonl --only <id> --tag ...`。
- 全量：`evals\run.py --cases evals\cases.private.jsonl --tag ...`。
- 接受条件：通过数不降；平均 token 不涨 >10%；目标用例 token 降 ≥10%（或失败转通过）。
- 不接受：恢复快照；日志写「回滚」。

## 4. 记录

- 追加到 `evals/ITERATIONS.md`：日期、基线、目标、假设、改动文件 + 行数、单条、全量、token、结论。
- 如果接受，保留改动；如果回滚，恢复文件。
- 连续 3 轮没有接受 → 在 `ITERATIONS.md` 写「停因」，不再改。

## 5. 硬边界

- 不发布、不 push、不注册账号、不买任何东西、不充值。
- 不改知识库；不改 `evals/run.py` 的判定逻辑（除非修 bug，且要说明）。
- 一次只改一处；不改 `pyproject.toml` 依赖。
- 超时 / 不确定 → 回滚 + 记录，不硬撑。
