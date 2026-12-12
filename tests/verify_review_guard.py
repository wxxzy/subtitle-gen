"""校验工作台未保存保护（R2）的后端链路。

验证：
  - dirty 同步：set_review_dirty 写入后端标志
  - 切换会话：dirty 且未 force 时返回 need_confirm，且 **不改写 _INIT**
  - force=True 重入：刷新 _INIT 并复位 dirty
  - closing 拦截：无 dirty 放行；有 dirty 返回 False 并由子线程触发 showCloseGuard；
    重复关闭不重复弹窗；force_closing 放行
  - force_close_review：先置放行标志再 destroy
"""

from __future__ import annotations

import os
import sys
import time
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import subgen.review as rv

FAIL = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(name)


class FakeWin:
    def __init__(self):
        self.gui = object()          # 视为已就绪，让 open_review 走刷新分支
        self.destroyed = False
        self.title = ""
        self.js = []
        self.loaded = ""

    def set_title(self, t):
        self.title = t

    def load_url(self, u):
        self.loaded = u

    def restore(self):
        pass

    def show(self):
        pass

    def focus(self):
        pass

    def destroy(self):
        # 设计契约：destroy 触发的 closing 回调必须已看到放行标志，
        # 顺序写反窗口就关不掉。在 destroy 被调用时快照，锁住时序。
        self.force_at_destroy = rv._REVIEW_FLAGS["force_closing"]
        self.destroyed = True

    def evaluate_js(self, js):
        self.js.append(js)
        return True   # 正常弹窗分支：不触发兜底 destroy，避免污染时序快照


class BoomWin(FakeWin):
    def evaluate_js(self, js):
        return False   # 必须走兜底分支，才能测到 destroy 失败后的回滚

    def destroy(self):
        self.force_at_destroy = rv._REVIEW_FLAGS["force_closing"]
        raise RuntimeError("boom")


def main() -> int:
    orig_init = dict(rv._INIT)
    orig_win = dict(rv._REVIEW_WIN)
    orig_flags = dict(rv._REVIEW_FLAGS)
    # 打桩日志：避免写盘延迟让关闭线程的时序断言变得不稳定
    log_patch = mock.patch.object(rv, "_review_log", new=lambda msg: None)
    log_patch.start()
    try:
        print("\n[dirty 同步]")
        api = rv.ReviewApi()
        api.set_review_dirty(True)
        check("set_review_dirty(True) -> 后端为 True", rv._REVIEW_FLAGS["dirty"] is True)
        api.set_review_dirty(False)
        check("set_review_dirty(False) -> 后端为 False", rv._REVIEW_FLAGS["dirty"] is False)

        print("\n[切换会话 need_confirm]")
        fake = FakeWin()
        rv._REVIEW_WIN["w"] = fake
        rv._REVIEW_WIN["created"] = True
        with rv._INIT_LOCK:
            rv._INIT.clear()
            rv._INIT.update({"videoPath": "sentinel.mp4"})
        api.set_review_dirty(True)
        r = rv.open_review("X:/nope.mp4")
        check("dirty 时返回 need_confirm", r.get("need_confirm") is True, repr(r))
        with rv._INIT_LOCK:
            kept = rv._INIT.get("videoPath")
        check("取消路径不改写 _INIT", kept == "sentinel.mp4", repr(kept))
        check("取消路径不刷新窗口", fake.loaded == "", repr(fake.loaded))

        r = rv.open_review("X:/nope.mp4", force=True)
        check("force=True -> ok", r.get("ok") is True, repr(r))
        with rv._INIT_LOCK:
            vp = rv._INIT.get("videoPath")
        check("force=True 刷新 _INIT", str(vp).replace("\\", "/").endswith("nope.mp4"), repr(vp))
        check("force=True 后 dirty 复位", rv._REVIEW_FLAGS["dirty"] is False)

        print("\n[closing 拦截]")
        check("无 dirty -> 放行", rv._on_review_closing() is True)
        api.set_review_dirty(True)
        check("有 dirty -> 拦截", rv._on_review_closing() is False)
        check("拦截后 close_pending=True", rv._REVIEW_FLAGS["close_pending"] is True)
        deadline = time.time() + 2
        while time.time() < deadline and not fake.js:
            time.sleep(0.02)
        check("子线程触发 showCloseGuard", bool(fake.js) and "showCloseGuard" in fake.js[0], repr(fake.js))
        n = len(fake.js)
        check("重复关闭 -> 再次拦截", rv._on_review_closing() is False)
        time.sleep(0.15)
        check("重复关闭不重复弹窗", len(fake.js) == n, repr(fake.js))

        api.review_close_cancelled()
        check("取消后 close_pending 复位", rv._REVIEW_FLAGS["close_pending"] is False)

        print("\n[弹窗失败兜底]")
        bad = FakeWin()
        bad.evaluate_js = lambda js: False     # 模拟旧缓存页面没有 showCloseGuard
        rv._REVIEW_FLAGS["dirty"] = True
        rv._REVIEW_FLAGS["force_closing"] = False
        rv._REVIEW_FLAGS["close_pending"] = True
        rv._popup_close_guard(bad)
        check("弹窗失败 -> 放行关闭", bad.destroyed is True, repr(bad.destroyed))
        check("弹窗失败 -> destroy 时已置 force_closing",
              getattr(bad, "force_at_destroy", None) is True)
        check("弹窗失败 -> 复位 pending", rv._REVIEW_FLAGS["close_pending"] is False)
        check("弹窗失败 -> 置 force_closing", rv._REVIEW_FLAGS["force_closing"] is True)

        rv._REVIEW_FLAGS["dirty"] = True
        rv._REVIEW_FLAGS["force_closing"] = False
        rv._REVIEW_FLAGS["close_pending"] = True
        boom = BoomWin()
        rv._popup_close_guard(boom)
        check("兜底 destroy 失败 -> 回滚 force_closing",
              rv._REVIEW_FLAGS["force_closing"] is False)
        check("兜底 destroy 已执行（快照为 True）",
              getattr(boom, "force_at_destroy", None) is True)

        print("\n[force_close_review]")
        rv._REVIEW_WIN["w"] = fake
        fake.force_at_destroy = None
        rv._REVIEW_FLAGS["force_closing"] = False
        rv._REVIEW_FLAGS["close_pending"] = False
        r = api.force_close_review()
        check("force_close_review -> ok", r.get("ok") is True, repr(r))
        check("destroy 时 force_closing 已为 True",
              fake.destroyed is True and getattr(fake, "force_at_destroy", None) is True)
        check("force_closing 下 closing 放行", rv._on_review_closing() is True)

        rv._on_review_closed()
        check("closed 复位窗口与标志",
              rv._REVIEW_WIN["w"] is None and rv._REVIEW_FLAGS["dirty"] is False
              and rv._REVIEW_FLAGS["force_closing"] is False)
    finally:
        log_patch.stop()
        rv._INIT.clear()
        rv._INIT.update(orig_init)
        rv._REVIEW_WIN.clear()
        rv._REVIEW_WIN.update(orig_win)
        rv._REVIEW_FLAGS.clear()
        rv._REVIEW_FLAGS.update(orig_flags)

    if FAIL:
        print(f"\n{len(FAIL)} 项失败：{', '.join(FAIL)}")
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
