# 主窗口（subgen/gui.py + gui_main.py + webui/index.html）

## 职责

队列管理、文件选择、任务启动/取消、进度与日志展示、环境探测、校对工作台入口。

## 关键接口

- `GuiApi#get_env()` — `{ok, ffmpeg, device, gpu_name, version, error}`；缺 ffmpeg 时 `ffmpeg=False` 且 `error` 含安装指引；探测异常时 `ok=False` 但 `ffmpeg=True`（不误报缺件）。
- `GuiApi#file_exists(path)` — 重试前校验源文件。
- `GuiApi#flash_taskbar()` — Windows 任务栏闪烁；非 Windows/失败返回 `{ok: False, reason}`，不抛异常。
- `GuiApi#begin_close_guard()/close_cancelled()/cancel_and_wait(timeout)/quit_app()` — 运行中关窗守门。
- `GuiApi#open_review(video, sub, subs, force=False)` — 透传 `need_confirm`，force 时重入。

## 近期变更

- 2026-12-12 失败行重试、快捷键（Ctrl+O / Ctrl+Enter / Esc）、清空/恢复默认确认、运行中关窗确认、日志错误角标、ffmpeg 常驻警示、行级预览缓存。

## 已知坑点

- `events.closing` 回调在 UI 线程内联执行，回调里同步 `evaluate_js` 会自锁死锁。做法：只置标志并 `return False`，弹窗交给子线程。
- `destroy()` 会再次触发 `closing`，必须有 `_quitting` / `_force_closing` 放行标志，否则二次弹窗。
- 关闭等待超时不能直接放弃提示：第二次确认框要明确「任务可能仍在运行」。
- 日志角标用独立计数器，不受 `LOG_MAX` 截断影响；只统计 `err`。
