"""验证启动初期（pywebview 还没注入 api 时）界面交互已经可用。

背景：所有按钮绑定原先都写在 boot() 里，而 boot() 要等 apiReady()。
WebView2 冷启动时页面先显示、api 后注入，这段时间点「眼睛」按钮/切 Tab
毫无反应，用户只能反复点等它「生效」。修复后纯前端交互在脚本解析完
就立即绑定，不应再出现这段无响应窗口。

跑法：python tests/verify_early_ui.py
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

# 故意延迟注入 api（模拟 pywebview 冷启动），1200ms 后才出现 window.pywebview
MOCK = """
<script>
setTimeout(() => {
  window.pywebview = { api: {
    get_env: async () => ({ffmpeg:true, device:'cuda', gpu_name:'GPU', version:'1'}),
    load_settings: async () => ({model:'turbo', language:'zh', translate:'en',
      formats:['srt'], max_chars:21, max_duration:7, compute_type:'auto',
      device:'auto', backend:'auto', provider:'deepseek', llm_model:'deepseek-chat'}),
    save_settings: async (s) => { window.__saved = s; return {ok:true}; },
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
  setTimeout(() => window.dispatchEvent(new Event('pywebviewready')), 60);
}, 1200);
</script>
"""

CHECKS = r"""
<script>
(async () => {
  const R = { phaseA: {}, phaseB: {} };
  const q = s => document.querySelector(s);
  const qa = s => Array.from(document.querySelectorAll(s));
  const wait = ms => new Promise(r => setTimeout(r, ms));
  try {
    // ---- 阶段 A：api 还没注入，窗口已经可见 ----
    await wait(60);
    R.phaseA.noApi = !window.pywebview;

    // 眼睛按钮：纯 DOM 切换，立刻生效
    const keyEl = q('#sApiKey'), tk = q('#btnToggleKey');
    const t0 = keyEl.type;
    tk.click();
    const t1 = keyEl.type, on1 = tk.classList.contains('on');
    tk.click();
    const t2 = keyEl.type;
    R.phaseA.eyeToggle = t0 === 'password' && t1 === 'text' && on1 && t2 === 'password';

    // 设置 Tab 切换
    const tabs = qa('#setTabs .tab-btn');
    tabs[1].click();
    await wait(30);
    R.phaseA.tabOut = qa('.tab-pane').filter(p => p.offsetParent !== null).map(p => p.dataset.tab);
    tabs[0].click();
    await wait(30);

    // 格式 chip：切了要生效（并且改动不能被启动时的旧配置恢复冲掉）
    const chipAss = qa('#chipsFmt .chip').find(c => c.dataset.v === 'ass');
    chipAss.click();
    R.phaseA.chipOn = chipAss.classList.contains('on');

    // 日志抽屉
    q('#btnToggleLog').click();
    R.phaseA.drawerOpen = q('#logDrawer').classList.contains('on');
    q('#btnToggleLog').click();

    // ---- 阶段 B：api 已注入、boot 跑完 ----
    await wait(2600);
    R.phaseB.hasApi = !!window.pywebview;
    R.phaseB.booted = /就绪/.test((q('#envTxt') || {}).textContent || '');
    R.phaseB.chipKept = chipAss.classList.contains('on');
    R.phaseB.eyeStill = (() => {
      const el = q('#sApiKey'), b = q('#btnToggleKey');
      el.type = 'password'; b.classList.remove('on');
      b.click();
      const ok = el.type === 'text';
      b.click();
      return ok && el.type === 'password';
    })();
    const sv = window.__saved || {};
    R.phaseB.savedFormats = sv.formats || null;
    R.phaseB.savedProvider = sv.provider || '';
    R.phaseB.errors = window.__errs || [];
  } catch (e) {
    R.fatal = e.message + ' | ' + (e.stack || '').split('\n')[1];
    R.errors = window.__errs || [];
  }
  document.title = 'RESULT:' + JSON.stringify(R);
})();
</script>
"""


def main() -> int:
    html = open(os.path.join(APP, "webui", "index.html"), encoding="utf-8").read()
    page = os.path.join(APP, "out", "_earlyui.html")
    os.makedirs(os.path.dirname(page), exist_ok=True)
    with open(page, "w", encoding="utf-8") as f:
        f.write(html.replace("</head>", HOOK + "</head>").replace("</body>", MOCK + CHECKS + "</body>"))
    p = page.replace("\\", "/")
    r = subprocess.run(
        [EDGE, "--headless=new", "--disable-gpu", "--window-size=1280,800",
         "--virtual-time-budget=9000", "--dump-dom", f"file:///{p}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    m = re.search(r"<title>RESULT:(.*?)</title>", r.stdout or "", re.S)
    if not m:
        print("未能取到结果")
        print((r.stdout or "")[:400])
        return 1
    d = json.loads(m.group(1))
    a, b = d.get("phaseA", {}), d.get("phaseB", {})
    fails = []

    def chk(name, cond, detail=""):
        print(f"  {'PASS' if cond else 'FAIL'}  {name}" + ("" if cond else f"   {detail}"))
        if not cond:
            fails.append(name)

    print("=" * 62)
    print("启动初期交互可用性 · 验证")
    print("=" * 62)
    errs = [e for e in (b.get("errors") or d.get("errors") or []) if "ResizeObserver" not in e]
    chk("无运行时异常", not errs, str(errs[:3]))
    chk("无致命错误", "fatal" not in d, str(d.get("fatal", "")))
    chk("阶段A确为 api 未注入", a.get("noApi") is True)
    chk("api 未就绪时眼睛按钮已可切换", a.get("eyeToggle") is True, str(a))
    chk("api 未就绪时 Tab 可切换", a.get("tabOut") == ["out"], str(a.get("tabOut")))
    chk("api 未就绪时格式 chip 可点击", a.get("chipOn") is True)
    chk("api 未就绪时日志抽屉可展开", a.get("drawerOpen") is True)
    chk("api 注入后正常 boot", b.get("hasApi") and b.get("booted"), str(b))
    chk("启动前的改动未被旧配置覆盖", b.get("chipKept") is True)
    chk("启动前改动被补存到后端", "ass" in (b.get("savedFormats") or []), str(b.get("savedFormats")))
    chk("补存时服务商已填好", b.get("savedProvider") == "deepseek", str(b.get("savedProvider")))
    chk("启动后眼睛按钮仍正常", b.get("eyeStill") is True)
    print("=" * 62)
    if fails:
        print("失败 " + str(len(fails)) + " 项：" + ", ".join(fails))
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
