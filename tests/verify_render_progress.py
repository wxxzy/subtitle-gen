"""校验合成进度解析与状态（P1 / P5）。

验证：
  - out_time_us / out_time_ms 都按微秒换算（ffmpeg 历史命名坑）
  - 总时长未知时百分比为 None（前端退化为已用时）
  - 百分比夹在 0-100
  - render_progress 初始 running=False
  - render_video 早退（无视频）会复位 running 并写 error
  - reveal_strict 对不存在的文件返回 ok=False，不打开目录
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from subgen.audio import progress_percent, progress_seconds
import subgen.review as rv

FAIL = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"   {detail}" if detail and not cond else ""))
    if not cond:
        FAIL.append(name)


def main() -> int:
    orig_init = dict(rv._INIT)
    orig_state = dict(rv._RENDER_STATE)
    try:
        print("\n[进度解析]")
        check("out_time_us -> 秒", progress_seconds("out_time_us", "2500000") == 2.5)
        check("out_time_ms 也按微秒（历史命名）",
              progress_seconds("out_time_ms", "2500000") == 2.5)
        check("非法值 -> None", progress_seconds("out_time_us", "abc") is None)
        check("无关字段 -> None", progress_seconds("frame", "10") is None)
        check("负值夹到 0", progress_seconds("out_time_us", "-500000") == 0.0)
        check("正常百分比", progress_percent(5.0, 10.0) == 50.0)
        check("超长夹到 100", progress_percent(15.0, 10.0) == 100.0)
        check("时长未知 -> None", progress_percent(5.0, 0) is None)

        print("\n[render_progress 状态]")
        api = rv.ReviewApi()
        with rv._RENDER_LOCK:
            rv._RENDER_STATE.update(running=False, percent=None, elapsed=0.0, started_at=0.0)
        s = api.render_progress()
        check("初始 running=False", s.get("running") is False)
        check("初始 percent=None", s.get("percent") is None)

        with rv._INIT_LOCK:
            rv._INIT.clear()
        r = api.render_video({}, [])
        check("无视频 -> ok=False", r.get("ok") is False and "视频" in (r.get("error") or ""), repr(r))
        s = api.render_progress()
        check("早退 -> running 复位", s.get("running") is False)
        check("早退 -> error 记录", "视频" in (s.get("error") or ""), repr(s))

        print("\n[reveal_strict]")
        r = api.reveal_strict(os.path.join(os.path.dirname(__file__), "no-such-output.mp4"))
        check("文件不存在 -> ok=False",
              r.get("ok") is False and "不存在" in (r.get("error") or ""), repr(r))
    finally:
        with rv._INIT_LOCK:
            rv._INIT.clear()
            rv._INIT.update(orig_init)
        with rv._RENDER_LOCK:
            rv._RENDER_STATE.clear()
            rv._RENDER_STATE.update(orig_state)

    if FAIL:
        print(f"\n{len(FAIL)} 项失败：{', '.join(FAIL)}")
        return 1
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
