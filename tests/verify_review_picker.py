"""验证 P0 批量校对改动：

  [1] done>1 时主校对按钮弹文件选择器（带子目录），选中后进入对应文件
  [2] done<=1 时直接进入，不弹选择器
  [3] 队列 done 行有「校对」按钮，点击直入对应文件
  [4] subsFor 按目录隔离：不同子目录同名视频不串字幕
  [5] 自定义输出目录（f.outputs）仍能被找到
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
                            width=1100, height=720)

JS = r"""
(async () => {
  const R = {};
  try {
  const mk = (id, name, dir, rel) => ({
    id, name, path: dir + '/' + name, ext: '.mp4', rel,
    status: 'done', preview: [{index:1,start:0,end:1,text:'x'}],
    outputs: [dir + '/' + name.replace('.mp4','') + '.en.srt'],
  });
  const a = mk(1, 'a.mp4', 'C:/videos/lesson1', 'lesson1');
  const b = mk(2, 'a.mp4', 'C:/videos/lesson2', 'lesson2');
  const c = mk(3, 'c.mp4', 'C:/videos', '');

  // 拦截真正的后端调用，只记录目标文件
  const calls = [];
  window.pywebview.api.open_review = async (video, sub, subs, force) => {
    calls.push({video, sub, subs: subs.slice(), force});
    return {ok: true};
  };
  window.pywebview.api.file_exists = async () => true;

  // [1] 多条 done -> 选择器
  S.queue = [a, b, c];
  S.outputs = [];
  renderQueue();
  R.rowBtns = document.querySelectorAll('#qList [data-rv]').length;
  R.pickerHiddenBefore = !document.querySelector('#pickMask').classList.contains('on');
  const p = openReview();
  await new Promise(r => setTimeout(r, 60));
  R.pickerShown = document.querySelector('#pickMask').classList.contains('on');
  R.pickerItems = document.querySelectorAll('#pickList .pick-item').length;
  R.pickerDirs = Array.from(document.querySelectorAll('#pickList .pi-dir')).map(e => e.textContent.trim());
  // 选第 2 条（lesson2/a.mp4）
  document.querySelectorAll('#pickList .pick-item')[1].click();
  await new Promise(r => setTimeout(r, 60));
  R.afterPick = calls.length ? calls[calls.length-1].video : '';
  R.pickerClosed = !document.querySelector('#pickMask').classList.contains('on');

  // [2] 单条 done -> 不弹选择器
  calls.length = 0;
  S.queue = [a];
  await openReview();
  R.singleNoPicker = !document.querySelector('#pickMask').classList.contains('on');
  R.singleDirect = calls.length === 1 && calls[0].video === a.path;

  // [3] 行内校对按钮
  calls.length = 0;
  S.queue = [a, b]; renderQueue();
  document.querySelector('#qList [data-rv="' + b.id + '"]').click();
  await new Promise(r => setTimeout(r, 60));
  R.rowDirect = calls.length === 1 && calls[0].video === b.path;

  // [4] subsFor 目录隔离：全局表里两条同名视频的字幕都在，应只拿自己的
  S.queue = [a, b];
  S.outputs = [
    'C:/videos/lesson1/a.en.srt',
    'C:/videos/lesson2/a.en.srt',
    'C:/videos/lesson1/other.en.srt',
  ];
  R.subsA = subsFor(a);
  R.subsB = subsFor(b);
  R.dirIsolated = R.subsA.length === 1 && R.subsA[0].indexOf('lesson1') >= 0
               && R.subsB.length === 1 && R.subsB[0].indexOf('lesson2') >= 0;

  // [5] f.outputs 精确归属（自定义输出目录）
  const custom = mk(9, 'z.mp4', 'C:/videos/lesson1', 'lesson1');
  custom.outputs = ['D:/out/z.en.srt'];
  R.subsCustom = subsFor(custom);
  R.customOk = R.subsCustom.length === 1 && R.subsCustom[0] === 'D:/out/z.en.srt';

  R.ok = R.rowBtns === 3 && R.pickerHiddenBefore && R.pickerShown
      && R.pickerItems === 3 && R.pickerDirs.some(x => x.indexOf('lesson2') >= 0)
      && R.afterPick === b.path && R.pickerClosed
      && R.singleNoPicker && R.singleDirect && R.rowDirect
      && R.dirIsolated && R.customOk;
  } catch (e) { R.error = 'JS: ' + e.message + ' | ' + (e.stack||'').split('\n')[1]; R.ok = false; }
  document.title = 'RESULT:' + JSON.stringify(R);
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
        win.evaluate_js(JS)
        for _ in range(40):
            time.sleep(0.15)
            t = win.evaluate_js("document.title") or ""
            if t.startswith("RESULT:"):
                res = json.loads(t[len("RESULT:"):])
                break
    except Exception as e:
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    open(RESULT, "w", encoding="utf-8").write(json.dumps(res, ensure_ascii=False))
    os._exit(0)

threading.Thread(target=driver, daemon=True).start()
webview.start(debug=False, http_server=True, private_mode=True)
'''


def main() -> int:
    result = os.path.join(tempfile.gettempdir(), "subgen_review_picker.json")
    probe = PROBE.replace("__APP__", APP.replace("\\", "\\\\")) \
                 .replace("__RESULT__", result.replace("\\", "\\\\"))
    script = os.path.join(tempfile.gettempdir(), "subgen_review_picker_probe.py")
    with open(script, "w", encoding="utf-8") as f:
        f.write(probe)

    print("=" * 62)
    print("批量校对入口 · 验证")
    print("=" * 62)
    import subprocess
    try:
        subprocess.run([sys.executable, script], timeout=120,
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

    for k in ("rowBtns", "pickerShown", "pickerItems", "pickerDirs",
              "afterPick", "singleDirect", "rowDirect", "subsA", "subsB",
              "dirIsolated", "customOk"):
        print(f"  {k}: {json.dumps(d.get(k), ensure_ascii=False)}")
    ok = bool(d.get("ok"))
    print(f"  {'PASS' if ok else 'FAIL'}  批量校对 P0 三项")
    if d.get("error"):
        print("  " + d["error"])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
