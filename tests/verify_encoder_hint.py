"""验证「最终合成提示 CPU / GPU 编码方式」。

覆盖：
  - encoder_label：nvenc / x264 / x265 的中文标签（GPU 快、CPU 慢）
  - FFmpeg.plan_encoder：auto 下按 NVENC 可用性预判 GPU/CPU，强制 x264 走 CPU，hevc 对应 hevc_nvenc / x265；
    并按输出分辨率判断硬件单边上限（H.264 4096 / HEVC 8192，超限 auto 回退 CPU 且带 reason）
  - fit_size：按 max_height 等比缩放（4320×7680 → 2160×3840 / 2304×4096）
  - ReviewApi.encoder_info：合成前预判接口（带 max_height 时能识别「原尺寸 + H.264 超限」）
  - burn 带 progress_cb：首个及后续回调都带 encoder 与阶段（仅 CPU=「CPU 编码」，NVENC=「烧录编码」）；
    超 4096 原尺寸 auto 直接走 CPU（阶段「CPU 编码」不是「回退」），强制 nvenc 明确报错；
    缩到 ≤3840 后回到 GPU；HEVC 源走 NVDEC 硬解 + NVENC 可正常烧录
  - ReviewApi.render_video 返回值含 elapsed
  - 前端（Edge headless）：合成面板显示当前编码方式；超限时提示 4096/HEVC；
    分辨率下拉含 3840 / 4096 档位；合成中/完成后都明确标出 CPU 或 GPU
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile

APP = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, APP)

EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"

FAILS: list[str] = []


def chk(name: str, cond, detail: str = ""):
    ok = bool(cond)
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + ("" if ok else f"   {detail}"))
    if not ok:
        FAILS.append(name)


def banner(t: str):
    print("\n" + "=" * 64)
    print(t)
    print("=" * 64)


def test_encoder_label():
    banner("[1] encoder_label · CPU/GPU 中文标签")
    from subgen.audio import encoder_label
    chk("nvenc -> GPU + NVENC",
        "GPU" in encoder_label("nvenc") and "NVENC" in encoder_label("nvenc"),
        encoder_label("nvenc"))
    chk("x264 -> CPU 且标注较慢",
        "CPU" in encoder_label("x264") and "x264" in encoder_label("x264")
        and "慢" in encoder_label("x264"), encoder_label("x264"))
    chk("x265 -> CPU 且含 x265",
        "CPU" in encoder_label("x265") and "x265" in encoder_label("x265"),
        encoder_label("x265"))
    chk("未知 -> 空串", encoder_label("") == "", repr(encoder_label("")))


def test_plan_encoder():
    banner("[2] plan_encoder · 预判 GPU / CPU（含分辨率上限）")
    import subgen.audio as audio_mod
    from subgen.audio import FFmpeg, fit_size
    ff = FFmpeg()
    orig = audio_mod._nvenc_available
    try:
        audio_mod._nvenc_available = lambda _f, _c="h264_nvenc": True
        p = ff.plan_encoder("h264")
        chk("NVENC 可用 -> GPU", p.get("encoder") == "nvenc" and p.get("gpu") is True, str(p))
        p = ff.plan_encoder("hevc")
        chk("hevc 走对应 NVENC",
            p.get("encoder") == "nvenc" and p.get("codec") == "hevc", str(p))
        p = ff.plan_encoder("h264", encoder="x264")
        chk("强制 x264 -> CPU", p.get("encoder") == "x264" and p.get("gpu") is False, str(p))

        # 分辨率判断：H.264 单边上限 4096（NVIDIA 全系 GPU 一样），HEVC 8192
        p = ff.plan_encoder("h264", width=4096, height=4096)
        chk("H.264 4096×4096 边界仍走 GPU",
            p.get("encoder") == "nvenc" and p.get("reason") == "", str(p))
        p = ff.plan_encoder("h264", width=4320, height=7680)
        chk("H.264 4320×7680 超限 -> CPU 且带原因/上限",
            p.get("encoder") == "x264" and p.get("gpu") is False
            and p.get("reason") == "nvenc_max_resolution"
            and p.get("limit") == 4096, str(p))
        p = ff.plan_encoder("h264", width=4098, height=2304)
        chk("H.264 单边 4098 即超限 -> CPU",
            p.get("encoder") == "x264" and p.get("reason") == "nvenc_max_resolution", str(p))
        p = ff.plan_encoder("h264", width=2160, height=3840)
        chk("H.264 2160×3840（≤4096）-> GPU",
            p.get("encoder") == "nvenc" and p.get("reason") == "", str(p))
        p = ff.plan_encoder("hevc", width=4320, height=7680)
        chk("HEVC 4320×7680 原尺寸 -> GPU（上限 8192）",
            p.get("encoder") == "nvenc" and p.get("limit") == 8192
            and p.get("reason") == "", str(p))
        p = ff.plan_encoder("h264", width=4320, height=7680, encoder="nvenc")
        chk("强制 nvenc 超限：仍报 nvenc 并标原因（burn 会报错）",
            p.get("encoder") == "nvenc"
            and p.get("reason") == "nvenc_max_resolution", str(p))

        chk("fit_size 原尺寸（0）不变", fit_size(4320, 7680, 0) == (4320, 7680))
        chk("fit_size ≤3840 -> 2160×3840", fit_size(4320, 7680, 3840) == (2160, 3840),
            str(fit_size(4320, 7680, 3840)))
        chk("fit_size ≤4096 -> 2304×4096", fit_size(4320, 7680, 4096) == (2304, 4096),
            str(fit_size(4320, 7680, 4096)))

        audio_mod._nvenc_available = lambda _f, _c="h264_nvenc": False
        p = ff.plan_encoder("h264")
        chk("NVENC 不可用 -> CPU x264",
            p.get("encoder") == "x264" and p.get("gpu") is False, str(p))
        p = ff.plan_encoder("hevc")
        chk("NVENC 不可用 + hevc -> CPU x265",
            p.get("encoder") == "x265" and p.get("gpu") is False, str(p))
    finally:
        audio_mod._nvenc_available = orig


def test_encoder_info():
    banner("[3] ReviewApi.encoder_info · 合成前提示接口")
    import subgen.audio as audio_mod
    from subgen import review as rv
    api = rv.ReviewApi()
    orig = audio_mod._nvenc_available
    orig_init = dict(rv._INIT)
    orig_vs = audio_mod.FFmpeg.video_size
    tmp = tempfile.mkdtemp(prefix="subgen_encinfo_")
    fake_video = os.path.join(tmp, "big.mp4")
    with open(fake_video, "wb") as f:
        f.write(b"x")
    try:
        audio_mod._nvenc_available = lambda _f, _c="h264_nvenc": True
        r = api.encoder_info("h264")
        chk("返回 ok + GPU 预判",
            r.get("ok") is True and r.get("encoder") == "nvenc" and r.get("gpu") is True, str(r))
        audio_mod._nvenc_available = lambda _f, _c="h264_nvenc": False
        r = api.encoder_info("h264")
        chk("返回 ok + CPU 预判",
            r.get("ok") is True and r.get("encoder") == "x264" and r.get("gpu") is False, str(r))
        r = api.encoder_info("hevc")
        chk("hevc 预判为 x265", r.get("ok") is True and r.get("encoder") == "x265", str(r))

        # 带真实分辨率：4320×7680 源 + H.264 + 原尺寸 → 必须预告 CPU 并说明原因
        audio_mod._nvenc_available = lambda _f, _c="h264_nvenc": True
        audio_mod.FFmpeg.video_size = lambda self, _p: (4320, 7680)
        with rv._INIT_LOCK:
            rv._INIT["videoPath"] = fake_video
        r = api.encoder_info("h264", 0)
        chk("4320×7680 原尺寸 + H.264 -> CPU 且带 reason/limit",
            r.get("ok") is True and r.get("encoder") == "x264"
            and r.get("reason") == "nvenc_max_resolution"
            and r.get("limit") == 4096
            and (r.get("width"), r.get("height")) == (4320, 7680), str(r))
        r = api.encoder_info("h264", 3840)
        chk("4320×7680 + H.264 + ≤3840 -> GPU（输出 2160×3840）",
            r.get("ok") is True and r.get("encoder") == "nvenc"
            and (r.get("width"), r.get("height")) == (2160, 3840), str(r))
        r = api.encoder_info("h264", 4096)
        chk("4320×7680 + H.264 + ≤4096 -> GPU（输出 2304×4096）",
            r.get("ok") is True and r.get("encoder") == "nvenc"
            and (r.get("width"), r.get("height")) == (2304, 4096), str(r))
        r = api.encoder_info("hevc", 0)
        chk("4320×7680 原尺寸 + HEVC -> GPU",
            r.get("ok") is True and r.get("encoder") == "nvenc"
            and r.get("reason") == "", str(r))
    finally:
        audio_mod._nvenc_available = orig
        audio_mod.FFmpeg.video_size = orig_vs
        with rv._INIT_LOCK:
            rv._INIT.clear()
            rv._INIT.update(orig_init)
        try:
            os.remove(fake_video)
            os.rmdir(tmp)
        except OSError:
            pass


def test_burn_stage():
    banner("[4] burn · 进度回调带编码方式与阶段")
    import subgen.audio as audio_mod
    from subgen.audio import FFmpeg
    ff = FFmpeg()
    if not os.path.isfile(ff.ffmpeg):
        print("  SKIP  ffmpeg 不存在，跳过真实烧录")
        return
    with tempfile.TemporaryDirectory() as d:
        video = os.path.join(d, "src.mp4")
        ass = os.path.join(d, "s.ass")
        out = os.path.join(d, "out.mp4")
        gen = subprocess.run(
            [ff.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
             "-f", "lavfi", "-i", "color=c=navy:s=320x180:d=1",
             "-pix_fmt", "yuv420p", video],
            capture_output=True, text=True, timeout=120)
        chk("生成测试视频", gen.returncode == 0, (gen.stderr or "")[-200:])
        with open(ass, "w", encoding="utf-8") as f:
            f.write(
                "[Script Info]\nScriptType: v4.00+\nPlayResX: 320\nPlayResY: 180\n\n"
                "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
                "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, "
                "Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                "Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,1,0,2,10,10,10,1\n\n"
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,HI\n")
        events = []
        ff.burn(video, ass, out, encoder="x264", progress_cb=lambda info: events.append(dict(info)))
        chk("CPU 强制模式合成成功", os.path.isfile(out) and os.path.getsize(out) > 500)
        first = events[0] if events else {}
        chk("首个回调标明 CPU 编码",
            first.get("encoder") == "x264" and "CPU" in (first.get("stage") or ""), str(first))
        chk("后续回调也带阶段与编码器",
            bool(events) and all(e.get("encoder") == "x264" and "CPU" in (e.get("stage") or "")
                                 for e in events), str(events[-1] if events else None)[:120])
        chk("last_encoder 记为 x264", ff.last_encoder == "x264", ff.last_encoder)

        # NVENC 可用时（本机 GPU 支持）首个回调应走 GPU 编码
        if audio_mod._nvenc_available(ff.ffmpeg, "h264_nvenc"):
            ev2 = []
            ff.burn(video, ass, os.path.join(d, "out_gpu.mp4"), encoder="auto",
                    progress_cb=lambda info: ev2.append(dict(info)))
            f2 = ev2[0] if ev2 else {}
            chk("NVENC 可用时首个回调走 GPU",
                f2.get("encoder") == "nvenc" and "烧录" in (f2.get("stage") or ""), str(f2))

        # NVDEC 硬解探测：返回布尔值，不抛异常
        hw = audio_mod._hwdec_available(ff.ffmpeg, "hevc_cuvid")
        chk("NVDEC hevc_cuvid 探测返回布尔", isinstance(hw, bool), repr(hw))

        # HEVC 源 + GPU（走 NVDEC 硬解；硬解不可用自动回退软解）
        if audio_mod._nvenc_available(ff.ffmpeg, "h264_nvenc"):
            hevc_src = os.path.join(d, "src_hevc.mp4")
            g2 = subprocess.run(
                [ff.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                 "-f", "lavfi", "-i", "color=c=navy:s=320x180:d=1",
                 "-pix_fmt", "yuv420p", "-c:v", "libx265", hevc_src],
                capture_output=True, text=True, timeout=120)
            if g2.returncode == 0 and os.path.isfile(hevc_src):
                out_h = os.path.join(d, "out_hevc_src.mp4")
                ff.burn(hevc_src, ass, out_h, encoder="auto", codec="h264",
                        progress_cb=lambda info: None)
                chk("HEVC 源 + NVENC 烧录成功（硬解/软解均可）",
                    ff.last_encoder == "nvenc" and os.path.isfile(out_h)
                    and os.path.getsize(out_h) > 500,
                    f"enc={ff.last_encoder}")

        # 超 H.264 NVENC 单边上限 4096：auto 直接走 CPU（不先跑注定失败的 NVENC）
        orig_vs = ff.video_size
        try:
            ff.video_size = lambda _p: (4320, 7680)
            ev3 = []
            out3 = os.path.join(d, "out_big.mp4")
            ff.burn(video, ass, out3, encoder="auto", codec="h264", max_height=0,
                    progress_cb=lambda info: ev3.append(dict(info)))
            first3 = ev3[0] if ev3 else {}
            chk("4320×7680 原尺寸 + H.264：auto 直接 CPU（阶段是「CPU 编码」不是「回退」）",
                ff.last_encoder == "x264"
                and "CPU" in (first3.get("stage") or "")
                and "回退" not in (first3.get("stage") or ""), str(first3))
            chk("4320×7680 原尺寸：out_size 如实记录",
                tuple(ff.out_size) == (4320, 7680), str(ff.out_size))

            err = ""
            try:
                ff.burn(video, ass, os.path.join(d, "out_big2.mp4"),
                        encoder="nvenc", codec="h264", max_height=0)
            except RuntimeError as ex:
                err = str(ex)
            chk("强制 nvenc + 超 4096 明确报错（提到 4096 与 HEVC）",
                "4096" in err and "HEVC" in err, err)

            if audio_mod._nvenc_available(ff.ffmpeg, "h264_nvenc"):
                ev4 = []
                out4 = os.path.join(d, "out_big3.mp4")
                ff.burn(video, ass, out4, encoder="auto", codec="h264",
                        max_height=3840, progress_cb=lambda info: ev4.append(dict(info)))
                chk("缩到 ≤3840 后回到 GPU（NVENC）",
                    ff.last_encoder == "nvenc" and ev4
                    and ev4[0].get("encoder") == "nvenc", str(ev4[0] if ev4 else None))
                chk("缩到 ≤3840 后 out_size 为 2160×3840",
                    tuple(ff.out_size) == (2160, 3840), str(ff.out_size))
        finally:
            ff.video_size = orig_vs


def test_render_returns_elapsed():
    banner("[5] render_video · 返回耗时 elapsed 与编码器")
    from subgen import review as rv
    import subgen.audio as audio_mod

    class FakeFF:
        last_encoder = "nvenc"
        last_codec = "h264"
        out_size = (1920, 1080)
        def video_size(self, _p):
            return (1920, 1080)
        def burn(self, _v, _a, out, **kw):
            cb = kw.get("progress_cb")
            if cb:
                cb({"percent": 10.0, "out_time": 1.0, "speed": "1.2x",
                    "encoder": "nvenc", "stage": "烧录编码"})
            with open(out, "wb") as f:
                f.write(b"MP4")
            return out

    orig_cls = audio_mod.FFmpeg
    orig_init = dict(rv._INIT)
    api = rv.ReviewApi()
    try:
        with tempfile.TemporaryDirectory() as d:
            vpath = os.path.join(d, "clip.mp4")
            with open(vpath, "wb") as f:
                f.write(b"x")
            with rv._INIT_LOCK:
                rv._INIT["videoPath"] = vpath
            audio_mod.FFmpeg = FakeFF
            r = api.render_video({}, [], tracks=[
                {"cues": [{"start": 0, "end": 1, "text": "Hi"}], "style": {}}])
            chk("合成返回 ok", r.get("ok") is True, str(r))
            chk("返回 elapsed（秒）",
                isinstance(r.get("elapsed"), (int, float)) and r["elapsed"] >= 0,
                str(r.get("elapsed")))
            chk("返回实际编码器", r.get("encoder") == "nvenc", str(r.get("encoder")))
            st = api.render_progress()
            chk("进度状态记录编码器且已收尾",
                st.get("running") is False and st.get("encoder") == "nvenc",
                str({k: st.get(k) for k in ("running", "encoder")}))
    finally:
        audio_mod.FFmpeg = orig_cls
        with rv._INIT_LOCK:
            rv._INIT.clear()
            rv._INIT.update(orig_init)


FRONT_HOOK = """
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

