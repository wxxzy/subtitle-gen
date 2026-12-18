"""验证：样式面板跟随当前编辑轨 —— 附加轨也能在面板里改样式，且不污染主轨。"""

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
window.addEventListener('error', (e) => {
  window.__errs.push('ERROR: ' + (e.message||'') + ' @' + (e.lineno||0));
});
window.addEventListener('unhandledrejection', (e) => {
  window.__errs.push('PROMISE: ' + (e.reason && e.reason.message ? e.reason.message : String(e.reason)));
});
</script>
"""

MOCK = r"""
<script>
const CUES = {
  bilingual:[{index:1,start:0,end:2,text:'Hello\n你好'}],
  en:[{index:1,start:0,end:2,text:'Hello'}],
  ja:[{index:1,start:0,end:2,text:'こんにちは'}],
};
const info = (p) => {
  const n = String(p||'').replace(/\\/g,'/').split('/').pop().toLowerCase();
  if (n.includes('bilingual')) return ['双语', CUES.bilingual];
  if (n.includes('.en.')) return ['English', CUES.en];
  return ['日本語', CUES.ja];
};
const STYLE_MOCK = {
  font:'Microsoft YaHei', font_size:30, color:'#FFFFFF', bold:false,
  outline:2, outline_color:'#000000', shadow:1,
  position:'bottom', offset:0, margin:0,
  layers:{src:{enabled:true,font_size:0,color:'#FFFFFF',bold:false},
          trans:{enabled:true,font_size:0,color:'#FFFFD7',bold:false}},
  track_styles:[]
};
window.pywebview = { api: {
  review_init: async () => ({
    videoPath:'C:\\fake\\clip.mp4', videoUrl:'', mediaType:'video',
    subPath:'C:\\fake\\clip.zh-en.bilingual.srt',
    subPaths:['C:\\fake\\clip.zh-en.bilingual.srt','C:\\fake\\clip.en.srt','C:\\fake\\clip.ja.srt']
  }),
  load_subtitle: async (p) => { const [label,cues]=info(p);
    return {path:p, label, cues:JSON.parse(JSON.stringify(cues))}; },
  get_track_files: async () => ({ok:true, files:[]}),
  get_style: async () => ({ok:true, style:JSON.parse(JSON.stringify(STYLE_MOCK))}),
  save_style: async () => ({ok:true}),
  save_subtitle: async () => ({ok:true}),
  get_waveform: async () => ({ok:false}),
  pick_subtitle: async () => null,
  pick_subtitles: async () => ([]),
  render_video: async () => ({ok:true, path:'C:\\fake\\out.mp4', tracks:3}),
}};
setTimeout(() => window.dispatchEvent(new Event('pywebviewready')), 40);
</script>
"""

CHECKS = r"""
<script>
setTimeout(async () => {
  const R = {};
  const fire = (el, type) => el.dispatchEvent(new Event(type || 'input', {bubbles:true}));
  const set = (id, v, type) => { const el = document.getElementById(id); el.value = v; fire(el, type); };
  try {
    await new Promise(r => setTimeout(r, 1200));
    media = {paused:false, currentTime:0.5, videoHeight:1080, clientHeight:540,
             videoWidth:1920, duration:4, play:()=>{}, pause:()=>{}};
    S.cur = 0; syncOverlay();
    R.tracks = S.tracks.length;
    R.edit0 = S.editTrackId;
    R.rowCount0 = document.querySelectorAll('#trackList .tb-row').length;

    const primary = S.tracks.find(t => t.primary);
    const ja = S.tracks.find(t => (t.label || '') === '日本語');
    R.hasJa = !!ja;
    const jaId = ja.id;
    const extraGroup = () => document.querySelector('#subOverlay .ov-group[data-track="' + jaId + '"]');
    const extraEl = () => extraGroup() && extraGroup().firstElementChild;

    const jaRowEl = () => document.querySelector('#trackList .tb-row[data-id="' + jaId + '"]');

    // 1) 点击附加轨的「编辑此轨」→ 必须切轨 + 刷新逐句列表 + 面板进入附加轨作用域
    jaRowEl().querySelector('.tb-edit').click();
    R.editAfterClick = S.editTrackId === jaId;
    R.cueTextAfterSwitch = (document.querySelector('#cueBox .cue .c-text') || {}).textContent || '';
    R.scopeVisible = document.getElementById('spScope').style.display !== 'none';
    R.scopeText = document.getElementById('spScope').textContent;
    R.srcLabel = document.getElementById('spSrcLbl').textContent;
    R.transRowHidden = document.getElementById('spRowTrans').style.display === 'none';
    R.formSize0 = document.getElementById('stSize').value;
    R.formPos0 = document.getElementById('stPos').value;

    // 2) 面板改字号/位置/微调/颜色/加粗 → 只写附加轨
    set('stSize', '48');
    R.jaSize = ja.font_size;
    R.formSrcSizeSynced = document.getElementById('stSrcSize').value === '48';
    R.cardSize = jaRowEl().querySelector('.tb-size').value;
    R.styleSizeUntouched = S.style.font_size;
    R.extraFontSize = extraEl() ? extraEl().style.fontSize : '';
    const primarySizeBefore = document.getElementById('subOverlaySrc').style.fontSize;

    set('stPos', 'top');
    R.jaPos = ja.position;
    R.stylePosUntouched = S.style.position;
    R.extraTop = extraGroup().style.top;
    R.cardPos = jaRowEl().querySelector('.tb-pos').value;

    set('stOffset', '40');
    R.jaOffset = ja.offset;
    R.styleOffsetUntouched = S.style.offset;

    set('stSrcColor', '#00ff00');
    R.jaColor = (ja.color || '').toLowerCase();
    R.extraColor = extraEl() ? (extraEl().style.color || '').toLowerCase() : '';
    R.cardColor = (jaRowEl().querySelector('.tb-color').value || '').toLowerCase();

    const b = document.getElementById('stSrcBold');
    b.checked = true; fire(b, 'change');
    R.jaBold = ja.bold === true;
    R.extraWeight = extraEl() ? extraEl().style.fontWeight : '';

    // 3) 面板改描边色（全局）→ 仍全局生效，且不改主轨字号/位置
    set('stOutlineColor', '#ff0000');
    R.outlineGlobal = (S.style.outline_color || '').toLowerCase();
    R.extraShadow = extraEl() ? extraEl().style.textShadow : '';

    // 4) 在附加轨作用域下 collectStyle / 合成数据
    const cs = collectStyle();
    R.collectSize = cs.font_size;
    R.collectPos = cs.position;
    R.collectSrcColor = (cs.layers.src.color || '').toLowerCase();
    R.collectSrcOn = cs.layers.src.enabled;
    const ts = (cs.track_styles || []).find(x => x.key === ja.key) || {};
    R.tsSize = ts.font_size;
    R.tsPos = ts.position;
    R.tsOffset = ts.offset;
    R.tsColor = (ts.color || '').toLowerCase();
    const rt = buildRenderTracks(cs).find(x => x.label === '日本語') || {};
    const rs = rt.style || {};
    R.rtSize = rs.font_size;
    R.rtPos = rs.position;
    R.rtOffset = rs.offset;
    R.rtColor = (rs.color || '').toLowerCase();
    R.rtBold = rs.bold === true;

    // 5) 轨道卡片改字号 → 面板跟随刷新（两处控件是同一份数据）
    const cardSize = jaRowEl().querySelector('.tb-size');
    cardSize.value = '36'; fire(cardSize, 'input');
    R.cardEditToTrack = ja.font_size;
    R.cardEditToForm = document.getElementById('stSize').value;

    // 6) 点提示条「设主轨」→ 回主轨作用域，面板显示原主轨值
    document.getElementById('spScopePrimary').click();
    R.backPrimary = S.editTrackId === 'primary';
    R.backScopeHidden = document.getElementById('spScope').style.display === 'none';
    R.backSrcLabel = document.getElementById('spSrcLbl').textContent;
    R.backTransShown = document.getElementById('spRowTrans').style.display !== 'none';
    R.backSize = document.getElementById('stSize').value;
    R.backPos = document.getElementById('stPos').value;
    R.backColor = (document.getElementById('stSrcColor').value || '').toLowerCase();
    R.primarySizeAfter = document.getElementById('subOverlaySrc').style.fontSize;

    // 7) 在面板改主轨字号 → 主轨变化，附加轨不受影响（仍 36）
    set('stSize', '26');
    R.primaryNow = S.style.font_size;
    R.jaStill = ja.font_size;

    // 8) 删掉正在编辑的附加轨 → 自动回主轨，面板复位
    jaRowEl().querySelector('.tb-edit').click();
    jaRowEl().querySelector('.tb-del').click();
    R.afterDelEdit = S.editTrackId;
    R.afterDelTracks = S.tracks.length;
    R.afterDelScopeHidden = document.getElementById('spScope').style.display === 'none';
    R.afterDelCue = (document.querySelector('#cueBox .cue .c-text') || {}).textContent || '';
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
    if not os.path.isfile(EDGE):
        print("SKIP  Edge 不存在，跳过")
        return 0
    html = open(os.path.join(APP, "webui", "review.html"), encoding="utf-8").read()
    page = os.path.join(APP, "out", "_track_style_test.html")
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
    print("校对工作台 · 样式面板跟随编辑轨 · 验证")
    print("=" * 62)

    print("\n[1] 切换编辑轨")
    errs = [e for e in (d.get("errors") or []) if "ResizeObserver" not in e]
    chk("无运行时异常", not errs, str(errs[:3]))
    chk("无致命错误", "fatal" not in d, str(d.get("fatal", "")))
    chk("载入 3 条轨", d.get("tracks") == 3, str(d.get("tracks")))
    chk("初始在主轨", d.get("edit0") == "primary", str(d.get("edit0")))
    chk("点附加轨编辑后切轨生效", d.get("editAfterClick") is True)
    chk("切轨后逐句列表显示附加轨内容", d.get("cueTextAfterSwitch") == "こんにちは",
        str(d.get("cueTextAfterSwitch")))
    chk("显示附加轨作用域提示", d.get("scopeVisible") is True, str(d.get("scopeVisible")))
    chk("提示写明了轨名", "日本語" in str(d.get("scopeText") or ""), str(d.get("scopeText")))
    chk("原文标签变为本轨", d.get("srcLabel") == "本轨", str(d.get("srcLabel")))
    chk("译文行隐藏", d.get("transRowHidden") is True)
    chk("面板显示该轨字号", d.get("formSize0") == "0", str(d.get("formSize0")))

    print("\n[2] 面板编辑附加轨样式")
    chk("改字号写入附加轨", d.get("jaSize") == 48, str(d.get("jaSize")))
    chk("两个字号框同步", d.get("formSrcSizeSynced") is True)
    chk("轨道卡片字号跟随", d.get("cardSize") == "48", str(d.get("cardSize")))
    chk("主轨字号不被覆盖", d.get("styleSizeUntouched") == 30, str(d.get("styleSizeUntouched")))
    chk("预览附加轨字号变化", bool(d.get("extraFontSize")), str(d.get("extraFontSize")))
    chk("改位置写入附加轨", d.get("jaPos") == "top", str(d.get("jaPos")))
    chk("主轨位置不被覆盖", d.get("stylePosUntouched") == "bottom", str(d.get("stylePosUntouched")))
    chk("预览附加轨定位到顶部", bool(d.get("extraTop")), str(d.get("extraTop")))
    chk("轨道卡片位置跟随", d.get("cardPos") == "top", str(d.get("cardPos")))
    chk("改微调写入附加轨", d.get("jaOffset") == 40, str(d.get("jaOffset")))
    chk("主轨微调不被覆盖", d.get("styleOffsetUntouched") == 0, str(d.get("styleOffsetUntouched")))
    chk("改颜色写入附加轨", d.get("jaColor") == "#00ff00", str(d.get("jaColor")))
    chk("预览附加轨颜色变化", d.get("extraColor") in ("#00ff00", "rgb(0, 255, 0)"),
        str(d.get("extraColor")))
    chk("轨道卡片颜色跟随", d.get("cardColor") == "#00ff00", str(d.get("cardColor")))
    chk("改加粗写入附加轨", d.get("jaBold") is True)
    chk("预览附加轨加粗", d.get("extraWeight") == "700", str(d.get("extraWeight")))
    chk("描边色仍全局生效", d.get("outlineGlobal") == "#ff0000", str(d.get("outlineGlobal")))
    chk("描边色应用到附加轨", "255, 0, 0" in str(d.get("extraShadow") or ""), str(d.get("extraShadow")))

    print("\n[3] 收集与合成")
    chk("collectStyle 不污染主轨字号", d.get("collectSize") == 30, str(d.get("collectSize")))
    chk("collectStyle 不污染主轨位置", d.get("collectPos") == "bottom", str(d.get("collectPos")))
    chk("collectStyle 不污染主轨原文色", d.get("collectSrcColor") == "#ffffff",
        str(d.get("collectSrcColor")))
    chk("track_styles 含附加轨字号", d.get("tsSize") == 48, str(d.get("tsSize")))
    chk("track_styles 含附加轨位置", d.get("tsPos") == "top", str(d.get("tsPos")))
    chk("track_styles 含附加轨微调", d.get("tsOffset") == 40, str(d.get("tsOffset")))
    chk("track_styles 含附加轨颜色", d.get("tsColor") == "#00ff00", str(d.get("tsColor")))
    chk("合成轨道用附加轨字号", d.get("rtSize") == 48, str(d.get("rtSize")))
    chk("合成轨道用附加轨位置", d.get("rtPos") == "top", str(d.get("rtPos")))
    chk("合成轨道用附加轨微调", d.get("rtOffset") == 40, str(d.get("rtOffset")))
    chk("合成轨道用附加轨颜色", d.get("rtColor") == "#00ff00", str(d.get("rtColor")))
    chk("合成轨道用附加轨加粗", d.get("rtBold") is True)

    print("\n[4] 双向同步与回主轨")
    chk("卡片改字号写入该轨", d.get("cardEditToTrack") == 36, str(d.get("cardEditToTrack")))
    chk("卡片改字号同步到面板", d.get("cardEditToForm") == "36", str(d.get("cardEditToForm")))
    chk("设主轨按钮切回主轨", d.get("backPrimary") is True)
    chk("回主轨后提示隐藏", d.get("backScopeHidden") is True)
    chk("回主轨后标签恢复原文", d.get("backSrcLabel") == "原文", str(d.get("backSrcLabel")))
    chk("回主轨后译文行恢复", d.get("backTransShown") is True)
    chk("面板恢复主轨字号", d.get("backSize") == "30", str(d.get("backSize")))
    chk("面板恢复主轨位置", d.get("backPos") == "bottom", str(d.get("backPos")))
    chk("面板恢复主轨原文色", d.get("backColor") == "#ffffff", str(d.get("backColor")))
    chk("改主轨字号生效", d.get("primaryNow") == 26, str(d.get("primaryNow")))
    chk("附加轨字号不受主轨修改影响", d.get("jaStill") == 36, str(d.get("jaStill")))

    print("\n[5] 删除正在编辑的附加轨")
    chk("删除后回主轨", d.get("afterDelEdit") == "primary", str(d.get("afterDelEdit")))
    chk("剩余 2 条轨", d.get("afterDelTracks") == 2, str(d.get("afterDelTracks")))
    chk("删除后面板回主轨作用域", d.get("afterDelScopeHidden") is True)
    chk("删除后列表显示主轨内容", d.get("afterDelCue") == "Hello\n你好", str(d.get("afterDelCue")))

    print("\n" + "=" * 62)
    if fails:
        print(f"失败 {len(fails)} 项：{', '.join(fails)}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
