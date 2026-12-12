# 音频与烧录（subgen/audio.py）

## 职责

ffmpeg 定位、媒体时长/音量探测、字幕烧录、`-progress` 解析。

## 关键接口

- `progress_seconds(key, value)` — 只认 `out_time_us` / `out_time_ms`，两者单位都是**微秒**（历史命名坑），统一 `/1e6`，负值夹 0。
- `progress_percent(seconds, duration)` — 时长未知（≤0）返回 `None`，否则夹在 0-100。
- `FFmpeg#burn(video, srt, out, max_height, codec, progress_cb=None)` — 有回调时走 Popen + `-progress pipe:1 -nostats`，stderr 由线程 drain；无回调保持原 `subprocess.run` 路径。

## 近期变更

- 2026-12-12 烧录真实进度回调、CPU 回退阶段标注、失败取 stderr 末 600 字。

## 已知坑点

- `-progress` 的 `out_time_us` 与 `out_time_ms` 数值相同，都是微秒；不要再乘 1000。
- 每次编码尝试开始先回调 0%，NVENC 不可用回退 libx264 时阶段标「CPU 回退」。
- `progress=end` 且已知时长时补一次 100%，避免最后一帧停在 99%。
- 只增加观测，不改变编码参数与产物；无回调路径必须与旧行为一致。
