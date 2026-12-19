"""验证校对工作台的字幕样式面板：实时预览 + 存取 + 合成接口调用。"""

from __future__ import annotations

import json
import os
import re
import subprocess

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

ERROR_HOOK = """
<script>
window.__errs = [];
window.__renderCalls = [];
window.__saveCalls = [];
window.addEventListener('error', (e) => {
  window.__errs.push('ERROR: ' + (e.message||'') + ' @' + (e.lineno||0));
});
window.addEventListener('unhandledrejection', (e) => {
  window.__errs.push('PROMISE: ' + (e.reason && e.reason.message ? e.reason.message : String(e.reason)));
});
</script>
"""

MOCK = """
<script>
const DEFAULT_STYLE_MOCK = {
  font:'Microsoft YaHei', font_size:0, color:'#FFFFFF', bold:false,
  outline:2, shadow:1, position:'bottom', margin:0,
  layers:{src:{enabled:true,font_size:0,color:'#FFFFFF',bold:false},
          trans:{enabled:true,font_size:0,color:'#FFFFD7',bold:false}}
};
window.pywebview = { api: {
  review_init: async () => ({videoPath:'C:\\\\v.mp4', videoUrl:'', subPath:'C:\\\\v.srt', mediaType:'video'}),
  load_subtitle: async () => ({path:'C:\\\\v.srt', cues:[
    {index:1,start:0,end:2,text:'Hello\\n你好'},
    {index:2,start:2,end:4,text:'World\\n世界'}]}),
  get_style: async () => ({ok:true, style:JSON.parse(JSON.stringify(DEFAULT_STYLE_MOCK))}),
  save_style: async (s) => { window.__saveCalls.push(s); return {ok:true}; },
  render_video: async (s, cues) => {
    window.__renderCalls.push({style:s, cues:cues});
    return {ok:true, path:'C:\\\\v.styled.mp4'};
  },
  save_subtitle: async () => ({ok:true}),
  get_waveform: async () => ({ok:false}),
  pick_subtitle: async () => null,
}};
setTimeout(() => window.dispatchEvent(new Event('pywebviewready')), 40);
</script>
"""

CHECKS = """
<script>
setTimeout(async () => {
  const R = {};
  try {
    await new Promise(r => setTimeout(r, 1000));

    R.cues = S.cues.length;
    R.style_loaded = !!(S.style && S.style.layers && S.style.layers.trans);
    R.ids_ok = STYLE_IDS.every(id => !!document.getElementById(id));

    // 三栏布局后样式面板常驻右栏，按钮用于切回「样式」tab
    R.panel_hidden = document.getElementById('stylePanel').style.display === 'none';
    document.getElementById('btnToggleStyle').click();
    R.panel_shown = document.getElementById('stylePanel').style.display !== 'none';
    R.style_tab_on = document.querySelector('#spTabs button[data-tab="style"]').classList.contains('on');

    // 改控件 -> S.style 更新 -> 浮层样式跟着变
    R.overlay_size_before = document.getElementById('subOverlaySrc').style.fontSize;
    document.getElementById('stFont').value = 'Arial';
    document.getElementById('stFont').dispatchEvent(new Event('input', {bubbles:true}));
    document.getElementById('stSize').value = '40';
    document.getElementById('stSize').dispatchEvent(new Event('input', {bubbles:true}));
    R.overlay_size_after = document.getElementById('subOverlaySrc').style.fontSize;
    document.getElementById('stPos').value = 'top';
    document.getElementById('stPos').dispatchEvent(new Event('input', {bubbles:true}));
    document.getElementById('stTransColor').value = '#00FF00';
    document.getElementById('stTransColor').dispatchEvent(new Event('input', {bubbles:true}));
    R.collected_font = S.style.font;
    R.collected_size = S.style.font_size;
    R.collected_pos = S.style.position;
    R.collected_trans_color = S.style.layers.trans.color;
    R.overlay_font = document.getElementById('subOverlaySrc').style.fontFamily;
    // 新版浮层：每条字幕轨一个绝对定位分组，主轨分组是 ovPrimary
    R.overlay_pos = document.getElementById('ovPrimary').style.top;

    // 保存样式
    document.getElementById('stSave').click();
    await new Promise(r => setTimeout(r, 120));
    R.save_calls = window.__saveCalls.length;

    // 合成：应把当前 cues 和样式一起交给后端
    S.cur = 0;
    document.getElementById('stRender').click();
    await new Promise(r => setTimeout(r, 200));
    R.render_calls = window.__renderCalls.length;
    R.render_cues = window.__renderCalls.length ? window.__renderCalls[0].cues.length : 0;
    R.render_font = window.__renderCalls.length ? window.__renderCalls[0].style.font : '';
    R.render_hint = document.getElementById('stHint').textContent;

    R.errors = window.__errs || [];
  } catch(e) {
    R.fatal = e.message + ' | ' + (e.stack||'').split('\\n')[1];
    R.errors = window.__errs || [];
  }
  document.title = 'RESULT:' + JSON.stringify(R);
}, 1700);
</script>
"""


