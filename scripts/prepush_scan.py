"""推送前敏感词扫描：命中就阻止推送。

词表放在仓库根目录的 ``private-words.txt``（已在 .gitignore 里，绝不进仓库）。
没有这个词表就安静退出——公开克隆的人不受任何影响。

用法：
    python scripts/prepush_scan.py            # 扫全部被 git 跟踪的文件
    python scripts/prepush_scan.py --staged   # 只扫暂存区的改动
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORDS_FILE = ROOT / "private-words.txt"

# 这台机器的 git 是便携版，没进 PATH；按「环境变量 → PATH → 常见安装位置」找
GIT_CANDIDATES = (
    os.environ.get("GIT_EXECUTABLE"),
    "git",
    r"D:\work\tools\PortableGit\cmd\git.exe",
    r"C:\Program Files\Git\cmd\git.exe",
)

# 这些后缀是二进制，扫文本没有意义
BINARY_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".whl",
}
# 超过这个大小的文件跳过，避免把整个 lock 文件读进内存
MAX_BYTES = 2 * 1024 * 1024


def _git() -> str:
    """返回可执行的 git 路径；一个都找不到就报错退出。"""
    for candidate in GIT_CANDIDATES:
        if not candidate:
            continue
        found = shutil.which(candidate)
        if found:
            return found
    raise SystemExit("找不到 git：把 GIT_EXECUTABLE 设成 git.exe 的完整路径。")


def load_words() -> list[str]:
    """读词表：一行一个词，空行与 # 开头的行忽略。"""
    if not WORDS_FILE.is_file():
        return []
    words: list[str] = []
    for raw in WORDS_FILE.read_text(encoding="utf-8").splitlines():
        word = raw.strip()
        if word and not word.startswith("#"):
            words.append(word)
    return words


def tracked_files() -> list[str]:
    """git 跟踪的全部文件（相对仓库根的多级路径）。"""
    result = subprocess.run(
        [_git(), "ls-files"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return [line for line in result.stdout.splitlines() if line.strip()]


def staged_files() -> list[str]:
    """暂存区里新增或修改的文件。"""
    result = subprocess.run(
        [_git(), "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return [line for line in result.stdout.splitlines() if line.strip()]


def scan(files: list[str], words: list[str]) -> list[str]:
    """逐个文件逐行找词，返回 "文件:行号: 命中的词" 列表。"""
    hits: list[str] = []
    for rel in files:
        path = ROOT / rel
        if not path.is_file() or path.suffix.lower() in BINARY_SUFFIXES:
            continue
        if path.stat().st_size > MAX_BYTES:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for word in words:
                if word in line:
                    hits.append(f"{rel}:{lineno}: {word}")
    return hits


def main() -> int:
    parser = argparse.ArgumentParser(description="推送前敏感词扫描")
    parser.add_argument(
        "--staged", action="store_true", help="只扫暂存区，而不是全部跟踪文件"
    )
    args = parser.parse_args()

    words = load_words()
    if not words:
        print(f"没有找到词表 {WORDS_FILE.name}，跳过扫描。")
        return 0

    files = staged_files() if args.staged else tracked_files()
    hits = scan(files, words)
    if not hits:
        print(f"扫描 {len(files)} 个文件 × {len(words)} 个词：没有命中。")
        return 0

    print(f"发现 {len(hits)} 处敏感词，推送已阻止：", file=sys.stderr)
    for hit in hits:
        print(f"  {hit}", file=sys.stderr)
    print("改掉它们再推。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
