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


def _expand_dropped(paths, list_media):
    """把拖入项展开成文件列表：目录递归列出其中的媒体文件，文件原样保留。"""
    files = []
    for p in paths or []:
        try:
            if os.path.isdir(p):
                files.extend(list_media(p))
            else:
                files.append(p)
        except Exception:
            files.append(p)
    return files


def _bind_native_drop(window, on_files, log=_log) -> bool:
    """挂 pywebview 6.x 的原生 DOM 拖放通道，把拖入文件的真实路径交给 on_files。

    为什么不能用 WinForms 的 DragDrop（原 dropbridge.py 方案，实测无效）：
    WebView2 子控件铺满窗体客户区且默认 AllowExternalDrop=True，自己吃掉了
    外部拖放——OLE 拖放只投递给光标正下方窗口自己的 drop target，父窗体的
    DragDrop 事件永远收不到。（只把它设为 False 也不行：Chromium 子窗口没了
    drop target，整个客户区全拒收，只剩标题栏能放。）

    pywebview 6.2+ 自带完整通道：
      1. Python 侧在 document 上注册 drop 监听（DOMEventHandler）
      2. JS 侧 _jsApiCallback 发现是 drop 事件，调
         chrome.webview.postMessageWithAdditionalObjects('FilesDropped', files)
      3. WebView2 把每个被拖文件的本地路径回传，edgechromium.py 存进
         _dnd_state['paths']
      4. util.py 分发 drop 事件时把路径写进
         event['dataTransfer']['files'][i]['pywebviewFullPath']

    注意：
      - window.dom.document 要用 evaluate_js 生成事件对象，必须等 loaded 之后；
        dragenter / dragover 也得 preventDefault，否则浏览器不允许 drop。
      - 页面自己的 drop 监听不能 stopPropagation（见 index.html initDrop 注释），
        否则事件到不了 document，第 2 步根本不会发生。
      - set_native_drop(True) 必须在此刻同步置好：前端的 get_env() 可能早于
        loaded 就发出，晚设会读到 False，误走 resolve_dropped 兜底弹错。
    """
    from .gui import set_native_drop
    try:
        from webview.dom import DOMEventHandler  # noqa: F401
    except Exception as e:
        log(f"原生拖放不可用：{type(e).__name__}: {e}")
        return False

    state = {"registered": False}

    def _noop(_e):
        pass

    def _on_drop(e):
        try:
            dt = (e or {}).get("dataTransfer") or {}
            files = dt.get("files") or []
            paths = []
            for f in files:
                if isinstance(f, dict):
                    p = f.get("pywebviewFullPath")
                    if p:
                        paths.append(p)
            if paths:
                on_files(paths)
            else:
                log("原生 drop 事件里没有 pywebviewFullPath（_dnd_state 为空？）")
        except Exception as ex:
            log(f"原生拖放回调失败：{type(ex).__name__}: {ex}")

    def _register(*_args):
        if state["registered"]:
            return
        try:
            from webview.dom import DOMEventHandler
            doc = window.dom.document
            doc.events.dragenter += DOMEventHandler(_noop, True, True)
            doc.events.dragover += DOMEventHandler(_noop, True, True)
            doc.events.drop += DOMEventHandler(_on_drop, True, True)
            state["registered"] = True
            log("原生拖放已挂接")
        except Exception as ex:
            log(f"原生拖放挂接失败：{type(ex).__name__}: {ex}")
            set_native_drop(False)
            # 退回旧式 WinForms DragDrop，聊胜于无
            try:
                from .dropbridge import attach as attach_drop
                attach_drop(window, on_files)
            except Exception:
                pass

    set_native_drop(True)
    window.events.loaded += _register
    return True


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

    from .gui import GuiApi, set_window, set_native_drop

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

    # 拖放：优先走 pywebview 原生 DOM drop 通道（能拿到真实路径）；
    # 老的 WinForms DragDrop 在 WebView2 下收不到事件，只当旧版 pywebview 的兜底。
    def on_dropped(paths):
        """拖入的真实路径：目录展开成里面的媒体文件，文件直接收，再推给前端。"""
        files = _expand_dropped(paths, api.list_media)
        if files:
            api.push_dropped(files)
        else:
            _log(f"拖入项里没有可处理的文件：{paths!r}")

    if _bind_native_drop(window, on_dropped):
        _log("拖放通道：原生 DOM drop")
    else:
        set_native_drop(False)
        try:
            from .dropbridge import attach as attach_drop
            attach_drop(window, on_dropped)
            _log("拖放通道：旧式 WinForms DragDrop（兜底）")
        except Exception as e:
            _log(f"拖放兜底挂接失败：{type(e).__name__}: {e}")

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
