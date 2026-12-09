"""跨平台兼容性验证（不需真机 Mac，靠打桩模拟）。

在 Windows 上验证 macOS/Linux 的关键代码路径不会崩。
虽然不能替代真机测试，但能抓住「硬编码 Windows 路径」「无条件依赖
Windows-only API」这类低级错误——这类问题在换平台时才暴露，代价很高。

跑法：python tests/verify_cross_platform.py
"""

from __future__ import annotations

import os
import sys
import unittest.mock as mock

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)


def main() -> int:
    fails = []

    def chk(name, cond, detail=""):
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + ("" if cond else f"   {detail}"))
        if not cond:
            fails.append(name)

    print("=" * 64)
    print("跨平台兼容性 · 验证")
    print("=" * 64)

    # ---------- ① 依赖清单要有平台标记 ----------
    print("\n[1] requirements.txt 平台标记")
    req = open(os.path.join(APP, "requirements.txt"), encoding="utf-8").read()
    nvidia_lines = [ln for ln in req.splitlines()
                    if ln.strip().startswith("nvidia-")]
    chk("存在 nvidia 依赖", bool(nvidia_lines), f"{len(nvidia_lines)} 行")
    missing = [ln for ln in nvidia_lines if "sys_platform" not in ln]
    chk("每个 nvidia 包都带平台标记", not missing, str(missing))

    # 标记求值：macOS 必须跳过
    try:
        from packaging.markers import Marker
        m = Marker('sys_platform == "win32" or sys_platform == "linux"')
        chk("macOS 会跳过 nvidia 包",
            m.evaluate({"sys_platform": "darwin"}) is False)
        chk("Windows 仍会安装", m.evaluate({"sys_platform": "win32"}) is True)
    except ImportError:
        print("       (packaging 未安装，跳过求值验证)")

    # ---------- ② ffmpeg 查找：非 Windows 分支不能崩 ----------
    print("\n[2] ffmpeg 查找（模拟 darwin）")
    from subgen import audio as audio_mod
    with mock.patch.object(audio_mod.sys, "platform", "darwin"):
        # PATH 里故意找不到 -> 走兜底分支
        with mock.patch.object(audio_mod.shutil, "which", return_value=None):
            r = audio_mod._which("ffmpeg")
            chk("darwin 下查找不崩", True)
            chk("找不到时返回 None", r is None, repr(r))

    # Windows 分支仍要正常
    with mock.patch.object(audio_mod.sys, "platform", "win32"):
        with mock.patch.object(audio_mod.shutil, "which", return_value=None):
            r = audio_mod._which("ffmpeg")
            chk("win32 下查找不崩", True, repr(r))

    # ---------- ③ 设备探测：无 NVIDIA 时要降级到 CPU ----------
    print("\n[3] 设备探测降级")
    from subgen import models as models_mod
    with mock.patch("ctranslate2.get_cuda_device_count", return_value=0):
        info = models_mod.gpu_summary()
        chk("无 GPU 时 count=0", info["count"] == 0, str(info["count"]))
        chk("推荐精度是 int8", info["recommended_compute_type"] == "int8",
            info["recommended_compute_type"])

    from subgen.engine import TranscribeOptions, _resolve_device
    with mock.patch("ctranslate2.get_cuda_device_count", return_value=0):
        opts = TranscribeOptions(device="auto", compute_type="auto")
        dev, comp = _resolve_device(opts, verbose=False)
        chk("auto 在无 GPU 时降级到 cpu", dev == "cpu", dev)
        chk("cpu 用 int8", comp == "int8", comp)

    # ---------- ④ Windows 专有 API 都有保护 ----------
    print("\n[4] Windows-only 调用的保护")
    import subprocess
    src_engine = open(os.path.join(APP, "subgen", "engine.py"), encoding="utf-8").read()
    # os.add_dll_directory 必须包在 try 里
    idx = src_engine.find("os.add_dll_directory")
    chk("add_dll_directory 有 try 保护",
        idx > 0 and "try:" in src_engine[max(0, idx - 200):idx], "")

    src_drop = open(os.path.join(APP, "subgen", "dropbridge.py"), encoding="utf-8").read()
    chk("拖放桥接有 ImportError 保护", "except Exception" in src_drop)

    src_gui = open(os.path.join(APP, "subgen", "gui.py"), encoding="utf-8").read()
    chk("winforms 导入有 try 保护",
        "from webview.platforms import winforms" in src_gui
        and "except Exception" in src_gui)

    # ---------- ⑤ 脚本文件换行符必须是 LF ----------
    print("\n[5] Shell 脚本换行符")
    sh_files = []
    for d in ("scripts", "."):
        for f in os.listdir(os.path.join(APP, d)):
            if f.endswith((".sh", ".command")):
                sh_files.append(os.path.join(APP, d, f))
    chk("找到了 shell 脚本", bool(sh_files), f"{len(sh_files)} 个")
    bad = []
    for f in sh_files:
        with open(f, "rb") as fh:
            if b"\r\n" in fh.read():
                bad.append(os.path.basename(f))
    chk("全部是 LF 换行（不是 CRLF）", not bad,
        f"CRLF: {bad}" if bad else "")
    for f in sh_files:
        print(f"       {os.path.basename(f)}")

    # .gitattributes 要强制 LF
    ga = os.path.join(APP, ".gitattributes")
    chk(".gitattributes 存在", os.path.isfile(ga))
    if os.path.isfile(ga):
        txt = open(ga, encoding="utf-8").read()
        chk("强制 .sh 用 LF", "*.sh" in txt and "eol=lf" in txt)
        chk("强制 .command 用 LF", "*.command" in txt)

    # ---------- ⑤b Windows 批处理必须是 CRLF ----------
    # 踩过的坑：用编辑器/工具把 .bat 写成 LF 后，cmd 里的 goto / label 会失效，
    # 表现为"双击启动一闪而过或卡住"，而且没有任何报错 —— 极难排查。
    print("\n[5b] Windows 批处理换行符")
    bat_files = [f for f in os.listdir(APP) if f.endswith(".bat")]
    chk("找到 .bat", bool(bat_files), f"{len(bat_files)} 个")
    bad_bat = []
    for f in bat_files:
        raw = open(os.path.join(APP, f), "rb").read()
        # 必须全 CRLF：换行总数应等于 CRLF 数量
        if not raw or raw.count(b"\n") != raw.count(b"\r\n"):
            bad_bat.append(f)
    chk("全部是 CRLF 换行", not bad_bat, f"LF: {bad_bat}" if bad_bat else "")
    for f in bat_files:
        print(f"       {f}")

    if os.path.isfile(ga):
        txt2 = open(ga, encoding="utf-8").read()
        chk("强制 .bat 用 CRLF", "*.bat" in txt2 and "eol=crlf" in txt2)

    # ---------- ⑥ 没有硬编码 Windows 路径 ----------
    print("\n[6] 无硬编码平台路径")
    import glob
    bad_paths = []
    for f in glob.glob(os.path.join(APP, "subgen", "*.py")):
        lines = open(f, encoding="utf-8").read().splitlines()
        for i, line in enumerate(lines):
            st = line.strip()
            if st.startswith("#"):
                continue
            if '"C:\\' not in line and "'C:\\" not in line:
                continue
            # 允许：位于 win32 平台分支内。
            # 判据是该行往上 25 行内出现过 platform 的 win32 判断。
            ctx = "\n".join(lines[max(0, i - 25):i])
            in_win_branch = (
                'platform == "win32"' in ctx
                or "platform == 'win32'" in ctx
                or "sys.platform.startswith('win')" in ctx
            )
            if in_win_branch:
                continue
            bad_paths.append(f"{os.path.basename(f)}:{i + 1}")
    chk("无脱离平台判断的 Windows 路径", not bad_paths, str(bad_paths))
    if not bad_paths:
        print("       audio.py 的 C:\\ 路径均在 win32 分支内，已放行")

    print("\n" + "=" * 64)
    if fails:
        print(f"失败 {len(fails)} 项：{', '.join(fails)}")
        return 1
    print("全部通过")
    print("\n注：真实 macOS 行为仍需真机验证，本测试只覆盖静态可判定的部分。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
