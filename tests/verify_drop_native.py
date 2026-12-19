"""验证拖放前端分支：原生通道开启时不再走 resolve_dropped 兜底、不误报错误。

背景：用户把文件拖到选择框，弹出红色错误「浏览器外壳拿不到拖入路径，请用
「添加文件」按钮」。原因是 pywebview 的 HTML5 drop 只有文件名，后端按文件名
在常见目录里找不到就返回 need_dialog → 弹错。
修复：pywebview 6.x 原生 DOM drop 通道可拿到真实路径（flag 由 get_env 的
native_drop 带出）。原生可用时前端 drop 监听必须：
  1. 不拦冒泡（pywebview 的 drop 监听挂在 document 上，事件到不了就拿不到路径）
  2. 不调 resolve_dropped、不弹兜底错
  3. 等 Python 侧 onDroppedPaths 推来路径后正常入队
纯前端（无原生）时仍保留旧的 resolve_dropped 兜底。

跑法：python tests/verify_drop_native.py
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
# 允许用环境变量指向别的 index.html（回归验证：旧版本应当测不过）
SRC_HTML = os.environ.get("DROP_HTML") or os.path.join(APP, "webui", "index.html")

HOOK = """
<script>
window.__errs = [];
window.addEventListener('error', e => window.__errs.push('ERROR: ' + e.message + ' @' + e.lineno));
window.addEventListener('unhandledrejection', e => window.__errs.push('PROMISE: ' + String(e.reason)));
</script>
"""

MOCK = """
<script>
window.__resolveCalls = [];
setTimeout(() => {
  window.pywebview = { api: {
    get_env: async () => ({ffmpeg:true, device:'cuda', gpu_name:'GPU', version:'1',
                           native_drop: window.__NATIVE_MODE}),
    load_settings: async () => ({}),
    save_settings: async () => ({ok:true}),
    list_llm_providers: async () => ({ok:true, providers:[], current:{}}),
    test_llm: async () => ({ok:true}),
    open_url: async () => ({ok:true}),
    probe: async () => [],
    list_media: async () => [],
    pick_files: async () => [],
    pick_folder: async () => '',
    reveal: async () => ({ok:true}),
    resolve_dropped: async (names) => {
      window.__resolveCalls.push(names);
      if ((names[0] || '').startsWith('found')) {
        return {paths: ['C:\\\\videos\\\\' + names[0]]};
      }
      return {paths: [], need_dialog: true};
    },
    start_job: async () => ({ok:true}),
    cancel_job: async () => ({ok:true}),
    poll_events: async () => [],
  }};
  setTimeout(() => window.dispatchEvent(new Event('pywebviewready')), 40);
}, 250);
</script>
"""

CHECKS = r"""
<script>
(async () => {
  const R = {};
  const q = s => document.querySelector(s);
  const wait = ms => new Promise(r => setTimeout(r, ms));
  const drop = q('#drop');
  const mkDrop = (name) => {
    const dt = new DataTransfer();
    dt.items.add(new File(['x'], name, {type: 'video/mp4'}));
    return new DragEvent('drop', {bubbles: true, cancelable: true, dataTransfer: dt});
  };
  const toastTexts = (sel) => Array.from(document.querySelectorAll('#toasts .toast' + (sel || '')))
    .map(el => (el.textContent || '').trim());
  try {
    // 等 boot 完成（env 已读到）
    for (let i = 0; i < 60; i++) {
      await wait(100);
      if (/就绪/.test((q('#envTxt') || {}).textContent || '')) break;
    }
    R.nativeDrop = S.nativeDrop;

    // 记录冒泡到 document 的 drop（原生通道依赖它）
    const docDrops = [];
    document.addEventListener('drop', () => docDrops.push(1));

    if (window.__NATIVE_MODE) {
      drop.dispatchEvent(mkDrop('dropped.mp4'));
      await wait(250);
      R.docDrops = docDrops.length;
      R.resolveCalls = window.__resolveCalls.length;
      R.errToasts = toastTexts('.err');
      R.dropClassAfter = drop.classList.contains('on');

      // Python 侧经事件队列推来真实路径（poll_events → onDroppedPaths）
      window.onDroppedPaths(['C:\\videos\\demo.mp4']);
      await wait(200);
      R.queue = S.queue.map(f => f.path);
      R.okToasts = toastTexts('.ok');
    } else {
      drop.dispatchEvent(mkDrop('found.mp4'));
      await wait(250);
      R.docDrops = docDrops.length;
      R.resolveCalls = window.__resolveCalls.slice();
      R.queue = S.queue.map(f => f.path);

      drop.dispatchEvent(mkDrop('unknown.mp4'));
      await wait(250);
      R.errToasts = toastTexts('.err');
    }
    R.errors = window.__errs || [];
  } catch (e) {
    R.fatal = e.message + ' | ' + (e.stack || '').split('\n')[1];
    R.errors = window.__errs || [];
  }
  document.title = 'RESULT:' + JSON.stringify(R);
})();
</script>
"""


def run_case(native: bool) -> dict:
    html = open(SRC_HTML, encoding="utf-8").read()
    page = os.path.join(APP, "out", "_dropnative_%s.html" % ("on" if native else "off"))
    os.makedirs(os.path.dirname(page), exist_ok=True)
    inject = "<script>window.__NATIVE_MODE = %s;</script>" % (
        "true" if native else "false")
    with open(page, "w", encoding="utf-8") as f:
        f.write(
            html.replace("</head>", HOOK + inject + "</head>")
                .replace("</body>", MOCK + CHECKS + "</body>")
        )
    p = page.replace("\\", "/")
    r = subprocess.run(
        [EDGE, "--headless=new", "--disable-gpu", "--window-size=1280,800",
         "--virtual-time-budget=12000", "--dump-dom", f"file:///{p}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240,
    )
    m = re.search(r"<title>RESULT:(.*?)</title>", r.stdout or "", re.S)
    if not m:
        return {"_raw": (r.stdout or "")[:400]}
    return json.loads(m.group(1))


def main() -> int:
    fails = []

    def chk(name, cond, detail=""):
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + ("" if cond else f"   {detail}"))
        if not cond:
            fails.append(name)

    print("=" * 62)
    print("拖放前端分支 · 验证")
    print("=" * 62)
    print("-- 场景 A：原生拖放可用（native_drop=true）--")
    a = run_case(True)
    errs_a = [e for e in (a.get("errors") or []) if "ResizeObserver" not in e]
    chk("无运行时异常", not errs_a, str(errs_a[:3]))
    chk("无致命错误", "fatal" not in a, str(a.get("fatal", a.get("_raw", ""))))
    chk("识别到 native_drop", a.get("nativeDrop") is True, str(a.get("nativeDrop")))
    chk("drop 事件冒泡到 document（原生通道能收到）",
        a.get("docDrops") == 1, str(a.get("docDrops")))
    chk("不再调用 resolve_dropped 兜底",
        a.get("resolveCalls") == 0, str(a.get("resolveCalls")))
    chk("不弹「拿不到路径」错误",
        not any("拿不到拖入路径" in t for t in (a.get("errToasts") or [])),
        str(a.get("errToasts")))
    chk("拖放高亮已清除", a.get("dropClassAfter") is False, str(a.get("dropClassAfter")))
    chk("onDroppedPaths 推来的真实路径正常入队",
        a.get("queue") == ["C:\\videos\\demo.mp4"], str(a.get("queue")))
    chk("入队提示正常", any("已添加 1 个文件" in t for t in (a.get("okToasts") or [])),
        str(a.get("okToasts")))

    print("-- 场景 B：无原生通道（native_drop=false，旧兜底）--")
    b = run_case(False)
    errs_b = [e for e in (b.get("errors") or []) if "ResizeObserver" not in e]
    chk("无运行时异常", not errs_b, str(errs_b[:3]))
    chk("无致命错误", "fatal" not in b, str(b.get("fatal", b.get("_raw", ""))))
    chk("识别到 native_drop 关闭", b.get("nativeDrop") is False, str(b.get("nativeDrop")))
    chk("仍走 resolve_dropped 兜底",
        b.get("resolveCalls") == [["found.mp4"]], str(b.get("resolveCalls")))
    chk("兜底找到路径可入队",
        b.get("queue") == ["C:\\videos\\found.mp4"], str(b.get("queue")))
    chk("旧模式 drop 仍拦冒泡（不打扰 document 监听）",
        b.get("docDrops") == 0, str(b.get("docDrops")))
    chk("彻底找不到时才弹错误提示",
        any("拿不到拖入路径" in t for t in (b.get("errToasts") or [])),
        str(b.get("errToasts")))

    print("-- 后端逻辑：目录展开 / native_drop 标志 --")
    sys.path.insert(0, APP)
    from subgen import gui as gui_mod
    from subgen.gui_main import _expand_dropped

    td = tempfile.TemporaryDirectory()
    f1 = os.path.join(td.name, "a.mp4")
    with open(f1, "wb") as f:
        f.write(b"x")
    d1 = os.path.join(td.name, "folder")
    os.makedirs(d1)
    calls = []

    def fake_list_media(p):
        calls.append(p)
        return [os.path.join(d1, "b.mkv")]

    got = _expand_dropped([f1, d1], fake_list_media)
    chk("文件原样保留、目录展开为其中媒体文件",
        got == [f1, os.path.join(d1, "b.mkv")], str(got))
    chk("目录交给 list_media 递归展开", calls == [d1], str(calls))

    def boom(_p):
        raise RuntimeError("扫描炸了")

    chk("目录展开异常不丢其它文件",
        _expand_dropped([f1, d1], boom) == [f1, d1],
        str(_expand_dropped([f1, d1], boom)))
    chk("空/None 输入不炸",
        _expand_dropped([], fake_list_media) == []
        and _expand_dropped(None, fake_list_media) == [])

    gui_mod.set_native_drop(True)
    env_on = gui_mod.GuiApi().get_env()
    gui_mod.set_native_drop(False)
    env_off = gui_mod.GuiApi().get_env()
    chk("get_env 带出 native_drop=true", env_on.get("native_drop") is True,
        str(env_on.get("native_drop")))
    chk("get_env 带出 native_drop=false", env_off.get("native_drop") is False,
        str(env_off.get("native_drop")))
    td.cleanup()

    print("=" * 62)
    if fails:
        print("失败 " + str(len(fails)) + " 项：" + ", ".join(fails))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