def main() -> int:
    html = open(os.path.join(APP, "webui", "review.html"), encoding="utf-8").read()
    page = os.path.join(APP, "out", "_style_test.html")
    os.makedirs(os.path.dirname(page), exist_ok=True)
    with open(page, "w", encoding="utf-8") as f:
        f.write(html.replace("</head>", ERROR_HOOK + "</head>")
                    .replace("</body>", MOCK + CHECKS + "</body>"))

    p = page.replace("\\", "/")
    r = subprocess.run(
        [EDGE, "--headless=new", "--disable-gpu", "--virtual-time-budget=9000",
         "--dump-dom", f"file:///{p}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    m = re.search(r"<title>RESULT:(.*?)</title>", r.stdout or "", re.S)
    if not m:
        print("未能取到结果")
        print((r.stdout or "")[:500])
        return 1

    d = json.loads(m.group(1))
    fails = []

    def chk(name, cond, detail=""):
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + ("" if cond else f"   {detail}"))
        if not cond:
            fails.append(name)

    print("=" * 62)
    print("校对工作台 · 字幕样式与合成 · 验证")
    print("=" * 62)

    print("\n[1] 基础")
    errs = [e for e in (d.get("errors") or []) if "ResizeObserver" not in e]
    chk("无运行时异常", not errs, str(errs[:3]))
    chk("无致命错误", "fatal" not in d, str(d.get("fatal", "")))
    chk("字幕已载入", d.get("cues") == 2, str(d.get("cues")))
    chk("样式已载入", d.get("style_loaded") is True)
    chk("控件齐全", d.get("ids_ok") is True)

    print("\n[2] 面板与实时预览")
    chk("样式面板常驻（三栏布局）", d.get("panel_hidden") is False, str(d.get("panel_hidden")))
    chk("按钮切回样式 tab", d.get("style_tab_on") is True, str(d.get("style_tab_on")))
    chk("点击展开", d.get("panel_shown") is True, str(d.get("panel_shown")))
    chk("字体已收集", d.get("collected_font") == "Arial", str(d.get("collected_font")))
    chk("字号已收集", d.get("collected_size") == 40, str(d.get("collected_size")))
    chk("位置已收集", d.get("collected_pos") == "top", str(d.get("collected_pos")))
    # color input 会归一化成小写
    chk("译文字色已收集", (d.get("collected_trans_color") or "").lower() == "#00ff00",
        str(d.get("collected_trans_color")))
    chk("浮层字体已更新", "Arial" in (d.get("overlay_font") or ""),
        str(d.get("overlay_font")))
    chk("浮层位置已更新", bool(d.get("overlay_pos")), str(d.get("overlay_pos")))
    # 字号必须真正作用到浮层像素，不能只停留在 S.style 里（曾经只测了收集值，漏掉失效）
    chk("改字号浮层像素同步变化",
        d.get("overlay_size_before") != d.get("overlay_size_after")
        and "40" in (d.get("overlay_size_after") or ""),
        str((d.get("overlay_size_before"), d.get("overlay_size_after"))))

    print("\n[3] 保存与合成")
    chk("样式已提交保存", d.get("save_calls") >= 1, str(d.get("save_calls")))
    chk("合成接口被调用", d.get("render_calls") == 1, str(d.get("render_calls")))
    chk("合成带上全部字幕", d.get("render_cues") == 2, str(d.get("render_cues")))
    chk("合成带上新样式", d.get("render_font") == "Arial", str(d.get("render_font")))
    chk("显示输出路径", ".styled.mp4" in (d.get("render_hint") or ""),
        str(d.get("render_hint")))

    # 后端：主字号必须真正写进 ASS Style（分层字号 0 表示跟随主字号）
    import sys
    sys.path.insert(0, APP)
    from subgen.formats import to_ass_tracks
    ass = to_ass_tracks(
        [{"cues": [{"start": 0, "end": 2, "text": "Hello"}],
          "style": {"position": "bottom", "font_size": 0}}],
        width=1920, height=1080, fontsize=40,
    )
    sizes = [l.split(",")[2] for l in ass.splitlines() if l.startswith("Style: TRK")]
    chk("ASS 使用设置的主字号 40", sizes == ["40"], str(sizes))

    print("\n" + "=" * 62)
    if fails:
        print(f"失败 {len(fails)} 项：{', '.join(fails)}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
