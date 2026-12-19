"""验证主界面按新设计改造后的布局与交互（3 Tab / 日志抽屉 / 统一状态栏）。

跑法：python tests/verify_main_layout.py
"""
from __future__ import annotations

import json
import os
import re
import subprocess

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

HOOK = """
<script>
window.__errs = [];
window.addEventListener('error', e => window.__errs.push('ERROR: ' + e.message + ' @' + e.lineno));
window.addEventListener('unhandledrejection', e => window.__errs.push('PROMISE: ' + String(e.reason)));
</script>
"""

MOCK = """
<script>
window.pywebview = { api: {
  get_env: async () => ({ffmpeg:true, device:'cuda', gpu_name:'GPU', version:'1'}),
  load_settings: async () => ({model:'turbo', language:'zh', translate:'en',
    formats:['srt'], max_chars:21, max_duration:7, compute_type:'auto',
    device:'auto', backend:'auto', provider:'deepseek', llm_model:'deepseek-chat'}),
  save_settings: async () => ({ok:true}),
  list_llm_providers: async () => ({ok:true, providers:[
    {id:'deepseek', name:'DeepSeek', base:'https://api.deepseek.com/v1',
     model:'deepseek-chat', key_url:'https://platform.deepseek.com/api_keys', note:'中文好'}],
    current:{provider:'deepseek', has_key:false, key_source:''}}),
  test_llm: async () => ({ok:true, elapsed:0.5, model:'deepseek-chat'}),
  open_url: async () => ({ok:true}),
  probe: async () => [], list_media: async () => [], pick_files: async () => [],
  pick_folder: async () => '', reveal: async () => ({ok:true}),
  resolve_dropped: async () => ({paths:[], need_dialog:true}),
  start_job: async () => ({ok:true}), cancel_job: async () => ({ok:true}),
  poll_events: async () => [],
}};
setTimeout(() => window.dispatchEvent(new Event('pywebviewready')), 40);
</script>
"""

