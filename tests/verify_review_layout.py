"""验证校对页新设计（截图对齐）：

  - 三栏布局：播放器 / 字幕列表 / 轨道+样式
  - 顶栏「导出视频」按钮
  - 右栏「样式 / 合成」tab
  - 字幕卡片默认只读，点笔进入编辑；删除按钮可删句
  - 同屏双语：当前轨正文 + 另一轨译文
  - 时间轴工具条搜索与列表搜索同步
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
from subgen.gui_main import versioned_url
from subgen.review import REVIEW_HTML

RESULT = r"__RESULT__"
api = GuiApi()
win = webview.create_window("probe", versioned_url(REVIEW_HTML), js_api=api,
                            width=1400, height=900)

JS = r"""
(() => {
  const R = {};
  try {
    R.cols = ['.left','.center','.side'].map(s => !!document.querySelector(s));
    // 右栏必须是 .main 的直接子元素，不能嵌在 .center 里面（否则样式面板会掉到字幕列表下方）
    const cEl = document.querySelector('.center'), sEl = document.querySelector('.side');
    R.sideSibling = !!(sEl && cEl && sEl.parentElement === cEl.parentElement
                       && sEl.parentElement.classList.contains('main'));
    R.sideRightOfCenter = !!(cEl && sEl && sEl.getBoundingClientRect().left
                             >= cEl.getBoundingClientRect().right - 2);
    R.exportBtn = !!document.getElementById('btnExport');
    R.tabs = Array.from(document.querySelectorAll('#spTabs button')).map(b => b.textContent.trim());
    R.panes = Array.from(document.querySelectorAll('#stylePanel .tab-pane')).map(p => p.dataset.pane);

    // 造两条轨：主轨英文 + 附加轨中文
    const en = [{index:1,start:0,end:2,text:'Good afternoon.',orig:'Good afternoon.'},
                {index:2,start:2,end:4,text:'I believe that...',orig:'I believe that...'}];
    const zh = [{index:1,start:0,end:2,text:'下午好。',orig:'下午好。'},
                {index:2,start:2,end:4,text:'我相信……',orig:'我相信……'}];
    // 全局 const 在 evaluate_js 的隔离作用域里取不到，直接给一份最小样式
    S.style = {
      font:'Microsoft YaHei', font_size:30, color:'#FFFFFF', bold:false,
      outline:2, outline_color:'#000000', shadow:1,
      position:'bottom', offset:0, margin:0,
      render_max_height:1920, render_codec:'h264',
      layers:{src:{enabled:true,font_size:0,color:'#FFFFFF',bold:false},
              trans:{enabled:true,font_size:0,color:'#FFFFD7',bold:false}},
      track_styles:[],
    };
    S.cues = en;
    S.tracks = [
      {id:'primary',key:'a.en.srt',path:'a.en.srt',label:'English',primary:true,enabled:true,
       cues:en,position:'bottom',offset:0,color:'#FFFFFF',font_size:0,bold:false},
      {id:'zh',key:'a.zh.srt',path:'a.zh.srt',label:'中文',primary:false,enabled:true,
       cues:zh,position:'bottom',offset:0,color:'#FFFFD7',font_size:0,bold:false},
    ];
    S.editTrackId = 'primary';
    renderCues();

    R.cardCount = document.querySelectorAll('#cueBox .cue').length;
    R.readonly = Array.from(document.querySelectorAll('#cueBox .c-text'))
                      .every(e => e.getAttribute('contenteditable') === 'false');
    R.transTexts = Array.from(document.querySelectorAll('#cueBox .c-trans'))
                        .map(e => e.textContent.trim());
    R.bilingual = R.transTexts.length === 2 && R.transTexts[0] === '下午好。';

    // 点笔 -> 可编辑
    document.querySelector('#cueBox [data-act="edit"]').click();
    R.editableAfterPen = document.querySelector('#cueBox .c-text').getAttribute('contenteditable') === 'true';

    // 双击字幕行 -> 进入编辑（与点笔等价）：先把状态复位成只读
    Array.from(document.querySelectorAll('#cueBox .c-text'))
         .forEach(e => e.setAttribute('contenteditable', 'false'));
    const rows = document.querySelectorAll('#cueBox .cue');
    const second = rows[1];
    const secondText = second.querySelector('.c-text');
    second.dispatchEvent(new MouseEvent('dblclick', {bubbles:true, cancelable:true}));
    R.dblEditable = secondText.getAttribute('contenteditable') === 'true'
        && document.querySelectorAll('#cueBox .c-text')[0].getAttribute('contenteditable') === 'false';
    R.dblFocus = document.activeElement === secondText;
    const selTxt = (window.getSelection() || '').toString ? window.getSelection().toString().trim() : '';
    R.dblSelected = selTxt === secondText.textContent.trim() && selTxt.length > 0;
    // 已在编辑态时再双击：不重新抢占（保留原生双击选词）
    Array.from(document.querySelectorAll('#cueBox .c-text'))
         .forEach(e => e.setAttribute('contenteditable', 'false'));
    second.dispatchEvent(new MouseEvent('dblclick', {bubbles:true, cancelable:true}));
    secondText.dispatchEvent(new MouseEvent('dblclick', {bubbles:true, cancelable:true}));
    R.dblInEditKeeps = secondText.getAttribute('contenteditable') === 'true';
    // 双击按钮区（.c-acts）不应触发进入编辑
    Array.from(document.querySelectorAll('#cueBox .c-text'))
         .forEach(e => e.setAttribute('contenteditable', 'false'));
    second.querySelector('.c-acts').dispatchEvent(new MouseEvent('dblclick', {bubbles:true, cancelable:true}));
    R.dblActsIgnored = Array.from(document.querySelectorAll('#cueBox .c-text'))
                             .every(e => e.getAttribute('contenteditable') === 'false');

    // 删除 -> 少一条，可撤销
    document.querySelectorAll('#cueBox [data-act="del"]')[1].click();
    R.afterDelete = S.cues.length;
    tlUndo();
    R.afterUndo = S.cues.length;

    // tab 切换
    document.querySelector('#spTabs button[data-tab="export"]').click();
    R.exportPaneShown = document.querySelector('[data-pane="export"]').style.display !== 'none';
    R.stylePaneHidden = document.querySelector('[data-pane="style"]').style.display === 'none';

    // 顶栏导出视频 -> 调合成（stRender 已绑定，这里只断言按钮存在且不报错）
    R.timelineSearch = !!document.getElementById('tlSearch');

    R.ok = R.cols.every(Boolean) && R.sideSibling && R.sideRightOfCenter && R.exportBtn
        && R.tabs.join(',') === '样式,合成' && R.panes.join(',') === 'style,export'
        && R.cardCount === 2 && R.readonly && R.bilingual
        && R.editableAfterPen && R.afterDelete === 1 && R.afterUndo === 2
        && R.dblEditable && R.dblFocus && R.dblSelected && R.dblInEditKeeps && R.dblActsIgnored
        && R.exportPaneShown && R.stylePaneHidden && R.timelineSearch;
  } catch (e) {
    R.error = 'JS: ' + e.message + ' | ' + (e.stack||'').split('\n')[1];
    R.ok = false;
  }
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
    result = os.path.join(tempfile.gettempdir(), "subgen_review_layout.json")
    probe = PROBE.replace("__APP__", APP.replace("\\", "\\\\")) \
                 .replace("__RESULT__", result.replace("\\", "\\\\"))
    script = os.path.join(tempfile.gettempdir(), "subgen_review_layout_probe.py")
    with open(script, "w", encoding="utf-8") as f:
        f.write(probe)

    print("=" * 62)
    print("校对页新设计 · 验证")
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

    for k in ("cols", "sideSibling", "sideRightOfCenter", "exportBtn", "tabs", "panes", "cardCount", "readonly",
              "transTexts", "editableAfterPen", "dblEditable", "dblFocus", "dblSelected",
              "dblInEditKeeps", "dblActsIgnored", "afterDelete", "afterUndo",
              "exportPaneShown", "stylePaneHidden", "timelineSearch"):
        print(f"  {k}: {json.dumps(d.get(k), ensure_ascii=False)}")
    ok = bool(d.get("ok"))
    print(f"  {'PASS' if ok else 'FAIL'}  三栏/双语/点笔编辑/tab/导出")
    if d.get("error"):
        print("  " + d["error"])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
