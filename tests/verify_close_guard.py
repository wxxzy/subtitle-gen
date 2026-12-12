"""校验运行中关闭主窗口的守门逻辑（R5）。

验证：
  - 无任务时 cancel_and_wait 立即返回，不等待
  - 任务响应取消 -> 等待后 ok=True 且线程已结束
  - 任务不响应取消 -> 超时返回 timed_out=True（调用方仍应退出，但必须留痕）
  - job_running 跟随线程存活状态
  - begin_close_guard 首次 True、重复 False；close_cancelled 复位后可再次弹
  - quit_app 先置 _quitting 再 destroy，closing 回调据此放行
"""

from __future__ import annotations

import os
import sys
import threading
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import subgen.gui as g

FAIL = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(name)


def make_worker(api, honor_cancel: bool, delay: float = 0.0) -> threading.Thread:
    def w():
        if honor_cancel:
            api._cancel.wait(5)
        else:
            time.sleep(delay)

    t = threading.Thread(target=w, daemon=True)
    api._job_thread = t
    t.start()
    return t


class FakeWindow:
    def __init__(self, api):
        self.api = api
        self.destroyed = False
        self.quitting_at_destroy = None

    def destroy(self):
        # 设计契约：必须先置 _quitting 再 destroy，否则 closing 回调会再次
        # 否决关闭、窗口关不掉。把时序锁进假窗口，改反了测试就红。
        self.quitting_at_destroy = self.api.is_quitting()
        self.destroyed = True


def main() -> int:
    print("\n[job_running / cancel_and_wait]")
    api = g.GuiApi()

    r = api.cancel_and_wait(0.5)
    check("无任务时 cancel_and_wait 立即 ok", r.get("ok") is True and r.get("timed_out") is False, repr(r))

    make_worker(api, honor_cancel=True)
    check("有任务时 job_running=True", api.job_running() is True)
    r = api.cancel_and_wait(2.0)
    check("任务响应取消 -> ok 且未超时", r.get("ok") is True and r.get("timed_out") is False, repr(r))
    check("任务响应取消 -> 线程已结束", api.job_running() is False)

    api2 = g.GuiApi()
    logs = []
    t = make_worker(api2, honor_cancel=False, delay=1.0)
    with mock.patch.object(g.GuiApi, "_log_error", new=lambda self, msg: logs.append(msg)):
        r = api2.cancel_and_wait(0.2)
    check("任务忽略取消 -> timed_out=True", r.get("ok") is False and r.get("timed_out") is True, repr(r))
    check("超时 -> 写入错误日志", any("超时" in m for m in logs), repr(logs))
    t.join(3)

    print("\n[关闭守门]")
    api3 = g.GuiApi()
    check("首次拦截 -> True", api3.begin_close_guard() is True)
    check("重复拦截 -> False（不重复弹窗）", api3.begin_close_guard() is False)
    api3.close_cancelled()
    check("取消后复位 -> 可再次拦截", api3.begin_close_guard() is True)

    print("\n[quit_app]")
    fake = FakeWindow(api3)
    g.set_window(fake)
    try:
        r = api3.quit_app()
        check("quit_app -> ok", r.get("ok") is True, repr(r))
        check("quit_app -> 窗口已 destroy", fake.destroyed is True)
        check("destroy 时 _quitting 已置位", fake.quitting_at_destroy is True)
    finally:
        g.set_window(None)

    api4 = g.GuiApi()
    r = api4.quit_app()
    check("无窗口时 quit_app -> ok=False", r.get("ok") is False, repr(r))
    check("无窗口时 quit_app -> 未置 _quitting", api4.is_quitting() is False)

    if FAIL:
        print(f"\n{len(FAIL)} 项失败：{', '.join(FAIL)}")
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
