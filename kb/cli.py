"""命令行入口：kb ask / kb search / kb stats。

第 2 晚起 `ask` 默认走 agent（多轮工具调用）；加 `--no-tools` 退回单轮检索版，
方便对比两种做法的差异——第 4 晚的 eval 就拿这个当对照。
"""

from __future__ import annotations

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from . import config, lint, search
from .agent import Agent
from .fs import Vault
from .ingest import apply_plan, make_plan, preview, prune_plan, validate
from .llm import LLM, LLMError
from .tools import ToolBox

app = typer.Typer(add_completion=False, help="Obsidian 知识库的 AI 代理")
console = Console()

SIMPLE_PROMPT = """你是这个知识库的助手。规矩只有三条：

1. 只能用下面给出的材料回答，不许用你自己的知识补充。
2. 一段结论末尾统一标一次出处，格式 [[页名]]，页名必须是材料里出现过的。
   不要每句话都挂一串引用。
3. 材料里答不出来，就直接说「库里没有相关的页」，不要猜。

回答用中文，简短直接，不要客套话。"""


def _load() -> list[search.Page]:
    return search.load_pages(Vault())


# ---------------------------------------------------------------- 单轮版


def _build_context(hits: list[search.Hit]) -> str:
    """按分数截断：分数掉到首位的 1/4 以下就停，别把低相关的页也塞进去。"""
    if not hits:
        return ""
    floor = hits[0].score * 0.25
    blocks: list[str] = []
    used = 0
    for hit in hits:
        if hit.score < floor:
            break
        page = hit.page
        body = page.body.strip()
        if len(body) > config.SINGLE_PAGE_CHARS:
            body = body[: config.SINGLE_PAGE_CHARS] + "……（截断）"
        block = (
            f"### 页名：{page.title}\n"
            f"路径：{page.rel}\n"
            f"类型：{page.ptype or '-'}　状态：{page.status or '-'}\n"
            f"正文：\n{body}\n"
        )
        if used + len(block) > config.MAX_CONTEXT_CHARS:
            break
        blocks.append(block)
        used += len(block)
    return "\n---\n".join(blocks)


def _ask_simple(question: str, k: int, show_context: bool) -> None:
    hits = search.search(_load(), question, k=k)
    if not hits:
        console.print("[yellow]库里没有检索到相关内容。[/yellow]")
        return
    context = _build_context(hits)
    if show_context:
        console.print(
            Panel(context or "（空）", title="检索到的材料", border_style="dim")
        )
    llm = LLM()
    messages = [
        {"role": "system", "content": SIMPLE_PROMPT},
        {"role": "user", "content": f"材料：\n{context}\n\n问题：{question}"},
    ]
    reply = llm.chat(messages, temperature=0.2, max_tokens=1200)
    console.print(Markdown(reply.content))
    console.print(
        f"\n[dim]单轮 · 检索 {len(hits)} 页 · token 入 {reply.usage.prompt_tokens} / "
        f"出 {reply.usage.completion_tokens}[/dim]"
    )


# ---------------------------------------------------------------- 命令


@app.command("ask")
def ask(
    question: str = typer.Argument(..., help="你的问题"),
    no_tools: bool = typer.Option(False, "--no-tools", help="退回单轮检索版，不调工具"),
    k: int = typer.Option(config.TOP_K, "--k", "-k", help="单轮版的检索条数"),
    steps: int = typer.Option(config.MAX_STEPS, "--steps", help="agent 最多走几轮"),
    trace: bool = typer.Option(False, "--trace", help="打印每一步调了什么工具"),
    show_context: bool = typer.Option(
        False, "--context", help="单轮版：把材料也打出来"
    ),
) -> None:
    """基于库回答问题，答案必须带出处。"""
    try:
        if no_tools:
            _ask_simple(question, k, show_context)
            return

        box = ToolBox(_load())
        agent = Agent(box, max_steps=steps)
        run = agent.run(question, verbose=trace)
        console.print(Markdown(run.answer))
        note = "（工具轮数用尽，已强制收口）" if run.truncated else ""
        console.print(
            f"\n[dim]agent · {run.steps} 轮 · 工具 {len(run.tool_log)} 次 · "
            f"token 入 {run.usage.prompt_tokens} / 出 {run.usage.completion_tokens} {note}[/dim]"
        )
    except LLMError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc


@app.command("search")
def search_cmd(
    query: str = typer.Argument(..., help="关键词"),
    k: int = typer.Option(config.TOP_K, "--k", "-k", help="返回几条"),
) -> None:
    """只做检索，不调模型。（调打分时用）"""
    hits = search.search(_load(), query, k=k)
    if not hits:
        console.print("[yellow]没有命中。[/yellow]")
        return
    table = Table(title=f"检索：{query}")
    table.add_column("分数", justify="right", width=6)
    table.add_column("页名")
    table.add_column("路径", style="dim")
    for hit in hits:
        table.add_row(str(hit.score), hit.page.title, hit.page.rel)
    console.print(table)


