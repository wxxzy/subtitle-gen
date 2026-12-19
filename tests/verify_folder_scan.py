"""验证「添加文件夹」递归扫描子目录。

  - 顶层 + 多级子目录的媒体文件都能找到
  - 非媒体文件、隐藏文件排除
  - node_modules / .git 等缓存目录跳过
  - 深度与数量上限生效，避免扫大目录卡死
  - 非目录/空路径返回空
"""

from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from subgen.gui import GuiApi

FAIL: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(name)


def touch(path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"x")


def main() -> int:
    print("\n[folder scan · 递归子目录]")
    api = GuiApi()
    with tempfile.TemporaryDirectory() as d:
        touch(os.path.join(d, "top.mp4"))
        touch(os.path.join(d, "sub", "a.mkv"))
        touch(os.path.join(d, "sub", "deep", "b.wav"))
        touch(os.path.join(d, "sub", "readme.txt"))
        touch(os.path.join(d, ".hidden", "h.mp4"))
        touch(os.path.join(d, "node_modules", "pkg", "junk.mp4"))
        touch(os.path.join(d, ".git", "g.mp4"))

        got = api.list_media(d)
        names = [os.path.relpath(p, d).replace("\\", "/") for p in got]

        check("顶层文件", "top.mp4" in names, str(names))
        check("一层子目录", "sub/a.mkv" in names, str(names))
        check("多层子目录", "sub/deep/b.wav" in names, str(names))
        check("非媒体排除", not any(n.endswith(".txt") for n in names), str(names))
        check("隐藏目录排除", not any(n.startswith(".hidden/") for n in names), str(names))
        check(".git 排除", not any(n.startswith(".git/") for n in names), str(names))
        check("node_modules 排除",
              not any(n.startswith("node_modules/") for n in names), str(names))

        # 深度上限：第 9 层不应出现
        deep_rel = "/".join(f"d{i}" for i in range(9)) + "/deep.mp4"
        touch(os.path.join(d, deep_rel.replace("/", os.sep)))
        names2 = [os.path.relpath(p, d).replace("\\", "/") for p in api.list_media(d)]
        check("超深目录不扫描", deep_rel not in names2, str(names2[-5:]))

        # 明确关闭递归时只看顶层
        flat = [os.path.relpath(p, d).replace("\\", "/")
                for p in api.list_media(d, recursive=False)]
        check("关闭递归只看顶层", flat == ["top.mp4"], str(flat))

    check("空路径 -> []", api.list_media("") == [])
    check("不存在目录 -> []",
          api.list_media(os.path.join(tempfile.gettempdir(), "_no_such_dir_xyz")) == [])

    print("\n" + "=" * 56)
    if FAIL:
        print(f"失败 {len(FAIL)} 项：{', '.join(FAIL)}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
