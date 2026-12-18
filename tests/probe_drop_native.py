"""真机探针：模拟 OS 拖放，验证 pywebview 原生 DOM drop 通道能拿到真实路径。

为什么要真机测：原生通道依赖 WebView2 的 FilesDropped 回传，`pywebviewFullPath`
只有真实的 OS 拖放（CoreWebView2File）才有，JS 合成 DragEvent 测不出来。

流程：
  1. pywebview 开一个窗口，加载最小页面（整页可放），挂 gui_main._bind_native_drop
  2. 后台线程用 WinForms 开一个拖源小窗体，鼠标按下触发 DoDragDrop 拖出临时文件
  3. 用 user32 模拟鼠标移动/松开，把文件拖进 pywebview 窗口客户区中心
  4. 断言 Python 回调收到完整路径（带目录，不是只有文件名）

跑法：python tests/probe_drop_native.py
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import os
import sys
import tempfile
import threading
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
import webview  # noqa: E402

from subgen.gui_main import _bind_native_drop  # noqa: E402

OUT = os.path.join(APP, "out", "drop_native_probe.json")
TITLE = "drop-probe-subgen"

PROBE_HTML = """<!doctype html>
<html><head><meta charset="utf-8"><title>drop probe</title>
<style>html,body{margin:0;height:100%}#drop{width:100%;height:100%;background:#dfe8f5}</style>
</head><body><div id="drop">drop here</div>
<script>
  // 模拟正式页面：只 preventDefault，不 stopPropagation（原生通道要求冒泡到 document）
  ['dragenter','dragover','drop'].forEach(t =>
    document.addEventListener(t, e => e.preventDefault()));
