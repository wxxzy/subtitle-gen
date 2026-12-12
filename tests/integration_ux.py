"""UX 交互优化（adhoc-ux-interaction）集成测试。

覆盖 requirements.md 的验收清单：
  - 后端可自动化项：R1/R2/R5/P1/P2/P4/P5（真实调用或假依赖）
  - 界面项：E1/E2/E3/R3/R4/P3/P4/R5/R6/E5/I1（静态校验控件与绑定；
    交互点验见 test-cases.md 的人工清单）
  - P1 额外跑一次真实 ffmpeg 合成（临时生成 3 秒视频），验证进度回调与产物

跑法：python tests/integration_ux.py
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import threading
import time
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import subgen.gui as gui
import subgen.review as rv
from subgen.audio import FFmpeg, progress_percent, progress_seconds

FAIL = []
SKIP = []
PASS = 0


def check(cid: str, title: str, cond: bool, note: str = "") -> None:
    global PASS
    if cond:
        PASS += 1
        print(f"  PASS  [{cid}] {title}")
    else:
        FAIL.append(f"{cid} {title}")
        print(f"  FAIL  [{cid}] {title}" + (f"   {note}" if note else ""))


def skip(cid: str, title: str, note: str = "") -> None:
    SKIP.append(f"{cid} {title}")
    print(f"  SKIP  [{cid}] {title}" + (f"   {note}" if note else ""))


def read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


# ---------------------------------------------------------------- 界面静态校验

def static_checks() -> None:
    idx = read("webui/index.html")
    rev = read("webui/review.html")
    gp = read("subgen/gui.py")
    gm = read("subgen/gui_main.py")
    rp = read("subgen/review.py")

    print("\n[R1 失败任务重试]")
    check("R1.1", "失败行有重试按钮与事件绑定",
          "data-re" in idx and "retry" in idx and "file_exists" in idx)
    check("R1.1b", "updateRunBtn 允许失败行重跑",
          "f.status !== 'done'" in idx)
    check("R1.3", "重试前调用 file_exists 校验",
          "api.file_exists" in idx and "def file_exists" in gp)

    print("\n[R2 工作台防丢（界面接线）]")
    check("R2.1", "三选一弹层控件齐全",
          all(k in rev for k in ("showCloseGuard", "cgSave", "cgDiscard", "cgCancel")))
    check("R2.5", "保存并关闭逐轨保存并汇总失败",
          "closeGuardSave" in rev and "dirtyTracks" in rev and "保存失败" in rev)
    check("R2.6", "切换会话带 need_confirm 确认与 force 重入",
          "need_confirm" in idx and "openReviewWithConfirm" in idx and "call(true)" in idx)

    print("\n[R3 / R4 危险操作确认]")
    check("R3.1", "清空队列走 confirmDialog 且带文件数",
          "confirmDialog" in idx and "清空" in idx and "S.queue.length" in idx)
    check("R3.2", "队列为空时清空不弹确认",
          "if (!S.queue.length)" in idx or "!S.queue.length" in idx)
    check("R4.1", "恢复默认走 confirmDialog",
          "btnResetSet" in idx and "恢复默认" in idx and "confirmDialog" in idx)

    print("\n[R5 运行中关闭主窗口]")
    check("R5.1", "closing 拦截已注册且只在子线程弹窗",
          "events.closing" in gm and "showCloseConfirm" in gm and "Thread" in gm)
    check("R5.2", "取消与停止等待接口齐全",
          all(k in idx for k in ("showCloseConfirm", "cancel_and_wait", "close_cancelled")))
    check("R5.3", "quit_app 先置放行标志再 destroy",
          "def quit_app" in gp and "_quitting = True" in gp)

    print("\n[P1 合成进度 / P5 打开目录（界面接线）]")
    check("P1.1", "工作台轮询 render_progress 并显示阶段/百分比/用时",
          "render_progress" in rev and "startRenderPoll" in rev and "已用" in rev)
    check("P1.3", "合成期间按钮禁用、结束恢复",
          "btn.disabled = true; btn.textContent = '合成中…'" in rev
          and "btn.disabled = false; btn.textContent = '按此样式合成视频'" in rev)
    check("P1.4", "成功后显示路径并提供打开输出目录",
          "stOpenOut" in rev and "reveal_strict" in rev)
    check("P1.5", "失败显示原因并恢复按钮",
          "合成失败：' + ((r && r.error)" in rev)

    print("\n[P2 任务栏闪烁 / P3 日志角标 / P4 环境警示]")
    check("P2.1", "onJobDone 非前台且非取消时闪烁",
          "flash_taskbar" in idx and "!r.cancelled" in idx)
    check("P3.1", "日志按钮含角标元素且独立计数",
          "logBadge" in idx and "errBadge" in idx and "LOG_MAX" in idx)
    check("P3.2", "展开日志清零角标",
          "errBadge = 0" in idx)
    check("P4.1", "顶栏环境警示与开始按钮联动",
          "envWarn" in idx and "envOk" in idx and "缺少 ffmpeg" in idx)
    check("P4.2", "检测失败不误报缺件",
          "环境检测失败" in idx and "env.ok === false" in idx)
    check("P4.3", "get_env 三态字段",
          '"ok"' in gp and '"error"' in gp and "FFmpegNotFound" in gp)

    print("\n[E1 快捷键 / E2 预览入口 / E3 死按钮]")
    check("E1.1", "Ctrl+O 打开文件",
          "ctrlKey" in idx and "key.toLowerCase() === 'o'" in idx)
    check("E1.2", "Ctrl+Enter 开始生成",
          "key === 'Enter'" in idx and "btnRun" in idx)
    check("E1.3", "Esc 运行中触发停止且输入控件内不触发",
          "key === 'Escape'" in idx and "S.running" in idx and "typing" in idx)
    check("E2.1", "已完成行常显预览并做行级缓存",
          "data-pv" in idx and "f.preview" in idx)
    check("E3.1", "设置齿轮按钮已移除",
          "btnSettings" not in idx)

    print("\n[R6 批量纠错 / E5 搜索 / I1 右栏两行]")
    check("R6.1", "批量纠错入口与整体撤销",
          "btnFix" in rev and "applyFixups" in rev and "tlPushHist" in rev)
    check("R6.2", "格式错误或空输入不替换",
          "格式不对" in rev and "没有找到需要替换的内容" in rev)
    check("E5.1", "搜索框按当前轨过滤并显示匹配计数",
          "cueSearch" in rev and "S.search" in rev and "匹配" in rev)
    check("E5.2", "Ctrl+F 聚焦、Esc 清空、输入控件屏蔽播放键",
          "key.toLowerCase() === 'f'" in rev and "searchEl.blur()" in rev
          and "ae.tagName === 'INPUT'" in rev)
    check("I1.1", "右栏头部拆为信息/操作两行",
          "rh-main" in rev and "rh-acts" in rev)


# ---------------------------------------------------------------- 后端行为

def backend_checks() -> None:
    print("\n[R1 后端：文件存在性]")
    api = gui.GuiApi()
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "a.srt")
        open(p, "w", encoding="utf-8").write("1\n00:00:00,000 --> 00:00:01,000\n你好\n")
        check("R1.2", "存在的文件 -> True", api.file_exists(p) is True)
        check("R1.3b", "缺失文件 -> False", api.file_exists(os.path.join(d, "no.mp4")) is False)

    print("\n[R2 后端：dirty / need_confirm / closing / force]")
    orig_init, orig_win, orig_flags = dict(rv._INIT), dict(rv._REVIEW_WIN), dict(rv._REVIEW_FLAGS)

    class FakeWin:
        gui = object()

        def __init__(self):
            self.js = []
            self.destroyed = False
            self.force_at_destroy = None

        def set_title(self, t):
            pass

        def load_url(self, u):
            pass

        def restore(self):
            pass

        def show(self):
            pass

        def focus(self):
            pass

        def evaluate_js(self, js):
            self.js.append(js)
            return True

        def destroy(self):
            self.force_at_destroy = rv._REVIEW_FLAGS["force_closing"]
            self.destroyed = True

    try:
        r = rv.ReviewApi()
        r.set_review_dirty(True)
        check("R2.4", "dirty 同步到后端", rv._REVIEW_FLAGS["dirty"] is True)
        fake = FakeWin()
        rv._REVIEW_WIN["w"] = fake
        rv._REVIEW_WIN["created"] = True
        with rv._INIT_LOCK:
            rv._INIT.clear()
            rv._INIT.update({"videoPath": "sentinel.mp4"})
        res = rv.open_review("X:/nope.mp4")
        check("R2.6b", "dirty 时返回 need_confirm", res.get("need_confirm") is True, repr(res))
        with rv._INIT_LOCK:
            kept = rv._INIT.get("videoPath")
        check("R2.6c", "取消路径不改写会话", kept == "sentinel.mp4", repr(kept))
        res = rv.open_review("X:/nope.mp4", force=True)
        check("R2.6d", "force=True 重入成功", res.get("ok") is True, repr(res))
        r.set_review_dirty(False)
        check("R2.3", "无 dirty 关闭放行", rv._on_review_closing() is True)
        r.set_review_dirty(True)
        check("R2.1b", "有 dirty 关闭被拦截", rv._on_review_closing() is False)
        deadline = time.time() + 2
        while time.time() < deadline and not fake.js:
            time.sleep(0.02)
        check("R2.1c", "子线程触发三选一弹层",
              bool(fake.js) and "showCloseGuard" in fake.js[0], repr(fake.js))
        r.review_close_cancelled()
        check("R2.2b", "取消后守门复位", rv._REVIEW_FLAGS["close_pending"] is False)
        res = r.force_close_review()
        check("R2.2c", "放弃关闭先置位再 destroy",
              res.get("ok") is True and fake.force_at_destroy is True)
    finally:
        with rv._INIT_LOCK:
            rv._INIT.clear()
            rv._INIT.update(orig_init)
        rv._REVIEW_WIN.clear()
        rv._REVIEW_WIN.update(orig_win)
        rv._REVIEW_FLAGS.clear()
        rv._REVIEW_FLAGS.update(orig_flags)

    print("\n[R5 后端：取消等待与放行]")
    api = gui.GuiApi()

    def worker(api_obj):
        api_obj._cancel.wait(5)

    t = threading.Thread(target=worker, args=(api,), daemon=True)
    api._job_thread = t
    t.start()
    res = api.cancel_and_wait(2.0)
    check("R5.4", "任务响应取消 -> ok 且未超时",
          res.get("ok") is True and res.get("timed_out") is False, repr(res))

    slow = gui.GuiApi()
    ts = threading.Thread(target=lambda: time.sleep(0.6), daemon=True)
    slow._job_thread = ts
    ts.start()
    with mock.patch.object(gui.GuiApi, "_log_error", new=lambda self, m: None):
        res = slow.cancel_and_wait(0.15)
    check("R5.5", "任务忽略取消 -> timed_out", res.get("timed_out") is True, repr(res))
    ts.join(2)

    fake = type("W", (), {"destroy": lambda self: None})()
    gui.set_window(fake)
    try:
        api2 = gui.GuiApi()
        check("R5.6", "首次拦截 True", api2.begin_close_guard() is True)
        check("R5.6b", "重复关闭不重复弹", api2.begin_close_guard() is False)
        api2.close_cancelled()
        check("R5.6c", "取消后可再次拦截", api2.begin_close_guard() is True)
        res = api2.quit_app()
        check("R5.6d", "quit_app 放行并置位",
              res.get("ok") is True and api2.is_quitting() is True)
    finally:
        gui.set_window(None)

    print("\n[P2 任务栏闪烁降级]")
    with mock.patch.object(gui.GuiApi, "_log_error", new=lambda self, m: None):
        r = gui.GuiApi().flash_taskbar()
    check("P2.2", "失败也静默返回 dict", isinstance(r, dict) and "ok" in r, repr(r))

    print("\n[P4 环境三态]")
    class OkFF:
        def __init__(self, *a, **k):
            pass

    def raise_ff(*a, **k):
        raise OSError("boom")

    def missing_ff(*a, **k):
        raise gui.FFmpegNotFound("未检测到 ffmpeg：winget install Gyan.FFmpeg")

    orig_ff, orig_gpu = gui.FFmpeg, gui.gpu_summary
    try:
        gui.FFmpeg = missing_ff
        gui.gpu_summary = lambda: {"count": 0}
        env = gui.GuiApi().get_env()
        check("P4.4", "缺 ffmpeg -> ffmpeg=False 且带安装指引",
              env.get("ffmpeg") is False and "winget" in (env.get("error") or ""), repr(env))
        gui.FFmpeg = raise_ff
        env = gui.GuiApi().get_env()
        check("P4.5", "检测异常 -> ok=False 且不误报缺件",
              env.get("ok") is False and env.get("ffmpeg") is True, repr(env))
        gui.FFmpeg = OkFF
        env = gui.GuiApi().get_env()
        check("P4.6", "正常 -> ok=True", env.get("ok") is True, repr(env))
    finally:
        gui.FFmpeg, gui.gpu_summary = orig_ff, orig_gpu

    print("\n[P5 严格打开目录]")
    api = rv.ReviewApi()
    r = api.reveal_strict(os.path.join(ROOT, "tests", "no-such-output.mp4"))
    check("P5.1", "文件不存在 -> ok=False 不打开目录",
          r.get("ok") is False and "不存在" in (r.get("error") or ""), repr(r))
    with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as f:
        exist = f.name
    try:
        with mock.patch("subprocess.Popen") as popen:
            r = api.reveal_strict(exist)
        check("P5.2", "文件存在 -> explorer /select 且 ok",
              r.get("ok") is True and popen.called
              and "/select," in (popen.call_args[0][0] or []), repr(r))
    finally:
        try:
            os.unlink(exist)
        except OSError:
            pass


# ---------------------------------------------------------------- P1 真实合成

def real_render_check() -> None:
    print("\n[P1 真实合成：进度回调与产物]")
    try:
        ff = FFmpeg()
    except Exception as e:
        skip("P1.2b", "真实合成", f"ffmpeg 不可用：{e}")
        return

    with tempfile.TemporaryDirectory() as d:
        video = os.path.join(d, "in.mp4")
        gen = [ff.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
               "-f", "lavfi", "-i", "testsrc=size=320x240:rate=24",
               "-f", "lavfi", "-i", "sine=frequency=440",
               "-t", "3", "-pix_fmt", "yuv420p",
               "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", video]
        r = subprocess.run(gen, capture_output=True, text=True)
        if r.returncode != 0 or not os.path.isfile(video):
            skip("P1.2b", "真实合成", "无法生成测试视频（缺 libx264）")
            return

        srt = os.path.join(d, "in.srt")
        with open(srt, "w", encoding="utf-8") as f:
            f.write("1\n00:00:00,200 --> 00:00:01,200\n测试字幕\n\n"
                    "2\n00:00:01,400 --> 00:00:02,600\n第二句\n")

        out = os.path.join(d, "out.mp4")
        events = []
        try:
            ff.burn(video, srt, out, max_height=0, codec="h264",
                    progress_cb=events.append)
        except Exception as e:
            check("P1.2b", "真实烧录成功", False, f"{type(e).__name__}: {e}")
            return

        pcts = [e.get("percent") for e in events if e.get("percent") is not None]
        check("P1.2b", "真实烧录产出文件",
              os.path.isfile(out) and os.path.getsize(out) > 0)
        check("P1.2c", "进度回调有数据且百分比合法",
              bool(events) and all(0.0 <= p <= 100.0 for p in pcts), repr(pcts[:5]))
        check("P1.6", "短视频进度能到 100%",
              bool(pcts) and max(pcts) >= 99.0, repr(pcts[-3:]))

        # render_video 状态机：入口 running、收尾 output/percent、早退复位
        cues = [{"start": 0.2, "end": 1.2, "text": "测试字幕"},
                {"start": 1.4, "end": 2.6, "text": "第二句"}]
        style = {"font": "Microsoft YaHei", "font_size": 30, "color": "#FFFFFF",
                 "bold": False, "outline": 2, "outline_color": "#000000",
                 "shadow": 1, "position": "bottom", "offset": 0, "margin": 0,
                 "render_max_height": 0, "render_codec": "h264",
                 "layers": {}}
        orig_init, orig_state = dict(rv._INIT), dict(rv._RENDER_STATE)
        try:
            with rv._INIT_LOCK:
                rv._INIT.clear()
                rv._INIT.update({"videoPath": video, "subPath": srt,
                                 "subPaths": [srt], "mediaType": "video"})
            api = rv.ReviewApi()
            res = api.render_video(style, cues)
            state = api.render_progress()
            check("P1.2d", "render_video 成功并返回路径",
                  res.get("ok") is True and os.path.isfile(res.get("path") or ""), repr(res))
            check("P1.4b", "成功后状态 running=False、100%、有输出路径",
                  state.get("running") is False and state.get("percent") == 100.0
                  and bool(state.get("output")), repr(state))
        finally:
            with rv._INIT_LOCK:
                rv._INIT.clear()
                rv._INIT.update(orig_init)
            with rv._RENDER_LOCK:
                rv._RENDER_STATE.clear()
                rv._RENDER_STATE.update(orig_state)


def main() -> int:
    static_checks()
    backend_checks()
    real_render_check()

    print("\n" + "=" * 64)
    print(f"通过 {PASS} | 失败 {len(FAIL)} | 跳过 {len(SKIP)}")
    if FAIL:
        print("失败项：\n  - " + "\n  - ".join(FAIL))
    if SKIP:
        print("跳过项：\n  - " + "\n  - ".join(SKIP))
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
