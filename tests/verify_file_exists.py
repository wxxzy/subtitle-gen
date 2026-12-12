"""校验 GuiApi.file_exists —— 重试/重新生成前的源文件存在性判断（R1）。

验证：
  - 存在的文件返回 True           （重试正常放行）
  - 不存在的路径返回 False        （R1 异常场景：提示文件不存在、不启动任务）
  - 空路径返回 False              （防御性判空）
  - 目录返回 False                （必须是文件，目录不能作为媒体输入）
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from subgen.gui import GuiApi

FAIL = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(name)


def main() -> int:
    print("\n[file_exists]")
    api = GuiApi()
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "a.srt")
        with open(p, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,000 --> 00:00:01,000\n你好\n")

        check("存在的文件 -> True", api.file_exists(p) is True, str(api.file_exists(p)))
        check("不存在的路径 -> False", api.file_exists(os.path.join(d, "missing.mp4")) is False)
        check("空路径 -> False", api.file_exists("") is False)
        check("None -> False", api.file_exists(None) is False)  # type: ignore[arg-type]
        check("目录 -> False", api.file_exists(d) is False)

    if FAIL:
        print(f"\n{len(FAIL)} 项失败：{', '.join(FAIL)}")
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
