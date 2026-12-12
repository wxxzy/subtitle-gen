# 架构与模块边界

## 分层

```
webui/index.html   ←pywebview js_api→  subgen/gui.py (GuiApi)
webui/review.html  ←pywebview js_api→  subgen/review.py (ReviewApi)
                                          ↓
                              subgen/tasks.py / engine.py / translator.py
                                          ↓
                              subgen/audio.py (FFmpeg) → 外部 ffmpeg
```

- `subgen/gui_main.py` 负责创建主窗口、注册 `closing` 事件、版本化 URL。
- `subgen/review.py` 的 `open_review()` 负责工作台窗口的创建/复用，会话状态在模块级 `_INIT`。
- 前端不引入框架与构建工具，事件靠轮询：主窗口 `poll_events` 150ms；工作台合成进度 `render_progress` 500ms。

## 外部依赖

- **ffmpeg**：通过 `imageio_ffmpeg` 或系统 PATH 定位；缺失时 `get_env` 返回 `ffmpeg=False` 并带安装指引。
- **faster-whisper / CUDA**：设备探测由 `models.gpu_summary()` 提供，探测失败不能等同于「缺 ffmpeg」。
- **pywebview（WebView2）**：页面强缓存，URL 必须带版本号。

## 关键约束

- 核心生成/识别/翻译/烧录算法不在交互层改动；烧录只增加 `-progress` 观测，参数语义与产物不变。
- CLI 入口 `subgen/cli.py` 与 GUI 解耦，交互优化不得改变其行为。
