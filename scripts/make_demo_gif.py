"""把录屏截帧合成为 README 用的演示 GIF。

用法（需要 Pillow）：
    uv run --with pillow python scripts/make_demo_gif.py <帧目录> <输出文件>

约定：帧目录里是 f0000.png / f0001.png …（按文件名排序即为时间顺序）。

注意：屏幕静止时相邻帧几乎完全相同，直接交给 Pillow 保存会被折叠掉，
导致 GIF 播放速度比真实快很多。所以这里自己先做「相同帧合并 + 时长累加」，
保证每帧显示的时长之和等于真实时长。
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image

WIDTH = 820
FRAME_MS = 140  # 采集节奏约 7 帧/秒
COLORS = 96


def _same(a: Image.Image, b: Image.Image) -> bool:
    return a.tobytes() == b.tobytes()


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 2
    src = Path(argv[1])
    dst = Path(argv[2])
    files = sorted(src.glob("f*.png"))
    if not files:
        print(f"没找到帧：{src}")
        return 1

    frames: list[Image.Image] = []
    durations: list[int] = []
    for path in files:
        im = Image.open(path).convert("RGB")
        ratio = WIDTH / im.width
        im = im.resize((WIDTH, int(im.height * ratio)), Image.LANCZOS)
        im = im.convert("P", palette=Image.ADAPTIVE, colors=COLORS)
        if frames and _same(frames[-1], im):
            durations[-1] += FRAME_MS
            continue
        frames.append(im)
        durations.append(FRAME_MS)

    # GIF 的时长按 10ms 为单位，过短的单帧至少给 20ms，否则部分播放器会闪。
    durations = [max(20, d) for d in durations]

    dst.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(
        dst,
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        optimize=False,
        disposal=1,
    )
    size_mb = dst.stat().st_size / 1024 / 1024
    total_s = sum(durations) / 1000
    print(
        f"输入 {len(files)} 帧 → 合成 {len(frames)} 帧 / 共 {total_s:.1f}s"
        f" → {dst}（{size_mb:.2f} MB，宽 {frames[0].width}px）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
