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
    def __init__(self, title, url, **kwargs):
        self.title = title
        self.url = url
        self.kwargs = kwargs
        self.calls: list[tuple] = []
        self.alive = True
        self.events = types.SimpleNamespace(closed=FakeEvent())

    def evaluate_js(self, js):
        if not self.alive:
            raise RuntimeError("window closed")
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
        rv.open_review("b.mp4")
        chk("第二次点击不堆新窗口", len(created) == 1, str(len(created)))
        chk("第二次点击刷新同一窗口",
            any(c[0] == "load" for c in w1.calls), str(w1.calls))
        chk("窗口标题跟随新视频", w1.title.endswith("b.mp4"), w1.title)
        chk("刷新后把窗口置前", any(c[0] == "focus" for c in w1.calls), str(w1.calls))

        w1.events.closed.fire()
        chk("用户关闭后清除引用", rv._REVIEW_WIN.get("w") is None,
            str(rv._REVIEW_WIN))
        rv.open_review("c.mp4")
        chk("关闭后再点击才新建", len(created) == 2, str(len(created)))

        created[1].alive = False          # 模拟窗口意外销毁但没触发 closed
        rv.open_review("d.mp4")
        chk("死窗口自动回退新建", len(created) == 3, str(len(created)))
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