</script>
</body></html>
"""


def _find_window(title_hint: str):
    u = ctypes.windll.user32
    hit = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
    def _cb(hwnd, _l):
        n = u.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            if title_hint in buf.value.lower():
                hit.append(hwnd)
                return False
        return True

    u.EnumWindows(_cb, 0)
    return hit[0] if hit else None


def _client_center_screen(hwnd):
    u = ctypes.windll.user32
    pt = wt.POINT(0, 0)
    rc = wt.RECT(0, 0, 0, 0)
    u.GetClientRect(hwnd, ctypes.byref(rc))
    pt.x = (rc.right - rc.left) // 2
    pt.y = (rc.bottom - rc.top) // 2
    u.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y


def _drag_source(target_xy, file_path, result, ready_evt):
    """STA 线程：WinForms 拖源窗体，按下后 DoDragDrop。"""
    import clr  # type: ignore
    clr.AddReference("System.Windows.Forms")
    clr.AddReference("System.Drawing")
    from System import Array, String  # type: ignore
    from System.Drawing import Point, Size  # type: ignore
    import System.Windows.Forms as WF  # type: ignore

    form = WF.Form()
    form.Text = "drop-src"
    form.StartPosition = WF.FormStartPosition.Manual
    form.Location = Point(40, 120)
    form.Size = Size(220, 160)
    form.TopMost = True

    data = WF.DataObject()
    data.SetData(WF.DataFormats.FileDrop, Array[String]([file_path]))

    def on_shown(sender, e):
        ready_evt.set()

    def on_mouse_down(sender, e):
        if e.Button != WF.MouseButtons.Left:
            return
        result["drag_started"] = True
        try:
            # 阻塞直到拖放结束（鼠标松开或取消）
            form.DoDragDrop(data, WF.DragDropEffects.Copy)
        except Exception as ex:
            result["drag_error"] = f"{type(ex).__name__}: {ex}"
        finally:
            result["drag_ended"] = True
            try:
                form.Close()
            except Exception:
                pass

    form.Shown += on_shown
    form.MouseDown += on_mouse_down
    try:
        WF.Application.Run(form)
    except Exception as ex:
        result["form_error"] = f"{type(ex).__name__}: {ex}"


def _mouse_worker(target_xy, ready_evt, result):
    """模拟鼠标：在拖源窗体按下 → 分步移动到目标 → 松开。"""
    u = ctypes.windll.user32
    if not ready_evt.wait(20):
        result["mouse_error"] = "拖源窗体未显示"
        return
    time.sleep(0.4)
    # 拖源窗体中心（Location 40,120 + 客户区中心约 110,80）
    sx, sy = 150, 200
    u.SetCursorPos(sx, sy)
    time.sleep(0.15)
    u.mouse_event(0x0002, 0, 0, 0, 0)   # LEFTDOWN
    time.sleep(0.25)
    tx, ty = target_xy
    steps = 24
    for i in range(1, steps + 1):
        x = int(sx + (tx - sx) * i / steps)
        y = int(sy + (ty - sy) * i / steps)
        u.SetCursorPos(x, y)
        u.mouse_event(0x0001, 0, 0, 0, 0)  # MOUSEEVENTF_MOVE（触发鼠标消息）
        time.sleep(0.03)
    time.sleep(0.6)
    u.mouse_event(0x0004, 0, 0, 0, 0)   # LEFTUP
    result["mouse_done"] = True


def main() -> int:
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    try:
        os.remove(OUT)
    except OSError:
        pass

    tmpdir = tempfile.mkdtemp(prefix="drop_probe_")
    probe_file = os.path.join(tmpdir, "拖放测试.mp4")
    with open(probe_file, "wb") as f:
        f.write(b"\x00" * 2048)

    page = os.path.join(tmpdir, "probe.html")
    with open(page, "w", encoding="utf-8") as f:
        f.write(PROBE_HTML)

    result = {"expect": probe_file, "received": [], "logs": []}

    def log(msg):
        result["logs"].append(str(msg))

    window = webview.create_window(
        TITLE, page, width=620, height=520, x=700, y=120,
        background_color="#dfe8f5", on_top=True,
    )
    _bind_native_drop(window, lambda paths: result["received"].extend(paths), log=log)

    def _same(a: str, b: str) -> bool:
        try:
            return os.path.samefile(a, b)
        except OSError:
            return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))

    def _finish(res):
        try:
            with open(OUT, "w", encoding="utf-8") as f:
                json.dump(res, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        rec = res.get("received") or []
        full = next((p for p in rec if _same(p, probe_file)), None)
        checks = [
            ("原生拖放已挂接", any("已挂接" in str(x) for x in res.get("logs") or [])),
            ("模拟拖源已启动", res.get("drag_started") is True),
            ("拖放流程正常结束", res.get("drag_ended") is True and not res.get("drag_error")
             and not res.get("mouse_error") and not res.get("form_error") and not res.get("error")),
            ("Python 收到完整真实路径", full is not None),
            ("路径带目录（不是只有文件名）",
             full is not None and bool(os.path.dirname(full))),
        ]
        print("=" * 62)
        print("真机拖放探针（pywebview 原生 DOM drop）")
        print("=" * 62)
        bad = 0
        for name, ok in checks:
            print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"   recv={rec!r}"))
            if not ok:
                bad += 1
        if bad:
            print("  详情：" + json.dumps(res, ensure_ascii=False)[:800])
        else:
            print(f"  收到路径：{full}")
        print("=" * 62)
        sys.stdout.flush()
        os._exit(0 if bad == 0 else 1)

    def driver():
        # 等页面 loaded + 原生拖放注册完成
        window.events.loaded.wait(15)
        time.sleep(1.5)
        hwnd = None
        for _ in range(40):
            hwnd = _find_window(TITLE)
            if hwnd:
                break
            time.sleep(0.25)
        if not hwnd:
            result["error"] = "找不到探针窗口"
            _finish(result)
            return
        u = ctypes.windll.user32
        u.SetForegroundWindow(hwnd)
        target = _client_center_screen(hwnd)
        result["target"] = list(target)

        ready_evt = threading.Event()
        src = threading.Thread(
            target=_drag_source, args=(target, probe_file, result, ready_evt),
            daemon=True, name="drag-src")
        src.start()
        m = threading.Thread(
            target=_mouse_worker, args=(target, ready_evt, result),
            daemon=True, name="mouse-sim")
        m.start()
        src.join(timeout=20)
        m.join(timeout=10)
        time.sleep(1.0)
        _finish(result)

    threading.Thread(target=driver, daemon=True, name="driver").start()
    webview.start(debug=False, private_mode=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
