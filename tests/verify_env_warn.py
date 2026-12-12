"""校验环境警示三态与任务栏闪烁降级（P4 / P2）。

验证：
  - 环境正常 -> ok=True、ffmpeg=True、device=cpu
  - 缺 ffmpeg -> ffmpeg=False，但 ok=True（这是「环境缺件」，不是「检测失败」）
  - FFmpeg 探测抛非 FFmpegNotFound -> ok=False + error 有内容，
    ffmpeg 保持 True（检测不出来不能误报成缺件，前端允许启动）
  - GPU 探测抛异常 -> 只影响 device 显示，ok 仍为 True
  - flash_taskbar 在任何环境下都不抛异常，且返回含 ok 的 dict
"""

from __future__ import annotations

import ctypes
import os
import sys
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import subgen.gui as g

FAIL = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(name)


class _OkFFmpeg:
    def __init__(self, *a, **k):
        pass


def _ok_gpu():
    return {"count": 0}


def _boom_ffmpeg(*a, **k):
    raise OSError("spawn failed")


def _missing_ffmpeg(*a, **k):
    raise g.FFmpegNotFound("ffmpeg not found")


def _boom_gpu():
    raise RuntimeError("gpu probe failed")


def run_case(ffmpeg, gpu):
    g.FFmpeg = ffmpeg
    g.gpu_summary = gpu
    return g.GuiApi().get_env()


def main() -> int:
    orig_ffmpeg, orig_gpu = g.FFmpeg, g.gpu_summary
    try:
        print("\n[get_env 三态]")
        env = run_case(_OkFFmpeg, _ok_gpu)
        check("正常 -> ok=True", env.get("ok") is True, str(env))
        check("正常 -> ffmpeg=True", env.get("ffmpeg") is True, str(env))
        check("正常 -> device=cpu", env.get("device") == "cpu", str(env))

        env = run_case(_missing_ffmpeg, _ok_gpu)
        check("缺 ffmpeg -> ffmpeg=False", env.get("ffmpeg") is False, str(env))
        check("缺 ffmpeg -> ok 仍为 True", env.get("ok") is True, str(env))

        env = run_case(_boom_ffmpeg, _ok_gpu)
        check("检测抛异常 -> ok=False", env.get("ok") is False, str(env))
        check("检测抛异常 -> error 非空", bool(env.get("error")), str(env))
        check("检测抛异常 -> 不误报缺件", env.get("ffmpeg") is True, str(env))

        env = run_case(_OkFFmpeg, _boom_gpu)
        check("GPU 探测异常 -> ok 仍为 True", env.get("ok") is True, str(env))

        print("\n[flash_taskbar 分支]")
        api = g.GuiApi()

        def call_with(user32=None, raise_on_user32=False, platform="win32"):
            class FakeWindll:
                def __init__(self):
                    pass

                @property
                def user32(self):
                    if raise_on_user32:
                        raise RuntimeError("windll unavailable")
                    return user32

            with mock.patch.object(g.GuiApi, "_log_error", new=lambda self, msg: None), \
                 mock.patch.object(sys, "platform", platform), \
                 mock.patch.object(ctypes, "windll", FakeWindll(), create=True):
                return api.flash_taskbar()

        class FakeUser32:
            def __init__(self, title=None, flash_ok=1):
                self._title = title
                self._flash_ok = flash_ok

            def GetWindowTextLengthW(self, hwnd):
                return len(self._title or "")

            def GetWindowTextW(self, hwnd, buf, n):
                s = self._title or ""
                for i, ch in enumerate(s):
                    buf[i] = ch
                return len(s)

            def EnumWindows(self, cb, lparam):
                if self._title is not None:
                    cb(0x1234, 0)
                return 1

            def FlashWindowEx(self, ptr):
                return self._flash_ok

        r = call_with(platform="linux")
        check("非 Windows -> 静默 not-windows",
              r.get("ok") is False and r.get("reason") == "not-windows", repr(r))

        r = call_with(FakeUser32(title=None))
        check("找不到窗口 -> 静默 window-not-found",
              r.get("ok") is False and r.get("reason") == "window-not-found", repr(r))

        r = call_with(raise_on_user32=True)
        check("调用抛异常 -> 静默且带原因",
              r.get("ok") is False and "RuntimeError" in (r.get("reason") or ""), repr(r))

        r = call_with(FakeUser32(title="subgen · 字幕生成"))
        check("找到窗口 -> ok=True", r.get("ok") is True, repr(r))

        r = call_with(FakeUser32(title="subgen", flash_ok=0))
        check("FlashWindowEx 失败 -> flash-failed",
              r.get("ok") is False and r.get("reason") == "flash-failed", repr(r))
    finally:
        g.FFmpeg, g.gpu_summary = orig_ffmpeg, orig_gpu

    if FAIL:
        print(f"\n{len(FAIL)} 项失败：{', '.join(FAIL)}")
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
