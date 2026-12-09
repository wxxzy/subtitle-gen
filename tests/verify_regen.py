"""验证「预览后重新生成」：只重跑选中的文件，不碰其它已完成任务。

沿用 verify_llm_config.py 的做法：Edge 无头加载 + mock pywebview API +
把结果写进 document.title 再 dump-dom 取回。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

ERROR_HOOK = """
<script>
window.__errs = [];
window.__starts = [];
window.__reviews = [];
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
window.pywebview = { api: {
  get_env: async () => ({ffmpeg:true, device:'cpu', gpu_name:'', version:'1.1.0'}),
  load_settings: async () => ({model:'turbo', language:'', formats:['srt'],
                               compute_type:'int8', device:'auto', backend:'llm'}),
  save_settings: async () => ({ok:true}),
  list_llm_providers: async () => ({ok:true, providers:[], current:{provider:'',base:'',has_key:false}}),
  test_llm: async () => ({ok:true, elapsed:0.1}),
  open_url: async () => ({ok:true}),
  probe: async () => [], list_media: async () => [], pick_files: async () => [],
  pick_folder: async () => '', reveal: async () => ({ok:true}),
  resolve_dropped: async () => ({paths:[], need_dialog:true}),
  start_job: async (p) => { window.__starts.push(p); return {ok:true}; },
  cancel_job: async () => ({ok:true}),
  open_review: async (v, s) => { window.__reviews.push([v, s]); return {ok:true}; },
  poll_events: async () => [],
}};
setTimeout(() => window.dispatchEvent(new Event('pywebviewready')), 40);
</script>
"""

CHECKS = """
<script>
setTimeout(async () => {
  const R = {};
  try {
    await new Promise(r => setTimeout(r, 900));   // 等 boot 完成

    const A = {id:1, path:'C:\\\\videos\\\\a.mp4', name:'a.mp4', ext:'.mp4',
               status:'done', preview:[{index:1,start:0,end:1,text:'hello'}]};
    const B = {id:2, path:'C:\\\\videos\\\\b.mp4', name:'b.mp4', ext:'.mp4',
               status:'done', preview:[{index:1,start:0,end:1,text:'world'}]};
    S.queue = [A, B];
    S.preview = [];
    S.outputs = ['C:\\\\videos\\\\a.srt'];
    renderQueue();

    // 已完成的每一行都要有重做按钮
    R.re_buttons = document.querySelectorAll('#qList [data-re]').length;
    R.del_buttons = document.querySelectorAll('#qList [data-del]').length;

    // 预览弹层里也要有「重新生成」
    R.btn_exists = !!document.getElementById('btnPvRegen');
    showPreview(A);
    R.mask_on = document.getElementById('mask').classList.contains('on');

    // 样式入口：应带上视频和对应字幕打开工作台
    S.outputs = ['C:\\\\videos\\\\a.zh.srt', 'C:\\\\videos\\\\b.srt'];
    document.getElementById('btnPvStyle').click();
    await new Promise(r => setTimeout(r, 180));
    R.review_count = window.__reviews.length;
    R.review_args = window.__reviews.length ? window.__reviews[0] : [];
    showPreview(A);   // 重新打开，继续测重做

    // 点它 -> 只重跑 A
    document.getElementById('btnPvRegen').click();
    await new Promise(r => setTimeout(r, 300));

    R.start_count = window.__starts.length;
    R.started_paths = window.__starts.length ? window.__starts[0].paths : [];
    R.status_a = A.status;
    R.status_b = B.status;
    R.mask_off = !document.getElementById('mask').classList.contains('on');

    // 主按钮的回调不能把 MouseEvent 当 onlyPaths 传进去。
    // 先解除运行态让按钮可用（重跑期间它本来就是禁用的，点了没意义）。
    S.running = false;
    renderQueue();
    document.getElementById('btnRun').click();
    await new Promise(r => setTimeout(r, 100));
    R.start_count_after_run = window.__starts.length;
    R.run_paths = window.__starts.length > 1 ? window.__starts[1].paths : [];

    R.errors = window.__errs || [];
  } catch(e) {
    R.fatal = e.message + ' | ' + (e.stack||'').split('\\n')[1];
    R.errors = window.__errs || [];
  }
  document.title = 'RESULT:' + JSON.stringify(R);
}, 1600);
</script>
"""


def main() -> int:
    html = open(os.path.join(APP, "webui", "index.html"), encoding="utf-8").read()
    page = os.path.join(APP, "out", "_regen_test.html")
    os.makedirs(os.path.dirname(page), exist_ok=True)
    with open(page, "w", encoding="utf-8") as f:
        f.write(html.replace("</head>", ERROR_HOOK + "</head>")
                    .replace("</body>", MOCK + CHECKS + "</body>"))

    p = page.replace("\\", "/")
    r = subprocess.run(
        [EDGE, "--headless=new", "--disable-gpu", "--virtual-time-budget=8000",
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
    print("预览后重新生成 · 验证")
    print("=" * 62)

    print("\n[1] 无 JS 错误")
    errs = [e for e in (d.get("errors") or []) if "ResizeObserver" not in e]
    chk("无运行时异常", not errs, str(errs[:3]))
    chk("无致命错误", "fatal" not in d, str(d.get("fatal", "")))

    print("\n[2] 入口")
    chk("预览弹层有重做按钮", d.get("btn_exists") is True, str(d.get("btn_exists")))
    chk("已完成队列行有重做按钮", d.get("re_buttons") == 2, str(d.get("re_buttons")))
    chk("删除按钮仍在", d.get("del_buttons") == 2, str(d.get("del_buttons")))

    print("\n[3] 样式预览入口")
    chk("打开工作台一次", d.get("review_count") == 1, str(d.get("review_count")))
    args = d.get("review_args") or []
    chk("带上对应视频", len(args) > 0 and args[0] == "C:\\videos\\a.mp4", str(args))
    chk("带上对应字幕", len(args) > 1 and "a.zh.srt" in (args[1] or ""), str(args))

    print("\n[4] 预览后重做")
    chk("预览已打开", d.get("mask_on") is True, str(d.get("mask_on")))
    chk("点后预览已关闭", d.get("mask_off") is True, str(d.get("mask_off")))
    chk("只启动一次任务", d.get("start_count") == 1, str(d.get("start_count")))
    started = d.get("started_paths") or []
    chk("只重跑选中的文件", started == ["C:\\videos\\a.mp4"], str(started))
    chk("该文件回到待处理", d.get("status_a") == "idle", str(d.get("status_a")))
    chk("另一个文件不受影响", d.get("status_b") == "done", str(d.get("status_b")))

    print("\n[5] 按钮回调参数")
    chk("主按钮再次可启动", d.get("start_count_after_run") == 2,
        str(d.get("start_count_after_run")))
    chk("主按钮不误传事件对象", d.get("run_paths") == ["C:\\videos\\a.mp4"],
        str(d.get("run_paths")))

    print("\n" + "=" * 62)
    if fails:
        print(f"失败 {len(fails)} 项：{', '.join(fails)}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
