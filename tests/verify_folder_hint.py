"""验证扫描结果在队列里显示子目录说明。

真实场景：递归扫描 C:/videos 得到
  C:/videos/a.mp4            根目录直属
  C:/videos/lesson1/a.mp4     子目录
  C:/videos/lesson1/deep/b.mp4
队列里必须能看出后两者来自哪，同名文件才能区分。
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
import threading

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

PROBE = r'''
import os, sys, json, threading, time
sys.path.insert(0, r"__APP__")
import webview
from subgen.gui import GuiApi
from subgen.gui_main import versioned_url, HTML_FILE

RESULT = r"__RESULT__"
api = GuiApi()
win = webview.create_window("probe", versioned_url(HTML_FILE), js_api=api,
                            width=1000, height=640)

JS = r"""
(() => {
  const R = {};
  R.helpers = {
    root: relDir('C:/videos/lesson1/a.mp4', 'C:/videos'),
    deep: relDir('C:\\videos\\lesson1\\deep\\b.mp4', 'C:\\videos\\'),
    top:  relDir('C:/videos/a.mp4', 'C:/videos'),
    ext:  relDir('C:/videos/a.mp4', 'D:/other'),
  };
  S.queue = [];
  addPaths([
    'C:/videos/a.mp4',
    'C:/videos/lesson1/a.mp4',
    'C:/videos/lesson1/deep/b.mp4',
  ], {root: 'C:/videos'});
  R.rels = S.queue.map(f => f.rel);
  R.dirs = Array.from(document.querySelectorAll('#qList .q-dir')).map(e => e.textContent.trim());
  R.names = Array.from(document.querySelectorAll('#qList .q-name')).map(e => e.textContent.trim());
  R.titles = Array.from(document.querySelectorAll('#qList .q-dir')).map(e => e.title);
  R.ok =
    R.helpers.root === 'lesson1' &&
    R.helpers.deep === 'lesson1/deep' &&
    R.helpers.top === '' &&
    R.helpers.ext === '' &&
    R.rels[0] === '' && R.rels[1] === 'lesson1' && R.rels[2] === 'lesson1/deep' &&
    R.dirs.length === 2 && R.names.length === 3 &&
    R.dirs[0].indexOf('lesson1') >= 0 && R.dirs[1].indexOf('lesson1/deep') >= 0;
  return JSON.stringify(R);
})()
"""

def driver():
    res = {"ok": False}
    for _ in range(60):
        time.sleep(0.3)
        try:
            if win.evaluate_js("document.readyState") == "complete":
                break
        except Exception:
            pass
    try:
        raw = win.evaluate_js(JS)
        if raw:
            res = json.loads(raw)
    except Exception as e:
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    open(RESULT, "w", encoding="utf-8").write(json.dumps(res, ensure_ascii=False))
    os._exit(0)

threading.Thread(target=driver, daemon=True).start()
webview.start(debug=False, http_server=True, private_mode=True)
'''


def main() -> int:
    result = os.path.join(tempfile.gettempdir(), "subgen_folder_hint.json")
    probe = PROBE.replace("__APP__", APP.replace("\\", "\\\\")) \
                 .replace("__RESULT__", result.replace("\\", "\\\\"))
    script = os.path.join(tempfile.gettempdir(), "subgen_folder_hint_probe.py")
    with open(script, "w", encoding="utf-8") as f:
        f.write(probe)

    print("=" * 62)
    print("扫描结果子目录提示 · 验证")
    print("=" * 62)
    import subprocess
    try:
        subprocess.run([sys.executable, script], timeout=90,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        print("  FAIL  探针超时")
        return 1

    try:
        with open(result, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        print(f"  FAIL  读取结果失败：{e}")
        return 1

    print("  helpers:", json.dumps(d.get("helpers"), ensure_ascii=False))
    print("  rels   :", json.dumps(d.get("rels"), ensure_ascii=False))
    print("  dirs   :", json.dumps(d.get("dirs"), ensure_ascii=False))
    ok = bool(d.get("ok"))
    print(f"  {'PASS' if ok else 'FAIL'}  队列显示相对子目录")
    if d.get("error"):
        print("  " + d["error"])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
