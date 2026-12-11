"""验证校对工作台窗口只开一个：反复点击复用并刷新，不堆窗口、不串会话。"""

from __future__ import annotations

import os
import sys
import tempfile
import types

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

from subgen import review as rv  # noqa: E402

FAILS: list[str] = []


def chk(name: str, cond, detail: str = ""):
    ok = bool(cond)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"   {detail}"))
    if not ok:
        FAILS.append(name)


class FakeEvent:
    def __init__(self):
        self.handlers = []

    def __iadd__(self, fn):
        self.handlers.append(fn)
        return self

    def fire(self):
        for fn in self.handlers:
            fn()


class FakeWindow:
    """模拟真实 pywebview：create_window 后先排队，gui=None，evaluate_js 抛异常。"""

    def __init__(self, title, url, **kwargs):
        self.title = title
        self.url = url
        self.kwargs = kwargs
        self.calls: list[tuple] = []
        self.alive = True
        self.gui = None       # 排队阶段没有原生句柄
        self.events = types.SimpleNamespace(closed=FakeEvent())

    def ready(self):
        self.gui = object()   # GUI 主循环真正创建了窗口

    def evaluate_js(self, js):
        if not self.alive or self.gui is None:
            raise RuntimeError("window not created yet")
        self.calls.append(("eval", js))
        return False          # 模拟 S.dirty == False

    def set_title(self, t):
        self.title = t
        self.calls.append(("title", t))

    def load_url(self, u):
        self.url = u
        self.calls.append(("load", u))

    def restore(self):
        self.calls.append(("restore",))

    def show(self):
        self.calls.append(("show",))

    def focus(self):
        self.calls.append(("focus",))


def main() -> int:
    print("=" * 62)
    print("校对工作台窗口复用 · 验证")
    print("=" * 62)

    td = tempfile.TemporaryDirectory()
    html = os.path.join(td.name, "review.html")
    with open(html, "w", encoding="utf-8") as f:
        f.write("<html></html>")

    orig_html, orig_prepare = rv.REVIEW_HTML, rv.prepare
    orig_webview = sys.modules.get("webview")
    created: list[FakeWindow] = []

    def fake_create(title, url, **kwargs):
        w = FakeWindow(title, url, **kwargs)
        created.append(w)
        return w

    sys.modules["webview"] = types.SimpleNamespace(create_window=fake_create)
    rv.REVIEW_HTML = html
    rv.prepare = lambda *a, **k: None     # 只测窗口管理，不读真实字幕
    rv.set_review_window(None)

    try:
        rv.open_review("a.mp4")
        chk("首次点击新建窗口", len(created) == 1, str(len(created)))
        chk("工作台窗口带 js_api", "js_api" in created[0].kwargs, str(created[0].kwargs.keys()))

        w1 = created[0]
        # 窗口还在 GUI 队列里（gui=None、evaluate_js 抛异常）——旧版正是
        # 在这里误判成死窗口又 create_window，狂点几下就批量弹出一堆。
        for name in ("b.mp4", "c.mp4", "d.mp4", "e.mp4"):
            rv.open_review(name)
        chk("排队期间连点四次仍只有一个窗口", len(created) == 1, str(len(created)))
        chk("排队期间不调用 evaluate_js", not any(c[0] == "eval" for c in w1.calls),
            str(w1.calls))
        chk("标题仍跟随最后一次点击", w1.title.endswith("e.mp4"), w1.title)

        w1.ready()                        # GUI 主循环真正创建好窗口
        rv.open_review("f.mp4")
        chk("窗口建好后仍复用", len(created) == 1, str(len(created)))
        chk("窗口建好后主动刷新页面",
            any(c[0] == "load" for c in w1.calls), str(w1.calls))
        chk("刷新后把窗口置前", any(c[0] == "focus" for c in w1.calls), str(w1.calls))

        w1.events.closed.fire()
        chk("用户关闭后清除引用", rv._REVIEW_WIN.get("created") is False,
            str(rv._REVIEW_WIN))
        rv.open_review("g.mp4")
        chk("关闭后再点击才新建", len(created) == 2, str(len(created)))
    finally:
        rv.REVIEW_HTML = orig_html
        rv.prepare = orig_prepare
        if orig_webview is None:
            sys.modules.pop("webview", None)
        else:
            sys.modules["webview"] = orig_webview
        rv.set_review_window(None)
        td.cleanup()

    print("\n" + "=" * 62)
    if FAILS:
        print(f"失败 {len(FAILS)} 项：{', '.join(FAILS)}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