MOCK = """
<script>
const STYLE_MOCK = {
  font:'Microsoft YaHei', font_size:30, color:'#FFFFFF', bold:false,
  outline:2, outline_color:'#000000', shadow:1,
  position:'bottom', offset:0, margin:0,
  render_max_height:1920, render_codec:'h264',
  layers:{src:{enabled:true,font_size:0,color:'#FFFFFF',bold:false},
          trans:{enabled:true,font_size:0,color:'#FFFFD7',bold:false}},
  track_styles:[]
};
window.__prog = {running:false};
window.pywebview = { api: {
  review_init: async () => ({
    videoPath:'C:\\\\fake\\\\clip.mp4', videoUrl:'', mediaType:'video',
    subPath:'C:\\\\fake\\\\clip.srt', subPaths:['C:\\\\fake\\\\clip.srt']
  }),
  load_subtitle: async (p) => ({path:p, label:'English', cues:[
    {index:1,start:0,end:2,text:'Hello'},
    {index:2,start:2,end:4,text:'World'}]}),
  get_track_files: async () => ({ok:true, files:[
    {path:'C:\\\\fake\\\\clip.srt', label:'English'}]}),
  get_style: async () => ({ok:true, style:JSON.parse(JSON.stringify(STYLE_MOCK))}),
  save_style: async () => ({ok:true}),
  save_subtitle: async () => ({ok:true}),
  get_waveform: async () => ({ok:false}),
  pick_subtitle: async () => null,
  reveal_strict: async () => ({ok:true}),
  encoder_info: async (codec, mh) => ({ok:true, encoder:'__ENC__', gpu:__GPU__, codec:codec||'h264',
                                        reason:__REASON__, limit:__LIMIT__, width:4320, height:7680}),
  render_progress: async () => window.__prog,
  render_video: async (s, cues, out_path, tracks) => {
    window.__prog = {running:true, stage:'烧录编码', percent:42, elapsed:3,
                     speed:'0.5x', encoder:'__ENC__'};
    await new Promise(r => setTimeout(r, 1000));
    return {ok:true, path:'C:\\\\fake\\\\clip.styled.mp4', tracks:(tracks||[]).length,
            encoder:'__ENC__', codec:'h264', elapsed:12.3, size:[1920,1080]};
  },
}};
setTimeout(() => window.dispatchEvent(new Event('pywebviewready')), 40);
</script>
"""

