"""验证主界面生成进度条：每个阶段都在推进、百分比可见、结束后收尾。

跑法：python tests/verify_progress_bar.py
"""

from __future__ import annotations

import json
import os
import sys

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
  const read = () => ({
    pct: document.querySelector('#barPct').textContent,
    bar: document.querySelector('#barI').style.width,
    stage: document.querySelector('#bStage').textContent,
    cls: document.querySelector('#bar').className,
  });
  const push = (o) => window.onProgress(Object.assign({
    file_index:1, file_count:1, file_name:'probe.mp4',
    stage_label:'测试中', current:0, total:0,
    stage_elapsed:0, elapsed:0, speed:0,
  }, o));
  S.queue = [{id:'probe', name:'probe.mp4', path:'probe.mp4',
              duration:10, status:'idle', progress:null}];
  const out = {};
  push({stage:'audio', stage_label:'抽取音轨…', stage_elapsed:3});
  out.audio = read();
  push({stage:'load', stage_label:'加载模型…', stage_elapsed:15});
  out.load = read();
  push({stage:'asr', stage_label:'语音识别中…', current:5, total:10, stage_elapsed:5});
  out.asr = read();
  push({stage:'translate', stage_label:'翻译中…', stage_elapsed:30});
  out.translate = read();
  push({stage:'done', stage_label:'完成'});
  out.done = read();
  const pctOf = (x) => parseInt(x.pct, 10) || 0;
  out.ok = pctOf(out.audio) > 0 && pctOf(out.audio) < pctOf(out.load)
        && pctOf(out.load) < pctOf(out.asr) && pctOf(out.asr) < pctOf(out.translate)
        && pctOf(out.translate) < 100 && pctOf(out.done) === 100
        && out.asr.stage === '识别'
        && !!document.querySelector('#sBeam');
  return JSON.stringify(out);
})()
"""

def driver():
    res = {"ok": False}
    for _ in range(60):
        time.sleep(0.3)
        try:
            r = win.evaluate_js("document.readyState")
            if r == "complete":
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
    import tempfile

    result = os.path.join(tempfile.gettempdir(), "subgen_progress_bar.json")
    probe = PROBE.replace("__APP__", APP.replace("\\", "\\\\")) \
                 .replace("__RESULT__", result.replace("\\", "\\\\"))
    script = os.path.join(tempfile.gettempdir(), "subgen_progress_bar_probe.py")
    with open(script, "w", encoding="utf-8") as f:
        f.write(probe)

    print("=" * 62)
    print("生成进度条 · 验证")
    print("=" * 62)
    import subprocess
    try:
        subprocess.run([sys.executable, script], timeout=90,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        print("  FAIL  界面探针超时")
        return 1

    try:
        with open(result, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        print(f"  FAIL  读取探针结果失败：{e}")
        return 1

    for k in ("audio", "load", "asr", "translate", "done"):
        v = d.get(k, {})
        print(f"  {k:9s}  pct={v.get('pct')}  bar={v.get('bar')}  stage={v.get('stage')}")
    ok = bool(d.get("ok"))
    print(f"  {'PASS' if ok else 'FAIL'}  阶段进度单调递增且结束到 100%")
    if d.get("error"):
        print("  " + d["error"])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
