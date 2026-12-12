# 项目知识库

字幕生成桌面工具（faster-whisper + ffmpeg + pywebview，单文件 HTML 前端）。

## 模块导航

| 模块 | 文件 | 说明 |
|---|---|---|
| 架构与模块边界 | [modules/architecture.md](modules/architecture.md) | 分层、外部依赖、事件通道 |
| 主窗口 | [modules/gui-main-window.md](modules/gui-main-window.md) | GuiApi、任务调度、关闭守门、快捷键 |
| 校对工作台 | [modules/review-workbench.md](modules/review-workbench.md) | ReviewApi、多轨校对、未保存保护、合成进度 |
| 音频/烧录 | [modules/audio-burn.md](modules/audio-burn.md) | ffmpeg 封装、`-progress` 解析、CPU 回退 |

## 维护约定

- 模块行为或接口变化时更新对应页，并在 [log.md](log.md) 追加一行。
- 只记录代码里读不出来的约束与坑点，不复述实现。
