"""安全文件层：库的读写只走这里。

三条硬规则：
1. `10-原始资料` 只读——原文是证据，任何人（包括 agent）都不能改；
2. 写盘一律「临时文件 + 原子 rename」，不会出现写一半的残页；
3. 默认 ``dry_run=True``，真写盘必须显式打开。
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from . import config


class Vault:
    """一个 Obsidian 库。所有路径都用相对库根的 posix 字符串表示。"""

    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root or config.VAULT_DIR).resolve()

    # ---------- 路径 ----------

    def _abs(self, rel: str) -> Path:
        rel = rel.replace("\\", "/").lstrip("/")
        path = (self.root / rel).resolve()
        if not str(path).startswith(str(self.root)):
            raise ValueError(f"路径越出库根：{rel}")
        return path

    @staticmethod
    def _norm(rel: str) -> str:
        return rel.replace("\\", "/").lstrip("/")

    def is_readonly(self, rel: str) -> bool:
        rel = self._norm(rel)
        return any(rel.startswith(d) for d in config.READONLY_DIRS)

    # ---------- 读 ----------

    def iter_pages(self) -> list[str]:
        """所有 markdown 页的相对路径（跳过 .obsidian 之类隐藏目录）。"""
        out: list[str] = []
        for path in self.root.rglob("*.md"):
            rel = path.relative_to(self.root).as_posix()
            if rel.startswith("."):
                continue
            if any(part.startswith(".") for part in rel.split("/")):
                continue
            out.append(rel)
        return sorted(out)

    def read(self, rel: str) -> str:
        return self._abs(rel).read_text(encoding="utf-8")

    # ---------- 写 ----------

    def write(self, rel: str, text: str, *, dry_run: bool = True) -> str:
        """返回一句人话描述，方便打印进日志。"""
        rel = self._norm(rel)
        if self.is_readonly(rel):
            raise PermissionError(f"只读区，拒绝写入：{rel}")
        if not rel.endswith(".md"):
            raise ValueError(f"只写 markdown：{rel}")

        target = self._abs(rel)
        old = target.read_text(encoding="utf-8") if target.is_file() else ""
        action = "新建" if not target.is_file() else "更新"
        if old == text:
            return f"跳过（内容未变）{rel}"

        if dry_run:
            return f"[dry-run] 将要{action} {rel}（{len(old)} → {len(text)} 字符）"

        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(target.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
        return f"{action} {rel}（{len(old)} → {len(text)} 字符）"
