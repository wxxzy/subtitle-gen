"""打包版的统一启动入口。

一个 bundle 里放两个 exe，共用同一份 _internal 依赖：
  - 字幕生成.exe        （无控制台）双击进 GUI
  - 字幕生成-命令行.exe  （带控制台）走 CLI，保留 stdout

靠 exe 文件名区分，避免维护两套 Analysis（CUDA 依赖 2GB，复制两遍太浪费）。
源码运行不受影响 —— 平时仍然用 python -m subgen.gui_main / subgen.cli。
"""

from __future__ import annotations

import os
import sys


def main() -> int:
    name = os.path.basename(sys.executable).lower()
    is_cli = ("命令行" in name) or "cli" in name
    # 打包后本文件是 PyInstaller 的顶层入口，没有包上下文 -> 只能用绝对导入。
    # subgen 包本身在 spec 的 pathex 与 hiddenimports 里，一定能解析到。
    if is_cli or (len(sys.argv) > 1 and sys.argv[1] == "--cli"):
        from subgen.cli import main as cli_main
        argv = list(sys.argv[1:])
        if argv and argv[0] == "--cli":
            argv.pop(0)
        return cli_main(argv)
    from subgen.gui_main import main as gui_main
    return gui_main()


if __name__ == "__main__":
    raise SystemExit(main())
