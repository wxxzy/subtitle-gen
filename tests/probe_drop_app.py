"""真机端到端：正式界面 + 真实 GuiApi，模拟 OS 拖放文件，验证真的入队。

在 probe_drop_native.py（只验原生通道到 Python）基础上走完整链路：
  OS 拖放 → pywebview 原生 drop → gui_main._bind_native_drop → on_dropped
  → api.push_dropped → 前端 poll_events → window.onDroppedPaths → addPaths
断言：
  - push_dropped 收到完整路径；
  - 前端随后调 probe(paths)（addPaths 里会探测时长/大小）→ 说明已入队；
  - 没走 resolve_dropped 兜底（不弹「拿不到路径」错误）。

跑法：python tests/probe_drop_app.py
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import tempfile
import threading
import time

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import webview  # noqa: E402

from subgen.gui import GuiApi, set_window  # noqa: E402
from subgen.gui_main import _bind_native_drop  # noqa: E402
from probe_drop_native import (  # noqa: E402
    _client_center_screen,
    _drag_source,
    _find_window,
    _mouse_worker,
)

OUT = os.path.join(APP, "out", "drop_app_probe.json")
TITLE = "drop-app-probe"
HTML = os.path.join(APP, "webui", "index.html")


def main() -> int:
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmpdir = tempfile.mkdtemp(prefix="drop_app_")
    probe_file = os.path.join(tmpdir, "入队测试.mp4")
    with open(probe_file, "wb") as f:
        f.write(b"\x00" * 2048)

    state = {"pushed": [], "probed": [], "resolved": [], "logs": []}
    env_done = threading.Event()

    class ProbeApi(GuiApi):
        def get_env(self):
            out = super().get_env()
            env_done.set()
            return out

        def push_dropped(self, paths):
            state["pushed"].extend(paths or [])
            return super().push_dropped(paths)

        def probe(self, paths):
            state["probed"].extend(paths or [])
            return super().probe(paths)

        def resolve_dropped(self, names):
            state["resolved"].append(list(names or []))
            return super().resolve_dropped(names)

    api = ProbeApi()
    window = webview.create_window(
        TITLE, HTML, js_api=api, width=1280, height=820, x=560, y=80,
        background_color="#eef1f6", on_top=True,
    )
    set_window(window)
    _bind_native_drop(window, lambda paths: _on_files(api, paths),
                      log=lambda m: state["logs"].append(str(m)))

    def _on_files(api_obj, paths):
        # 与 gui_main.main() 里 on_dropped 一致：文件直接推给前端
        files = [p for p in (paths or []) if os.path.isfile(p)]
        if files:
            api_obj.push_dropped(files)

    result = {"expect": probe_file}

    def _finish():
        rec = state["pushed"]
        probed = state["probed"]
        full = next((p for p in rec if _same(p, probe_file)), None)
        queued = next((p for p in probed if _same(p, probe_file)), None)
        out = dict(state)
        out.update(result)
        try:
            with open(OUT, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=2)
        except Exception:
            pass
        checks = [
            ("原生拖放已挂接", any("已挂接" in x for x in state["logs"])),
            ("拖放流程正常结束", result.get("drag_ended") is True
             and not result.get("drag_error") and not result.get("mouse_error")
             and not result.get("form_error") and not result.get("error")),
            ("push_dropped 收到完整路径", full is not None),
            ("前端已入队（addPaths 调了 probe）", queued is not None),
            ("页面未走 resolve_dropped 兜底", len(state["resolved"]) == 0),
        ]
        print("=" * 62)
        print("真机拖放端到端（正式界面 + 真实 GuiApi）")
        print("=" * 62)
        bad = 0
        for name, ok in checks:
            print(f"  {'PASS' if ok else 'FAIL'}  {name}"
                  + ("" if ok else f"   state={json.dumps(state, ensure_ascii=False)[:500]}"))
            if not ok:
                bad += 1
        if bad == 0:
            print(f"  入队路径：{queued}")
        print("=" * 62)
        sys.stdout.flush()
        os._exit(0 if bad == 0 else 1)

    def _same(a: str, b: str) -> bool:
        try:
            return os.path.samefile(a, b)
        except OSError:
            return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))

    def driver():
        window.events.loaded.wait(20)
        env_done.wait(30)
        time.sleep(1.0)   # 给 boot 收尾（fill providers / 设置恢复）留时间
        hwnd = None
        for _ in range(40):
            hwnd = _find_window(TITLE)
            if hwnd:
                break
            time.sleep(0.25)
        if not hwnd:
            result["error"] = "找不到探针窗口"
            _finish()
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
        # 等前端 poll_events + addPaths 完成
        deadline = time.time() + 8
        while time.time() < deadline:
            if any(_same(p, probe_file) for p in state["probed"]):
                break
            time.sleep(0.2)
        time.sleep(0.5)
        _finish()

    threading.Thread(target=driver, daemon=True, name="driver").start()
    webview.start(debug=False, http_server=True, private_mode=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
