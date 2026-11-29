"""全局配置：路径、模型、预算。

所有魔法数字集中在这里，改行为不用翻代码。
"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_VAULT = Path.home() / "vault"


def _load_dotenv(path: Path) -> None:
    """极简 .env 读取器：只认 KEY=VALUE 和 # 注释，已存在的环境变量不覆盖。

    不引 python-dotenv 是刻意的——只需要这十几行，少一个依赖。
    """
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


_load_dotenv(PROJECT_ROOT / ".env")

# --- 库与模型 ---
VAULT_DIR = Path(os.getenv("KB_VAULT") or DEFAULT_VAULT)
API_KEY = os.getenv("DEEPSEEK_API_KEY", "")
API_BASE = os.getenv("KB_API_BASE", "https://api.deepseek.com")
MODEL = os.getenv("KB_MODEL", "deepseek-chat")

# --- 检索与预算 ---
TOP_K = int(os.getenv("KB_TOP_K", "6"))
MAX_STEPS = int(os.getenv("KB_MAX_STEPS", "8"))
TEMPERATURE = float(os.getenv("KB_TEMPERATURE", "0.2"))
MAX_CONTEXT_CHARS = int(os.getenv("KB_MAX_CONTEXT_CHARS", "6000"))
SINGLE_PAGE_CHARS = int(os.getenv("KB_SINGLE_PAGE_CHARS", "1500"))

# --- 网络 ---
REQUEST_TIMEOUT = 60.0
MAX_RETRIES = 3

# --- 只读与系统目录（agent 不许改）---
READONLY_DIRS = ("10-原始资料",)
SYSTEM_DIRS = ("90-系统",)


def check() -> None:
    """启动前自检，缺东西就早点炸，别等跑到一半。"""
    if not API_KEY:
        raise RuntimeError(
            "没找到 DEEPSEEK_API_KEY。把 .env.example 复制成 .env 并填上 key。"
        )
    if not VAULT_DIR.is_dir():
        raise RuntimeError(f"库路径不存在：{VAULT_DIR}")
