"""拖放路径桥接（旧方案的兜底保留，现已不生效）。

★★ 已被 pywebview 原生 DOM drop 通道取代（见 gui_main._bind_native_drop） ★★
原设想：pywebview 的 HTML5 拖放只能拿到文件名，WinForms 窗体有 DragDrop 事件
能拿真实路径。实测这条路走不通：
  - WebView2 子控件铺满窗体客户区且默认 AllowExternalDrop=True，外部拖放
    直接投递给光标下的 WebView2，父窗体的 DragDrop 永远不会触发；
  - 把 AllowExternalDrop 设为 False 也没用：Chromium 子窗口失去 drop target
    后整个客户区拒收拖放，只有标题栏可用。
现在只在旧版 pywebview（没有 webview.dom 拖放能力）时作为兜底调用。
"""

from __future__ import annotations

import os
import threading
import time
from typing import Callable, List


def attach(window, on_files: Callable[[List[str]], None]) -> bool:
    """给 pywebview 窗口挂拖放事件。

    on_files: 收到真实文件路径列表时回调
    返回是否挂接成功。
    """
    try:
        import clr  # type: ignore
        clr.AddReference("System.Windows.Forms")
        import System.Windows.Forms as WinForms  # type: ignore
    except Exception:
        return False

    state = {"form": None, "tries": 0}

    def find_form():
        """pywebview 的窗体在 webview.start() 之后才创建，需要轮询等待。"""
        for _ in range(60):  # 最多等约 12 秒
            try:
                forms = WinForms.Application.OpenForms
                for i in range(forms.Count):
                    f = forms[i]
                    # pywebview 的窗体标题就是 create_window 时给的名字
                    try:
                        title = f.Text or ""
                    except Exception:
                        title = ""
                    if title and "subgen" in title.lower():
                        return f
                # 退而求其次：取第一个有 WebView 的窗体
                for i in range(forms.Count):
                    f = forms[i]
                    try:
                        if f.Controls.Count > 0:
                            return f
                    except Exception:
                        continue
            except Exception:
                pass
            time.sleep(0.2)
        return None

    def hook(form) -> None:
        # WinForms 的 DragDropEffects 有 None / Copy 成员，
        # 但 None 是 Python 关键字不能写 .None，必须用 getattr 取。
        Effects = WinForms.DragDropEffects
        EFFECT_NONE = getattr(Effects, "None")
        EFFECT_COPY = getattr(Effects, "Copy")

        def on_drag_enter(sender, e):
            try:
                if e.Data.GetDataPresent(WinForms.DataFormats.FileDrop):
                    e.Effect = EFFECT_COPY
                else:
                    e.Effect = EFFECT_NONE
            except Exception:
                pass

        def on_drag_drop(sender, e):
            try:
                if not e.Data.GetDataPresent(WinForms.DataFormats.FileDrop):
                    return
                items = e.Data.GetData(WinForms.DataFormats.FileDrop)
                paths: List[str] = []
                for it in items:
                    p = str(it)
                    if os.path.isfile(p):
                        paths.append(p)
                    elif os.path.isdir(p):
                        # 拖入文件夹时展开其中的媒体文件
                        for name in sorted(os.listdir(p)):
                            fp = os.path.join(p, name)
                            if os.path.isfile(fp):
                                paths.append(fp)
                if paths:
                    on_files(paths)
            except Exception:
                pass

        form.AllowDrop = True
        form.add_DragEnter(on_drag_enter)
        form.add_DragDrop(on_drag_drop)

    def worker():
        form = find_form()
        if form is not None:
            try:
                hook(form)
                state["form"] = form
            except Exception:
                pass

    threading.Thread(target=worker, daemon=True, name="drop-hook").start()
    return True


def attach_via_webview(window, on_files: Callable[[List[str]], None]) -> None:
    """备用方案：若拿不到 WinForms，则用 JS 侧兜底（只能拿到文件名）。

    前端已实现 resolve_dropped：按文件名在桌面/下载等常见目录里查找。
    这里不额外做事情，只为保持接口一致。
    """
    return None
