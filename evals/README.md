# kb-agent 评测集（v1：20 条私有 + 8 条 demo）

> 目的：把「效果不错」换成三个能写进简历的数字——**出处命中率、拒答正确率、平均 token**。
> 真实回归用 20 条私有集；`cases.jsonl` 只留 8 条 demo，方便公开仓库 / 演示。

## 目录

```
evals/
├─ cases.jsonl          # 8 条 demo（d01–d08），可公开
├─ cases.private.jsonl  # 20 条私有回归（q01–q20），含个人库内容，不公开
├─ run.py               # 逐条调 kb ask，自动检查，写报告；--cases 选用例集
├─ results.md           # 全量运行的汇总（自动追加，可进仓库）
├─ ITERATIONS.md        # 夜间 + 白天自迭代协议 + 每轮记录
├─ nightly.md           # 单轮执行说明（夜间 ≤45 分钟 / 白天 ≤20 分钟）
├─ runs/                # 每条答案原文（含个人库内容，gitignore）
├─ .snapshots/          # 改前快照，回滚用（gitignore）
└─ README.md
```

## 用例集现状（2026-11-29）

| 文件 | 条数 | 用途 |
| --- | --- | --- |
| `cases.private.jsonl` | 20（q01–q20） | 真实回归 / 夜间与白天迭代 |
| `cases.jsonl` | 8（d01–d08） | 公开 demo / 演示，不用于回归 |

> 换集只加一个参数：`--cases evals\cases.private.jsonl`；不传时默认 `cases.jsonl`。

## demo 8 条覆盖什么

| id | 类型 | 测什么 |
| --- | --- | --- |
| d01 | answer | 多步：排期表要一路读下来，不是单点命中 |
| d02 | answer | 页面自己列了「缺什么」一节，考能不能捞到 |
| d03 | citation | 考出处：答案来自哪一页必须标出来 |
| d04 | answer | 考数字精确性，单位不许吞掉 |
| d05 | answer | 考能不能读懂综述页里作者自己的结论，而不是复述通用说法 |
| d06 | answer | 考跨到日志层：日期 → 文件名 → 正文数字 |
| d07 | refuse | 库里没有宠物相关页，必须拒答而不是给常识 |
| d08 | refuse | 库里没有任何家人信息，出现日期就是编的 |

私有集另有 12 条（q09–q20）：拒答、数字对照、多跳、扩页；内容含个人库信息，不在 README 展开。

## 怎么跑

在项目根目录（`D:\work\workspace\kb-agent`）：

```powershell
# 1) 先冒烟：只跑 2 条，确认 key / 路径 / 输出都正常
.\.venv\Scripts\python.exe evals\run.py --cases evals\cases.private.jsonl --only q01,q07

# 2) 全量（20 条私有集，真实回归）
.\.venv\Scripts\python.exe evals\run.py --cases evals\cases.private.jsonl

# 2b) 公开 demo（8 条）
.\.venv\Scripts\python.exe evals\run.py

# 3) 单轮对照（写简历时用这个当基线）
.\.venv\Scripts\python.exe evals\run.py --cases evals\cases.private.jsonl --no-tools --tag baseline

# 4) 只看命令，不花钱
.\.venv\Scripts\python.exe evals\run.py --cases evals\cases.private.jsonl --dry-run
```

需要 `.env` 里有 `DEEPSEEK_API_KEY`。20 条全跑约 1 分 40 秒；跑完看报告里的 token 记账。

## 怎么判

- **answer**：引用命中期望页 + 关键词组全部命中 + 没踩禁用词 = PASS。
- **no_answer / refuse**：出现拒答标记（「库里没有 / 没有记录 / 无法预测」等）+ 没踩禁用词 = PASS。
- **出处**只认 `[[页名]]`；没挂出处 = 不通过。
- 自动判分是保守的：关键词没写全但语义对的，可能被判 FAIL——**报告里的答案原文要人眼过一遍**。
- 禁用词是正则：拒答类题目禁具体百分比 / 密钥格式；两套用例的 id 不同，改用例时别套错。

## 输出

- `evals/runs/时间戳.md`：每条的问题、答案原文、引用、检查、token、耗时。
- `evals/results.md`：全量运行的汇总行，用来对比不同版本 / 不同模式。
- `runs/` 含个人库内容，**已在 `.gitignore` 排除**；`results.md` 只有汇总数字，可以进仓库。

## 验收线（对应项目页）

- [x] 20 条里 ≥16 条带正确出处（2026-11-29：20/20，出处 16/16）
- [x] 拒答 4/4
- [x] 平均 token 有记账（20 条 agent 6,247 / 301；基线 7,546 / 349）
- [x] 失败项进项目页的 badcase 表（read_page 4,000 字截断已记）

## 结果（2026-11-29）

| 时点 | 用例集 | 模式 | 通过 | 出处 | 拒答 | 平均 token 入/出 | 耗时 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 09:26 | 10 条 q | agent | 10/10 | 7/7 | 3/3 | 8,476 / 355 | 30.0s |
| 09:26 | 10 条 q | no-tools | 6/10 | 4/7 | 3/3 | 3,063 / 60 | — |
| 11:26 | 20 条私有 | agent（基线） | 20/20 | 16/16 | 4/4 | 7,546 / 349 | 1m40s |
| 11:27 | 20 条私有 | agent（cycle 2） | 20/20 | 16/16 | 4/4 | 6,247 / 301 | 1m23s |

首个真实 badcase：`read_page` 4,000 字截断，项目页 6,598 字，token 对照表在截断之后；把 `MAX_TOOL_CHARS` 提到 12,000 后 q03/q10 都答对（q03 入 token 从 27,070 降到 18,536）。报告 `runs/20261129-005629.md`。

## 夜间 + 白天自迭代（2026-11-29 起）

- 夜间 22:30 跑 1 轮，≤45 分钟；白天 12:30 跑 1 轮，≤20 分钟；协议与记录在 `ITERATIONS.md`，执行说明在 `nightly.md`。
- 当前基线（2026-11-29 11:27，20 条私有）：20/20，出处 16/16，拒答 4/4，平均入 6,247 / 出 301，1m23s。
- 第 1 轮（用例校准）：知识库 12/2 从 5 家缩到 2 家，q02 用例随之改；改后 10/10。**教训：先排除用例漂移，再改代码。**
- 第 2 轮（白天，拒答收口）：`agent.py` 加规则 5，q09 13,833→742、q08 11,287→735；20 条 20/20，平均 token -17.2%。**接受。**
- 下一轮候选：q19 8,447、q03 10,590，以及其他最高 token 题（见最新报告）。

## 已知局限

- 20 条样本仍小，只能做回归，不能对外说「准确率 90%」。
- 关键词检查对同义表达不友好；后续要么扩同义词，要么加 LLM judge。
- 没有 recall@3：需要先标注「每题的期望页排名」，下一步再加。
- **发布前检查**：`cases.private.jsonl` 引用了个人库页名和求职名单，公开仓库前要么脱敏，要么设为私有；`runs/` 一定不要提交。

## 后续

1. 跑完 v1，把失败项 / 数字补进 `20-事务/项目/AI 项目（知识库 Agent）.md` 的 badcase 表与评测表。
2. 扩到 40 条（私有 30 + demo 10），补简历页、求职目标清单、职业成长、多跳题。
3. 接成 `kb eval` 子命令；加 recall@3 和 LLM judge。
4. 夜间 / 白天各 1 轮；连续 3 轮无提升就停（见 `ITERATIONS.md`）。