CHECKS = r"""
<script>
setTimeout(async () => {
  const R = {};
  const q = s => document.querySelector(s);
  const qa = s => Array.from(document.querySelectorAll(s));
  const vis = el => !!el && el.offsetParent !== null;
  const R2 = el => { const r = el.getBoundingClientRect(); return {l:r.left, t:r.top, r:r.right, b:r.bottom, w:r.width, h:r.height}; };
  const wait = ms => new Promise(r => setTimeout(r, ms));
  // headless 虚拟时间下 CSS transition 不推进，测量前禁用抽屉过渡
  const noTr = document.createElement('style');
  noTr.textContent = '.log-drawer{transition:none!important}';
  document.head.appendChild(noTr);
  try {
    // 1. 旧常驻日志栏已移除，主区只剩 2 张卡
    R.noLogCard = !q('#logCard');
    R.mainCards = qa('.main > .card').length;

    // 2. 3 个 Tab
    const tabs = qa('#setTabs .tab-btn');
    R.tabCount = tabs.length;
    R.tabTexts = tabs.map(b => b.textContent.trim());
    const paneVis = () => qa('.tab-pane').filter(vis).map(p => p.dataset.tab);
    R.defaultPanes = paneVis();
    tabs[1].click(); await wait(60);
    R.outPanes = paneVis();
    // Tab2 格式四等分单行
    const chips = qa('#chipsFmt .chip').map(R2);
    R.fmtCount = chips.length;
    R.fmtSameRow = chips.every(c => Math.abs(c.t - chips[0].t) < 2);
    R.fmtEqualW = chips.every(c => Math.abs(c.w - chips[0].w) < 2);
    R.fmtW = Math.round(chips[0] ? chips[0].w : 0);
    // 横向开关卡片：标题在左、开关在右
    const cardChecks = ['sBurn','sMux','sDesub'].map(id => {
      const sw = q('#' + id).closest('.sw-card');
      const st = sw.querySelector('.st').getBoundingClientRect();
      const lab = sw.querySelector('label.sw').getBoundingClientRect();
      return {id, ok: lab.left > st.left + sw.getBoundingClientRect().width / 2};
    });
    R.swCards = cardChecks;
    // 去除原字幕子项按需展开
    const dbox = q('#desubBox');
    R.desubBoxOff = getComputedStyle(dbox).display === 'none';
    const cb = q('#sDesub'); cb.checked = true; cb.dispatchEvent(new Event('change', {bubbles:true}));
    await wait(60);
    R.desubBoxOn = vis(dbox) && vis(q('#rowDesubOpt'));
    const posBtns = qa('#segDesubPos button');
    posBtns[2].click(); await wait(40);
    R.desubManualOn = vis(q('#rowDesubManual'));
    // 一屏完整展示 Tab2
    const paneOut = q('.tab-pane[data-tab="out"]');
    const bd = paneOut.parentElement;
    R.tab2Fits = paneOut.scrollHeight <= bd.clientHeight + 6;

    // Tab3
    tabs[2].click(); await wait(60);
    R.advPanes = paneVis();
    const rc = (id) => R2(q('#' + id));
    const c1 = rc('sChars'), d1 = rc('sDur');
    R.charsDurSameRow = Math.abs(c1.t - d1.t) < 2 && d1.l > c1.r - 2;
    const sem = q('#sSemantic').closest('.sw-card');
    R.semanticCard = !!sem && sem.getBoundingClientRect().left < q('#sSemantic').getBoundingClientRect().left;
    const beam = q('#sBeam');
    R.beamW = Math.round(beam.getBoundingClientRect().width);
    R.beamText = beam.options[beam.selectedIndex].textContent;
    R.infoBar = !!q('.info-bar') && q('.info-bar').textContent.includes('想再快一点') && vis(q('.info-bar'));
    const cp = rc('sCompute'), dv = rc('sDevice');
    R.computeDevSameRow = Math.abs(cp.t - dv.t) < 2 && dv.l > cp.r - 2;

    // Tab1：大模型卡片聚合并排
    tabs[0].click(); await wait(60);
    const card = q('.llm-card');
    R.llmCardIds = ['sProvider','sLlmModel','sApiKey','sApiBase','btnTestLlm','sGloss']
      .every(id => card && card.contains(q('#' + id)));
    const kw = q('.key-wrap');
    R.eyeInsideWrap = kw && kw.contains(q('#sApiKey')) && kw.contains(q('#btnToggleKey'));
    const ir = R2(q('#sApiKey')), er = R2(q('#btnToggleKey'));
    R.eyeAtRight = er.l > ir.l + ir.w * 0.7 && er.b <= ir.b + 2;
    const keyEl = q('#sApiKey');
    const t0 = keyEl.type;
    q('#btnToggleKey').click();
    const t1 = keyEl.type, on1 = q('#btnToggleKey').classList.contains('on');
    q('#btnToggleKey').click();
    R.eyeToggle = t0 === 'password' && t1 === 'text' && on1 && keyEl.type === 'password';
    const br = R2(q('#sApiBase')), tr = R2(q('#btnTestLlm'));
    R.baseTestSameRow = Math.abs(br.b - tr.b) < 12 && tr.l > br.l + br.w - 2;
    const m1 = rc('sModel'), l1 = rc('sLang');
    R.modelLangSameRow = Math.abs(m1.t - l1.t) < 2 && l1.l > m1.l;
    R.llmVisible = vis(q('#sProvider')) && vis(q('#sApiBase')) && vis(q('#btnTestLlm'));

    // 3. 底栏：进度条贴顶、左状态+日志、右主操作
    const bottom = q('.bottom'), bdR = R2(bottom);
    const barR = R2(q('#bar'));
    R.barFlush = Math.abs(barR.t - bdR.t) <= 1.5;
    R.barH = barR.h;
    const stat = R2(q('.b-stat')), act = R2(q('.b-act'));
    R.statLeftActRight = stat.l < bdR.l + 30 && act.l > stat.r - 2 && act.r <= bdR.r + 1;
    R.stageLeft = q('#bStage').textContent.trim() === '就绪' && stat.l <= R2(q('#bStage')).l;
    R.rightBtns = ['btnReview','btnRun'].every(id => q('.b-act').contains(q('#' + id)));

    // 4. 日志抽屉：默认收起，点击展开，错误角标展开清零
    const dr = q('#logDrawer');
    R.drawerExists = !!dr;
    R.drawerDefaultClosed = !!dr && !dr.classList.contains('on') && getComputedStyle(dr).visibility === 'hidden';
    const tgl = q('#btnToggleLog');
    R.logBtnInBar = q('.b-stat').contains(tgl) && tgl.textContent.includes('处理日志');
    tgl.click(); await wait(260);
    const drR = R2(dr);
    R.drawerOpen = dr.classList.contains('on') && getComputedStyle(dr).visibility === 'visible';
    R.drClass = dr.className;
    R.drVis = getComputedStyle(dr).visibility;
    R.drTf = getComputedStyle(dr).transform;
    R.drawerAbove = drR.b <= bdR.t + 2;
    R.drawerWide = drR.w >= bdR.w - 4;
    tgl.click(); await wait(260);
    R.drawerClosedAgain = !dr.classList.contains('on');
    window.logLine('模拟错误', 'err'); await wait(30);
    const badge = q('#logBadge');
    R.badgeShown = badge.style.display !== 'none' && badge.textContent === '1';
    R.logNum = q('#logNum').textContent;
    tgl.click(); await wait(260);
    R.badgeCleared = q('#logBadge').style.display === 'none' && !dr.classList.contains('on') === false;
    R.lgCount = qa('#logBox .lg').length;

    R.errors = window.__errs || [];
  } catch (e) {
    R.fatal = e.message + ' | ' + (e.stack || '').split('\n')[1];
    R.errors = window.__errs || [];
  }
  document.title = 'RESULT:' + JSON.stringify(R);
}, 1800);
</script>
"""


