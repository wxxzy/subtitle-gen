"""GUI 启动入口（作为模块运行）。

    python -m subgen.gui

用 pywebview 起一个原生窗口，里面是本地 HTML 界面。
不依赖任何服务器，全程本地运行。
"""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback

from .paths import app_dir as _app_dir

APP_DIR = _app_dir()
HTML_FILE = os.path.join(APP_DIR, "webui", "index.html")
LOG_FILE = os.path.join(APP_DIR, "out", "gui_start.log")


def _log(msg: str) -> None:
    """启动阶段写日志文件。

    ★ 为什么必须写文件而不是 print ★
    启动器用 pythonw.exe（无控制台），此时 sys.stdout / sys.stderr 都是 None，
    print 会直接抛 AttributeError，异常信息彻底消失 —— 用户看到的就是"卡住"，
    而开发者什么线索都拿不到。写文件是唯一可靠的通道。
    """
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
        # 每次启动都追加，久了会无限长；超过 512KB 就重开一个。
        # 注意 getsize 在文件不存在时会抛 FileNotFoundError —— 必须单独兜住，
        # 否则整个 _log 被外层 except 吞掉，日志彻底不写（踩过）。
        try:
            if os.path.getsize(LOG_FILE) > 512 * 1024:
                open(LOG_FILE, "w", encoding="utf-8").close()
        except OSError:
            pass
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")
    except Exception:
        pass


def _raise_window(title_hint: str = "subgen", timeout: float = 15.0) -> None:
    """把主窗口提到前台。

    实测：窗口确实创建了（可见、位置也在屏内），但会**被已经最大化的浏览器
    或 IDE 压在下面**。用户看到的是一片桌面，自然判断成"启动卡住/没反应"。
    双击启动的进程有前台权限，这里主动置前一次最省事。
    """
    try:
        import ctypes
        import ctypes.wintypes as wt

        u = ctypes.windll.user32
        deadline = time.time() + timeout
        while time.time() < deadline:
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
            if hit:
                hwnd = hit[0]
                u.ShowWindow(hwnd, 9)          # SW_RESTORE
                u.SetForegroundWindow(hwnd)
                u.BringWindowToTop(hwnd)
                _log(f"窗口已置前 hwnd={hwnd}")
                return
            time.sleep(0.3)
        _log("置前超时：未找到窗口（窗口可能尚未创建）")
    except Exception as e:
        _log(f"置前失败：{type(e).__name__}: {e}")


def versioned_url(path: str) -> str:
    """给页面 URL 加一个基于文件修改时间的版本号。

    ★ 为什么必须这么做（踩过的坑，值得记）★
    WebView2 会对本地 http 服务返回的页面做**强缓存**，且不按 pywebview 发的
    no-cache 头办事。结果是：**界面文件更新了，重启程序看到的还是旧界面**，
    连清浏览器缓存都未必生效，用户会以为"改了没生效"或"需要编译"。

    实测证据（同一份 index.html、同样启动参数）：
        不带版本号 -> 渲染出旧版（66235 字符，新增控件全都查不到）
        带版本号   -> 渲染出新版（73538 字符，新增控件正常）
    加版本号后 URL 随文件内容变化，缓存自然失效，这是最省事也最可靠的解法。
    """
    try:
        v = int(os.path.getmtime(path))
    except OSError:
        return path
    return f"{path}?v={v}"


def _fail(msg: str) -> int:
    """启动失败时给出可操作的提示，而不是丢一堆堆栈。"""
    _log("启动失败：" + msg.replace("\n", " | "))
    # pythonw 下 stderr 为 None，print 会抛异常，必须兜住
    try:
        stream = sys.stderr or sys.stdout
        if stream is None:
            raise OSError("no stdio")
        print("=" * 62, file=stream)
        print("启动界面失败", file=stream)
        print("=" * 62, file=stream)
        print(msg, file=stream)
        print(file=stream)
        print("排查建议：", file=stream)
        print("  1. 确认已安装界面依赖：pip install pywebview", file=stream)
        print("  2. 确认系统有 WebView2 运行时（Win10/11 通常自带）", file=stream)
        print("     缺失时到微软官网下载 'WebView2 Runtime' 安装", file=stream)
        print("  3. 也可以继续用命令行：subgen.bat 视频.mp4", file=stream)
        print(f"  4. 详细日志：{LOG_FILE}", file=stream)
    except Exception:
        pass
    return 1


def main() -> int:
    t0 = time.time()
    _log("=== 启动 ===")
    _log(f"python={sys.executable}  stdout={type(sys.stdout).__name__}")

    if not os.path.isfile(HTML_FILE):
        return _fail(f"界面文件不存在：{HTML_FILE}")

    try:
        import webview
    except ImportError:
        return _fail("未安装 pywebview。\n请执行：pip install pywebview")
    _log(f"webview 导入完成 {time.time() - t0:.2f}s")

    # 保证能 import 到 subgen 包
    if APP_DIR not in sys.path:
        sys.path.insert(0, APP_DIR)

    from .gui import GuiApi, set_window
    from .dropbridge import attach as attach_drop

    api = GuiApi()
    window = webview.create_window(
        "subgen · 字幕生成",
        versioned_url(HTML_FILE),
        js_api=api,
        width=1200,
        height=800,
        min_size=(980, 660),
        background_color="#eef1f6",
        text_select=False,
        confirm_close=False,
    )
    set_window(window)
    _log(f"窗口已创建 {time.time() - t0:.2f}s")

    def _on_closing(*_args):
        """运行中关闭主窗口前先确认，避免误点关闭后丢掉整队进度。"""
        if api.is_quitting():
            return True
        if not api.job_running():
            return True
        if api.begin_close_guard():
            # closing 回调在 UI 线程内联执行：这里同步 evaluate_js 会自锁死锁。
            # 先返回 False 放行 UI 线程，再由子线程触发前端确认框。
            threading.Thread(
                target=lambda: window.evaluate_js(
                    "window.showCloseConfirm && window.showCloseConfirm()"),
                daemon=True, name="close-confirm",
            ).start()
        return False

    window.events.closing += _on_closing

    # 拖放：pywebview 不暴露拖放接口，挂 WinForms 的 DragDrop 事件补上
    def on_dropped(paths):
        api.push_dropped(paths)

    attach_drop(window, on_dropped)

    # 窗口起来后主动置前，避免被其他最大化窗口压住、用户以为没启动
    threading.Thread(target=_raise_window, daemon=True, name="raise-window").start()

    # 用 http_server 模式：中文路径下比 file:// 更稳，且是本地回环不出网。
    #
    # private_mode=True 是刻意的：关掉 WebView2 的持久化存储，
    # 避免旧页面被长期缓存下来（配合上面的版本号，双保险）。
    # 配置存在 settings.json 里，不依赖浏览器存储，所以不会丢设置。
    try:
        _log("进入 webview.start()")
        webview.start(debug=False, http_server=True, private_mode=True)
        _log(f"窗口正常关闭 {time.time() - t0:.2f}s")
    except Exception as e:
        return _fail(f"{type(e).__name__}: {e}\n\n{traceback.format_exc()[-800:]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