@app.command("ingest")
def ingest_cmd(
    source: str = typer.Argument(..., help="原始资料的相对路径，如 10-原始资料/xxx.md"),
    apply: bool = typer.Option(False, "--apply", help="真的写盘；不加就只 dry-run"),
    show_plan: bool = typer.Option(False, "--plan", help="把计划里的正文也打出来"),
) -> None:
    """一份原始资料入库：来源页 + 相关页 + 索引 + 日志。默认 dry-run。"""
    vault = Vault()
    try:
        raw = vault.read(source)
    except OSError as exc:
        console.print(f"[red]读不到这份资料：{source}[/red]")
        raise typer.Exit(code=1) from exc
    if not raw.strip():
        console.print("[red]资料是空的。[/red]")
        raise typer.Exit(code=1)

    llm = LLM()
    console.print(f"[dim]在读 {source}（{len(raw)} 字符），让模型出计划……[/dim]")
    try:
        plan = make_plan(llm, vault, source)
    except LLMError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    console.print(Panel(preview(plan, vault), title="入库计划", border_style="cyan"))

    notes = prune_plan(plan)
    if notes:
        console.print("[yellow]修剪：[/yellow]")
        for item in notes:
            console.print(f"  [yellow]·[/yellow] {item}")
        console.print(
            Panel(preview(plan, vault), title="修剪后的计划", border_style="cyan")
        )

    issues = validate(plan, vault)
    if issues:
        console.print("[red]计划没通过本地校验，一个文件都没写：[/red]")
        for item in issues:
            console.print(f"  [red]×[/red] {item}")
        raise typer.Exit(code=1)
    console.print(
        "[green]本地校验通过[/green]（路径合法 / 不碰只读区 / 不覆盖人写的页）"
    )

    if show_plan:
        console.print(
            Panel(
                plan.source.body,
                title=f"来源页正文：{plan.source.title}",
                border_style="dim",
            )
        )
        for page in plan.pages:
            console.print(
                Panel(
                    page.body, title=f"{page.ptype}：{page.title}", border_style="dim"
                )
            )

    result = apply_plan(plan, vault, source, dry_run=not apply)
    console.print(
        Panel(
            "\n".join(result.lines),
            title="落盘",
            border_style="green" if apply else "yellow",
        )
    )
    if not apply:
        console.print("[yellow]dry-run：什么都没写。确认无误后加 --apply。[/yellow]")
    console.print(
        f"[dim]token 入 {llm.total.prompt_tokens} / 出 {llm.total.completion_tokens}[/dim]"
    )


@app.command("lint")
def lint_cmd(
    days: int = typer.Option(14, "--days", help="「待验收」超过几天算超期"),
    as_json: bool = typer.Option(False, "--json", help="输出 JSON，给别的程序吃"),
    only_errors: bool = typer.Option(False, "--errors", help="只看必须修的"),
    cross: bool = typer.Option(
        False, "--cross", help="额外跑跨页矛盾检测（要调模型、花 token）"
    ),
    cross_batches: int = typer.Option(12, "--cross-batches", help="跨页检测最多跑几批"),
) -> None:
    """体检：只读地找出结构上已经坏了的地方（不修任何东西）。"""
    vault = Vault()
    report = lint.run(vault, stale_days=days)

    if cross:
        from . import crosscheck

        console.print("[dim]跨页矛盾检测中（这一步要调模型，会比结构检查慢）…[/dim]")
        result = crosscheck.run(vault, max_batches=cross_batches)
        report.issues.extend(result.issues)
        console.print(
            f"[dim]查了 {result.batches} 批 / {result.pages_checked} 页 · "
            f"token 入 {result.tokens_in} / 出 {result.tokens_out}[/dim]\n"
        )

    if as_json:
        console.print(lint.to_json(report))
        raise typer.Exit(code=0 if report.ok else 1)

    console.print(lint.render(report), markup=False)

    if only_errors:
        console.print(
            f"\n[dim]必须修 {len(report.by_level(lint.LEVEL_ERROR))} 个 —— "
            f"其余 {len(report.issues) - len(report.by_level(lint.LEVEL_ERROR))} 个是建议[/dim]"
        )
    if not report.ok:
        raise typer.Exit(code=1)


@app.command("stats")
def stats() -> None:
    pages = _load()
    by_type: dict[str, int] = {}
    for page in pages:
        key = page.ptype or "（无类型）"
        by_type[key] = by_type.get(key, 0) + 1
    console.print(f"库：{config.VAULT_DIR}")
    console.print(f"共 [bold]{len(pages)}[/bold] 页")
    for key, count in sorted(by_type.items(), key=lambda kv: -kv[1]):
        console.print(f"  {key:<6} {count}")


@app.command("serve")
def serve(
    host: str = typer.Option(
        "127.0.0.1", "--host", help="监听地址；只想自己看就留默认"
    ),
    port: int = typer.Option(8000, "--port", "-p", help="端口"),
    reload: bool = typer.Option(False, "--reload", help="改代码自动重启（开发用）"),
) -> None:
    """起 Web 单页：能问、能答、能看出处。"""
    try:
        import uvicorn
    except ImportError as exc:  # pragma: no cover
        console.print("[red]没装 uvicorn：`uv add uvicorn fastapi`[/red]")
        raise typer.Exit(code=1) from exc

    console.print(f"[dim]http://{host}:{port}[/dim]")
    uvicorn.run(
        "kb.web.main:app", host=host, port=port, reload=reload, log_level="warning"
    )


@app.command("mcp")
def mcp_cmd() -> None:
    """以 MCP server 方式跑（stdio），给 Claude Desktop / Cursor 这类客户端调。"""
    from .mcp_server import main as mcp_main

    mcp_main()


if __name__ == "__main__":
    app()
