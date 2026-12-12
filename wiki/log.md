# 变更流水

## [2026-12-12] update | gui-main-window / review-workbench / audio-burn — 16 项交互优化

- 主窗口：失败重试、快捷键、危险操作确认、运行中关窗确认、任务栏闪烁、日志错误角标、ffmpeg 常驻警示、行级预览缓存、删除设置齿轮。
- 工作台：未保存三选一与切换会话确认、合成真实进度与打开输出目录、批量纠错入口、字幕搜索、右栏两行分组。
- 音频：`burn` 增加 `-progress` 解析与 CPU 回退阶段标注，产物不变。
- 测试：新增 `tests/integration_ux.py`（60 项）与 5 个 `tests/verify_*.py`。
