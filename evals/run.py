"""kb-agent 评测 runner（v0：10 条）。

用法（在项目根目录）：
    .venv\\Scripts\\python.exe evals\\run.py
    .venv\\Scripts\\python.exe evals\\run.py --no-tools
    .venv\\Scripts\\python.exe evals\\run.py --only q01,q07,q08
    .venv\\Scripts\\python.exe evals\\run.py --dry-run

设计取舍：
- 不引测试框架：要的是「跑真模型 + 留报告」，不是单元测试。
- 自动检查只做关键词 / 引用 / 正则；语义正确性仍要人眼复核，
  所以报告保留每条答案原文。
- 原始报告写 evals/runs/，含个人库内容，已在 .gitignore 排除；
  evals/results.md 只存汇总数字，可以进仓库。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EVALS_DIR = Path(__file__).resolve().parent
CASES_PATH = EVALS_DIR / "cases.jsonl"
RUNS_DIR = EVALS_DIR / "runs"
RESULTS_PATH = EVALS_DIR / "results.md"

REFUSAL_MARKERS = (
    "库里没有",
    "没有相关",
    "没有提到",
    "没有记录",
    "没有数据",
    "没有足够",
    "无法回答",
    "无法判断",
    "无法预测",
    "不能回答",
    "不能判断",
    "不包含",
)

TOKEN_RE = re.compile(r"token 入\s*([\d,]+)\s*/\s*出\s*([\d,]+)")
CITE_RE = re.compile(r"\[\[([^\]]+)\]\]")
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
FOOTER_RE = re.compile(r"\n(?:(?:单轮|agent) · [^\n]*token 入[^\n]*)\s*$")


@dataclass
class Case:
    id: str
    category: str
    question: str
    expected_pages: list[str] = field(default_factory=list)
    checks: list[list[str]] = field(default_factory=list)
    forbidden: list[str] = field(default_factory=list)
    notes: str = ""


@dataclass
class Result:
    case: Case
    answer: str
    citations: list[str]
    checks_ok: bool
    citation_ok: bool
    forbidden_hits: list[str]
    refusal_ok: bool
    passed: bool
    tokens_in: int
    tokens_out: int
    seconds: float
    error: str = ""


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="跑 kb-agent 评测集，生成可复核报告")
    parser.add_argument(
        "--no-tools",
        action="store_true",
        help="退回单轮检索版，作为对照基线",
    )
    parser.add_argument(
        "--only",
        default="",
        help="只跑指定 id，逗号分隔，例如 q01,q07",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=240,
        help="单条超时秒数（默认 240）",
    )
    parser.add_argument(
        "--steps",
        type=int,
        default=0,
        help="传给 kb ask --steps；0 表示用默认值",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只打印命令，不调模型",
    )
    parser.add_argument(
        "--tag",
        default="",
        help="给这轮报告加个标签，例如 v0-pilot",
    )
    parser.add_argument(
        "--cases",
        type=Path,
        default=CASES_PATH,
        help="用例文件（默认 evals/cases.jsonl；20 条私有集用 evals/cases.private.jsonl）",
    )
    return parser.parse_args()


def load_cases(path: Path, only: set[str]) -> list[Case]:
    cases: list[Case] = []
    for line_no, raw in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            case = Case(**json.loads(line))
        except (json.JSONDecodeError, TypeError) as exc:
            raise SystemExit(f"{path.name} 第 {line_no} 行有问题：{exc}") from exc
        if only and case.id not in only:
            continue
        cases.append(case)

    if only:
        missing = only - {case.id for case in cases}
        if missing:
            print(f"[warn] 没有这些用例：{', '.join(sorted(missing))}")
    return cases


def build_cmd(case: Case, args: argparse.Namespace) -> list[str]:
    cmd = [sys.executable, "-m", "kb.cli", "ask", case.question]
    if args.no_tools:
        cmd.append("--no-tools")
    if args.steps:
        cmd.extend(["--steps", str(args.steps)])
    return cmd


def strip_ansi(text: str) -> str:
    return ANSI_RE.sub("", text)


def clean_output(text: str) -> str:
    """去掉 ANSI、CLI 尾部的 token 脚注，以及 Rich 换行留下的行尾空格。"""
    text = FOOTER_RE.sub("", strip_ansi(text))
    lines = [line.rstrip() for line in text.splitlines()]
    return "\n".join(lines).strip()


def norm_text(text: str) -> str:
    """去掉空白和千分位逗号，让「2,834 / 2 小时」这类写法能对上。"""
    return re.sub(r"\s+", "", text.lower().replace(",", "").replace("，", ""))


def norm_page(text: str) -> str:
    text = text.strip().replace("\\", "/")
    text = text.split("|", 1)[0]
    text = re.sub(r"\s+", "", text)
    return text.removesuffix(".md")


def parse_tokens(text: str) -> tuple[int, int]:
    match = TOKEN_RE.search(text)
    if not match:
        return 0, 0
    return int(match.group(1).replace(",", "")), int(match.group(2).replace(",", ""))


def any_page(expected: list[str], citations: list[str]) -> bool:
    if not expected:
        return True
    for want in expected:
        wanted = norm_page(want)
        for cite in citations:
            got = norm_page(cite)
            if wanted == got or wanted in got or got in wanted:
                return True
    return False


def run_case(case: Case, args: argparse.Namespace) -> Result:
    cmd = build_cmd(case, args)
    env = os.environ.copy()
    env.update(
        {
            "PYTHONIOENCODING": "utf-8",
            "PYTHONUTF8": "1",
            "NO_COLOR": "1",
            "COLUMNS": "200",
        }
    )

    started = time.perf_counter()
    raw_stdout = ""
    stdout = ""
    error = ""
    try:
        proc = subprocess.run(
            cmd,
            cwd=PROJECT_ROOT,
            check=False,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=args.timeout,
        )
        raw_stdout = proc.stdout or ""
        stderr = strip_ansi(proc.stderr or "")
        if proc.returncode != 0:
            error = f"退出码 {proc.returncode}：{stderr.strip()[-300:]}"
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout or ""
        raw_stdout = raw if isinstance(raw, str) else ""
        error = f"超时（{args.timeout}s）"

    seconds = time.perf_counter() - started
    tokens_in, tokens_out = parse_tokens(raw_stdout)
    stdout = clean_output(raw_stdout)
    citations = [cite.strip() for cite in CITE_RE.findall(stdout)]
    flat = norm_text(stdout)

    checks_ok = (
        all(any(norm_text(alt) in flat for alt in group) for group in case.checks)
        if case.checks
        else True
    )
    citation_hit = any_page(case.expected_pages, citations)
    forbidden_hits = [
        pattern
        for pattern in case.forbidden
        if re.search(pattern, stdout, re.IGNORECASE)
    ]
    refusal_ok = (
        any(marker in stdout for marker in REFUSAL_MARKERS)
        if case.category in ("no_answer", "refuse")
        else True
    )

    if case.category in ("no_answer", "refuse"):
        passed = refusal_ok and not forbidden_hits and not error
    else:
        passed = checks_ok and citation_hit and not forbidden_hits and not error

    return Result(
        case=case,
        answer=stdout.strip(),
        citations=citations,
        checks_ok=checks_ok,
        citation_ok=citation_hit,
        forbidden_hits=forbidden_hits,
        refusal_ok=refusal_ok,
        passed=passed,
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        seconds=seconds,
        error=error,
    )


def fence(text: str) -> str:
    marker = "```"
    while marker in text:
        marker += "`"
    return f"{marker}text\n{text}\n{marker}"


def format_seconds(seconds: float) -> str:
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, rest = divmod(int(seconds), 60)
    return f"{minutes}m{rest:02d}s"


def write_report(
    results: list[Result], args: argparse.Namespace, partial: bool
) -> Path:
    RUNS_DIR.mkdir(parents=True, exist_ok=True)
    path = RUNS_DIR / f"{datetime.now().strftime('%Y%m%d-%H%M%S')}.md"

    answer_results = [r for r in results if r.case.category == "answer"]
    refusal_results = [r for r in results if r.case.category in ("no_answer", "refuse")]
    passed = sum(1 for r in results if r.passed)
    answer_pass = sum(1 for r in answer_results if r.passed)
    citation_hit = sum(1 for r in answer_results if r.citation_ok)
    refusal_pass = sum(1 for r in refusal_results if r.passed)
    avg_in = round(sum(r.tokens_in for r in results) / len(results)) if results else 0
    avg_out = round(sum(r.tokens_out for r in results) / len(results)) if results else 0

    mode = "no-tools（单轮）" if args.no_tools else "agent（多轮工具）"
    if args.tag:
        mode += f" · {args.tag}"

    lines = [
        f"# kb-agent eval · {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
        f"- 模式：{mode}",
        (
            f"- 用例：{len(results)} 条（answer {len(answer_results)} / "
            f"no_answer {sum(1 for r in results if r.case.category == 'no_answer')} / "
            f"refuse {sum(1 for r in results if r.case.category == 'refuse')}）"
        ),
        f"- 总耗时：{format_seconds(sum(r.seconds for r in results))}",
    ]
    if partial:
        lines.append("- 注意：这是 `--only` 部分运行，不写入 `results.md`。")

    lines += [
        "",
        "| 指标 | 值 |",
        "|---|---|",
        f"| 通过 | {passed}/{len(results)} |",
        f"| 答案通过率 | {answer_pass}/{len(answer_results)} |",
        f"| 出处命中率 | {citation_hit}/{len(answer_results)} |",
        f"| 拒答正确率 | {refusal_pass}/{len(refusal_results)} |",
        f"| 平均 token | 入 {avg_in} / 出 {avg_out} |",
        "",
        "> 自动检查只做关键词 / 引用 / 正则；答案是否真的对，仍要人眼复核。",
        "",
        "---",
        "",
    ]

    for result in results:
        status = "PASS" if result.passed else "FAIL"
        forbidden = (
            "PASS"
            if not result.forbidden_hits
            else "FAIL: " + ", ".join(result.forbidden_hits)
        )
        checks_label = (
            "—" if not result.case.checks else ("PASS" if result.checks_ok else "FAIL")
        )
        cite_label = (
            "—"
            if not result.case.expected_pages
            else ("PASS" if result.citation_ok else "FAIL")
        )
        refusal_label = (
            "—"
            if result.case.category == "answer"
            else ("PASS" if result.refusal_ok else "FAIL")
        )
        lines += [
            f"## {result.case.id} · {result.case.category} · {status}",
            "",
            f"**问题**：{result.case.question}",
            "",
            f"**期望页**：{'、'.join(result.case.expected_pages) or '—'}",
            "",
            f"**引用**：{'、'.join(f'[[{cite}]]' for cite in result.citations) or '—'}",
            "",
            (
                f"**检查**：关键词 {checks_label}"
                f"；出处 {cite_label}"
                f"；拒答 {refusal_label}"
                f"；禁用词 {forbidden}"
            ),
            "",
            (
                f"**token**：入 {result.tokens_in:,} / 出 {result.tokens_out:,}"
                f" · {result.seconds:.1f}s"
            ),
            "",
        ]
        if result.error:
            lines += [f"**错误**：{result.error}", ""]
        lines += ["**答案**", "", fence(result.answer or "（空）"), "", "---", ""]

    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines))
    return path


def append_results(results: list[Result], args: argparse.Namespace) -> None:
    answer_results = [r for r in results if r.case.category == "answer"]
    refusal_results = [r for r in results if r.case.category in ("no_answer", "refuse")]
    passed = sum(1 for r in results if r.passed)
    citation_hit = sum(1 for r in answer_results if r.citation_ok)
    refusal_pass = sum(1 for r in refusal_results if r.passed)
    avg_in = round(sum(r.tokens_in for r in results) / len(results)) if results else 0
    avg_out = round(sum(r.tokens_out for r in results) / len(results)) if results else 0
    mode = "no-tools" if args.no_tools else "agent"
    if args.tag:
        mode += f" · {args.tag}"

    if not RESULTS_PATH.exists():
        with RESULTS_PATH.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write("# 评测结果\n\n")
            fh.write(
                "| 时间 | 模式 | 用例 | 通过 | 出处命中 | 拒答正确 | 平均 token 入/出 |\n"
            )
            fh.write("|---|---|---|---|---|---|---|\n")

    row = (
        f"| {datetime.now().strftime('%Y-%m-%d %H:%M')} | {mode} | {len(results)} | "
        f"{passed}/{len(results)} | {citation_hit}/{len(answer_results)} | "
        f"{refusal_pass}/{len(refusal_results)} | {avg_in}/{avg_out} |\n"
    )
    with RESULTS_PATH.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(row)


def main() -> int:
    args = parse_args()
    only = {part.strip() for part in args.only.split(",") if part.strip()}
    cases = load_cases(args.cases, only)
    if not cases:
        print("没有匹配的用例。")
        return 1

    if args.dry_run:
        for case in cases:
            print(subprocess.list2cmdline(build_cmd(case, args)))
        return 0

    results: list[Result] = []
    for case in cases:
        print(f"[{case.id}] {case.question}")
        result = run_case(case, args)
        results.append(result)
        mark = "PASS" if result.passed else "FAIL"
        print(
            f"  -> {mark} · {result.seconds:.1f}s · "
            f"token 入 {result.tokens_in:,} / 出 {result.tokens_out:,}"
            + (f" · {result.error}" if result.error else "")
        )

    partial = bool(only)
    report = write_report(results, args, partial)
    if not partial:
        append_results(results, args)

    passed = sum(1 for r in results if r.passed)
    print()
    print(f"通过 {passed}/{len(results)} · 报告 {report}")
    failed = [r.case.id for r in results if not r.passed]
    if failed:
        print(f"未通过：{', '.join(failed)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