def main() -> int:
    html = open(os.path.join(APP, "webui", "index.html"), encoding="utf-8").read()
    page = os.path.join(APP, "out", "_mainlayout.html")
    os.makedirs(os.path.dirname(page), exist_ok=True)
    with open(page, "w", encoding="utf-8") as f:
        f.write(html.replace("</head>", HOOK + "</head>").replace("</body>", MOCK + CHECKS + "</body>"))
    p = page.replace("\\", "/")
    r = subprocess.run(
        [EDGE, "--headless=new", "--disable-gpu", "--window-size=1280,800",
         "--virtual-time-budget=6000", "--dump-dom", f"file:///{p}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    m = re.search(r"<title>RESULT:(.*?)</title>", r.stdout or "", re.S)
    if not m:
        print("未能取到结果")
        print((r.stdout or "")[:400])
        return 1
    d = json.loads(m.group(1))
    fails = []

    def chk(name, cond, detail=""):
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + ("" if cond else f"   {detail}"))
        if not cond:
            fails.append(name)

    print("=" * 62)
    print("主界面新设计布局 · 验证")
    print("=" * 62)
    errs = [e for e in (d.get("errors") or []) if "ResizeObserver" not in e]
    chk("无运行时异常", not errs, str(errs[:3]))
    chk("无致命错误", "fatal" not in d, str(d.get("fatal", "")))
    chk("旧常驻日志栏已移除", d.get("noLogCard") is True and d.get("mainCards") == 2, str(d.get("mainCards")))
    chk("3 个 Tab 文案正确", d.get("tabCount") == 3 and d.get("tabTexts") == ["识别与翻译", "输出与成片", "排版与高级"], str(d.get("tabTexts")))
    chk("默认选中识别与翻译", d.get("defaultPanes") == ["asr"], str(d.get("defaultPanes")))
    chk("切换到输出与成片", d.get("outPanes") == ["out"], str(d.get("outPanes")))
    chk("四格式单行等宽", d.get("fmtCount") == 4 and d.get("fmtSameRow") and d.get("fmtEqualW"), str(d))
    chk("成片开关卡片左标题右开关", all(x.get("ok") for x in d.get("swCards", [])), str(d.get("swCards")))
    chk("去除原字幕子项按需展开", d.get("desubBoxOff") and d.get("desubBoxOn") and d.get("desubManualOn"), str(d))
    chk("输出与成片一屏展示", d.get("tab2Fits") is True, str(d.get("tab2Fits")))
    chk("切换到排版与高级", d.get("advPanes") == ["adv"], str(d.get("advPanes")))
    chk("每行字数/单条时长双列", d.get("charsDurSameRow") is True)
    chk("语义断句独立开关卡片", d.get("semanticCard") is True)
    chk("搜索宽度下拉完整宽度", d.get("beamW", 0) >= 400 and "推荐" in (d.get("beamText") or ""), str(d.get("beamW")))
    chk("加速提示信息条", d.get("infoBar") is True)
    chk("模型精度/推理设备双列", d.get("computeDevSameRow") is True)
    chk("大模型配置浅灰卡片聚合", d.get("llmCardIds") is True)
    chk("模型/语言双列", d.get("modelLangSameRow") is True)
    chk("API Key 眼睛内嵌输入框右侧", d.get("eyeInsideWrap") and d.get("eyeAtRight"), str(d))
    chk("眼睛按钮切换可见性", d.get("eyeToggle") is True)
    chk("接口地址与测试连接同行", d.get("baseTestSameRow") is True)
    chk("大模型配置区展开", d.get("llmVisible") is True)
    chk("进度条贴合底栏顶边", d.get("barFlush") is True, str(d.get("barH")))
    chk("状态栏左状态右操作", d.get("statLeftActRight") and d.get("stageLeft") and d.get("rightBtns"))
    chk("日志抽屉存在且默认收起", d.get("drawerExists") and d.get("drawerDefaultClosed"))
    chk("状态栏左下日志入口", d.get("logBtnInBar") is True)
    chk("点击展开抽屉并贴于底栏上方", d.get("drawerOpen") and d.get("drawerAbove") and d.get("drawerWide"), str(d))
    chk("再次点击收起", d.get("drawerClosedAgain") is True)
    chk("收起时错误显示角标与条数", d.get("badgeShown") is True and d.get("logNum") == "(1)", str(d.get("logNum")))
    chk("展开后角标清零并写入日志", d.get("badgeCleared") is True and d.get("lgCount") == 1, str(d.get("lgCount")))
    print("=" * 62)
    if fails:
        print("失败 " + str(len(fails)) + " 项：" + ", ".join(fails))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