CHECKS = """
<script>
setTimeout(async () => {
  const R = {};
  try {
    await new Promise(r => setTimeout(r, 1200));
    document.querySelector('#spTabs button[data-tab="export"]').click();
    await new Promise(r => setTimeout(r, 250));
    const eh = document.getElementById('stEncHint');
    R.tabHint = eh ? eh.textContent : '';
    R.heightOpts = Array.from(document.querySelectorAll('#stRenderHeight option')).map(o => o.value);
    document.getElementById('stRender').click();
    await new Promise(r => setTimeout(r, 700));
    R.duringHint = document.getElementById('stHint').textContent;
    await new Promise(r => setTimeout(r, 800));
    R.doneHint = document.getElementById('stHint').textContent;
    const ts = document.getElementById('toasts');
    R.toast = ts ? ts.textContent : '';
    R.errors = window.__errs || [];
  } catch(e) {
    R.fatal = e.message + ' | ' + (e.stack||'').split('\\n')[1];
    R.errors = window.__errs || [];
  }
  document.title = 'RESULT:' + JSON.stringify(R);
}, 1700);
</script>
"""


def frontend_case(enc, gpu, reason="", limit=0):
    html = open(os.path.join(APP, "webui", "review.html"), encoding="utf-8").read()
    page = os.path.join(APP, "out", f"_encoder_hint_{enc}.html")
    os.makedirs(os.path.dirname(page), exist_ok=True)
    mock = (MOCK.replace("__ENC__", enc).replace("__GPU__", "true" if gpu else "false")
                .replace("__REASON__", json.dumps(reason or ""))
                .replace("__LIMIT__", str(int(limit or 0))))
    with open(page, "w", encoding="utf-8") as f:
        f.write(html.replace("</head>", FRONT_HOOK + "</head>")
                    .replace("</body>", mock + CHECKS + "</body>"))
    p = page.replace("\\", "/")
    r = subprocess.run(
        [EDGE, "--headless=new", "--disable-gpu", "--virtual-time-budget=12000",
         "--dump-dom", f"file:///{p}"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    m = re.search(r"<title>RESULT:(.*?)</title>", r.stdout or "", re.S)
    if not m:
        return None, (r.stdout or "")[:400]
    return json.loads(m.group(1)), ""


def test_frontend():
    banner("[6] 工作台前端 · 合成面板 / 合成中 / 完成后标明 CPU 或 GPU")
    if not os.path.isfile(EDGE):
        print("  SKIP  Edge 不存在，跳过前端验证")
        return
    for enc, gpu in (("x264", False), ("nvenc", True)):
        d, err = frontend_case(enc, gpu)
        tag = "GPU" if gpu else "CPU"
        if d is None:
            chk(f"[{tag}] 前端返回结果", False, err)
            continue
        errs = [e for e in (d.get("errors") or []) if "ResizeObserver" not in e]
        chk(f"[{tag}] 无运行时异常", not errs, str(errs[:3]))
        chk(f"[{tag}] 无致命错误", "fatal" not in d, str(d.get("fatal", "")))
        tab_hint = d.get("tabHint") or ""
        during = d.get("duringHint") or ""
        done = d.get("doneHint") or ""
        toast = d.get("toast") or ""
        opts = d.get("heightOpts") or []
        chk("[选项] 合成分辨率含 3840 与 4096 档",
            "3840" in opts and "4096" in opts and "0" in opts, str(opts))
        if gpu:
            chk("[GPU] 合成面板显示 GPU 硬件编码",
                "GPU" in tab_hint and "NVENC" in tab_hint and "CPU" not in tab_hint, tab_hint)
            chk("[GPU] 合成中标明 GPU 与进度",
                "GPU" in during and "NVENC" in during and "42%" in during and "已用" in during,
                during)
            chk("[GPU] 完成后标明 GPU 与耗时",
                "GPU" in done and ".styled.mp4" in done and "12.3" in done and "耗时" in done, done)
            chk("[GPU] 完成提示 toast 标明 GPU", "GPU" in toast, toast)
        else:
            chk("[CPU] 合成面板提示 CPU 编码较慢",
                "CPU" in tab_hint and "x264" in tab_hint and "慢" in tab_hint, tab_hint)
            chk("[CPU] 合成中标明 CPU 与进度",
                "CPU" in during and "x264" in during and "42%" in during and "已用" in during,
                during)
            chk("[CPU] 完成后标明 CPU 与耗时",
                "CPU" in done and "x264" in done and ".styled.mp4" in done
                and "12.3" in done and "耗时" in done, done)
            chk("[CPU] 完成提示 toast 标明 CPU", "CPU" in toast, toast)

    # 超 H.264 单边上限 4096：面板提示要说清楚原因和出路（降分辨率 / 改 HEVC）
    d, err = frontend_case("x264", False, reason="nvenc_max_resolution", limit=4096)
    if d is None:
        chk("[超限] 前端返回结果", False, err)
    else:
        errs = [e for e in (d.get("errors") or []) if "ResizeObserver" not in e]
        chk("[超限] 无运行时异常", not errs, str(errs[:3]))
        tab_hint = d.get("tabHint") or ""
        chk("[超限] 面板提示含 4096 / HEVC / CPU / x264",
            "4096" in tab_hint and "HEVC" in tab_hint and "CPU" in tab_hint
            and "x264" in tab_hint, tab_hint)
        chk("[超限] 面板提示给出降分辨率出路（≤4096）",
            "≤4096" in tab_hint, tab_hint)


if __name__ == "__main__":
    test_encoder_label()
    test_plan_encoder()
    test_encoder_info()
    test_burn_stage()
    test_render_returns_elapsed()
    test_frontend()
    print("\n" + "=" * 64)
    if FAILS:
        print(f"失败 {len(FAILS)} 项：{', '.join(FAILS)}")
        raise SystemExit(1)
    print("全部通过")
