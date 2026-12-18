"""验证单语 SRT 的折行不会被误拆成「译文轨」。

真实事故：英文 SRT 里 "We can have dinner at seven\no'clock." 只是排版折行，
旧逻辑把它拆成 原文/译文 两条轨，再加上真正的中文轨，一共三条，
烧出来的字幕比工作台预览隔得远得多。
"""

from __future__ import annotations

import json
import os
import sys
import threading

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

PROBE = r'''
import os, sys, json, threading, time
sys.path.insert(0, r"__APP__")
import webview
from subgen.gui_main import versioned_url
from subgen.review import REVIEW_HTML, ReviewApi

RESULT = r"__RESULT__"
api = ReviewApi()
win = webview.create_window("probe", versioned_url(REVIEW_HTML), js_api=api,
                            width=1000, height=640)

JS = r"""
(() => {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const wrapped = 'We can have dinner at seven\no\'clock.';
  const calls = [];
  const api = window.pywebview.api;
  const orig = api.render_video;
  api.render_video = function(){
    calls.push(Array.from(arguments));
    return Promise.resolve({ok:true, path:'probe.mp4', tracks:0,
                            codec:'h264', size:[1,1]});
  };
  const run = async (key) => {
    S.cues = [{start:0, end:2, text:wrapped}];
    S.tracks = [
      {id:'primary', key:key, path:key, label:'主字幕', primary:true, enabled:true,
       cues:S.cues, position:'bottom', offset:0, color:'#FFFFFF', font_size:0, bold:false},
      {id:'zh', key:'movie.zh.srt', path:'movie.zh.srt', label:'中文', primary:false,
       enabled:true, cues:[{start:0, end:2, text:'我们可以七点吃晚饭。'}],
       position:'bottom', offset:0, color:'#FFFFFF', font_size:0, bold:false},
    ];
    const before = calls.length;
    const btn = document.querySelector('#stRender');
    btn.disabled = false;
    btn.click();
    // #stRender.onclick 是 async（会先 await encoder_info），需要等它真的调到 render_video
    for (let i = 0; i < 80 && calls.length === before; i++) await sleep(10);
    await sleep(10);
    const arg = calls[calls.length - 1];
    const tracks = (arg && arg[3]) || [];
    return tracks.map(t => ({label:t.label, n:t.cues.length,
                             text:t.cues.length ? t.cues[0].text : ''}));
  };
  window.__RES = null;
  (async () => {
    const mono = await run('movie.en.srt');
    const bi = await run('movie.zh-en.bilingual.srt');
    api.render_video = orig;
    window.__RES = JSON.stringify({
      mono, bi,
      ok: mono.length === 2 && mono[0].text === wrapped
          && !mono.some(t => t.label === '译文')
          && bi.length === 3
          && bi.some(t => t.label === '译文' && t.text === "o'clock."),
    });
  })().catch(e => { window.__RES = JSON.stringify({ok:false, error:String(e)}); });
  return 'started';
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
        raw = None
        for _ in range(50):
            time.sleep(0.2)
            raw = win.evaluate_js("window.__RES")
            if raw:
                break
        if raw:
            res = json.loads(raw)
        else:
            res = {"ok": False, "error": "probe timeout"}
    except Exception as e:
        res = {"ok": False, "error": f"{type(e).__name__}: {e}"}
    open(RESULT, "w", encoding="utf-8").write(json.dumps(res, ensure_ascii=False))
    os._exit(0)

threading.Thread(target=driver, daemon=True).start()
webview.start(debug=False, http_server=True, private_mode=True)
'''


def main() -> int:
    import tempfile

    result = os.path.join(tempfile.gettempdir(), "subgen_spacing.json")
    probe = PROBE.replace("__APP__", APP.replace("\\", "\\\\")) \
                 .replace("__RESULT__", result.replace("\\", "\\\\"))
    script = os.path.join(tempfile.gettempdir(), "subgen_spacing_probe.py")
    with open(script, "w", encoding="utf-8") as f:
        f.write(probe)

    print("=" * 62)
    print("字幕折行不应被当成译文轨 · 验证")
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

    for k in ("mono", "bi"):
        print(f"  {k}: {json.dumps(d.get(k), ensure_ascii=False)}")
    ok = bool(d.get("ok"))
    print(f"  {'PASS' if ok else 'FAIL'}  单语不误拆 / 双语仍拆原文译文")
    if d.get("error"):
        print("  " + d["error"])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
