"""Web 单页：把 agent 包一层 HTTP，演示「能问、能答、能看出处」。

为什么只有两个文件、不引前端框架：
这个页面的目的不是做产品，是让人**二十秒内看懂**这个项目在干什么。
所以后端只有两个接口，前端只有一个输入框 + 一屏答案，不打包、不引 CDN，
拔掉网线也能跑。

跑：`kb serve`（或 `uv run --directory . kb serve`），默认 http://127.0.0.1:8000
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

from .. import config, search
from ..agent import Agent
from ..fs import Vault
from ..tools import ToolBox

HERE = Path(__file__).resolve().parent
INDEX = HERE / "index.html"

app = FastAPI(title="kb-agent", docs_url=None, redoc_url=None)

# 空闲多久自动退出（秒）。0 = 永不退出。快捷方式起的是后台进程，
# 没人用时要自己收摊，不然会一直占着端口吃内存。
IDLE_SEC = int(os.environ.get("KB_WEB_IDLE_SEC", "1800"))
_last_seen = time.monotonic()


@app.middleware("http")
async def _touch(request, call_next):
    """任何请求（包括前端每分钟的心跳）都算「还在用」。"""
    global _last_seen
    _last_seen = time.monotonic()
    return await call_next(request)


def _idle_watchdog() -> None:
    while True:
        time.sleep(min(30, IDLE_SEC))
        if time.monotonic() - _last_seen > IDLE_SEC:
            print(f"[kb serve] {IDLE_SEC}s 没有访问，自动退出", flush=True)
            os._exit(0)


if IDLE_SEC > 0:
    threading.Thread(target=_idle_watchdog, daemon=True).start()

_pages: list[search.Page] | None = None
_vault_sig: tuple[int, int] = (-1, -1)


def _vault_signature() -> tuple[int, int]:
    """(页数, 最新 mtime_ns)：库里增删改页面后，这个值会变。"""
    vault = Vault()
    rels = vault.iter_pages()
    newest = 0
    for rel in rels:
        try:
            newest = max(newest, (vault.root / rel).stat().st_mtime_ns)
        except OSError:
            continue
    return len(rels), newest


def pages() -> list[search.Page]:
    """整个进程共一份页面索引（库才几十页，全量读进内存最省事）。

    每次请求先比一下库的「页数 + 最新 mtime」，变了就重读——
    否则用户改完页面刷新还是旧内容，只能重启服务。
    """
    global _pages, _vault_sig
    sig = _vault_signature()
    if _pages is None or sig != _vault_sig:
        _pages = search.load_pages(Vault())
        _vault_sig = sig
    return _pages


class AskIn(BaseModel):
    question: str
    steps: int = config.MAX_STEPS


@app.get("/")
def index() -> FileResponse:
    return FileResponse(INDEX, media_type="text/html; charset=utf-8")


@app.get("/api/ping")
def ping() -> JSONResponse:
    """前端心跳用：页面开着就每分钟敲一下，服务端据此知道「还有人用」。"""
    return JSONResponse({"ok": True})


@app.get("/api/stats")
def stats() -> JSONResponse:
    ps = pages()
    by_type: dict[str, int] = {}
    for p in ps:
        by_type[p.ptype or "未分类"] = by_type.get(p.ptype or "未分类", 0) + 1
    return JSONResponse(
        {"pages": len(ps), "by_type": by_type, "vault": str(config.VAULT_DIR)}
    )


@app.get("/api/page")
def page(rel: str = "", title: str = "") -> JSONResponse:
    """点出处展开原文。

    只在内存里的页面索引中查，绝不拿前端传的字符串去拼文件路径——
    这样既挡住了路径穿越，也保证「出处」永远是库里真实存在的笔记。
    """
    want_rel = (rel or "").strip().replace("\\", "/")
    want_title = (title or "").strip()
    ps = pages()
    found = None
    if want_rel:
        found = next((p for p in ps if p.rel.replace("\\", "/") == want_rel), None)
    if found is None and want_title:
        found = next((p for p in ps if p.title == want_title), None)
    if found is None and want_title:
        found = next((p for p in ps if Path(p.rel).stem == want_title), None)
    if found is None:
        return JSONResponse({"error": "库里没有这一页"}, status_code=404)
    body = found.body or ""
    return JSONResponse({"title": found.title, "rel": found.rel, "body": body[:20000]})


@app.post("/api/ask")
def ask(body: AskIn) -> JSONResponse:
    question = body.question.strip()
    if not question:
        return JSONResponse({"error": "问题不能为空"}, status_code=400)

    started = time.perf_counter()
    box = ToolBox(pages())
    run = Agent(box, max_steps=body.steps).run(question)

    # 顺手把检索命中也回给前端：让人看见「答案是从哪几页捞出来的」，
    # 而不是只相信一句带方括号的话。
    hits = search.search(pages(), question, k=3)

    return JSONResponse(
        {
            "answer": run.answer,
            "steps": run.steps,
            "tool_calls": run.tool_log,
            "truncated": run.truncated,
            "tokens_in": run.usage.prompt_tokens,
            "tokens_out": run.usage.completion_tokens,
            "elapsed_ms": round((time.perf_counter() - started) * 1000),
            "hits": [
                {"title": h.page.title, "rel": h.page.rel, "score": round(h.score, 2)}
                for h in hits
            ],
        }
    )
