# 校对工作台（subgen/review.py + webui/review.html）

## 职责

多轨字幕校对、时间轴编辑、样式与合成、会话切换、未保存保护。

## 关键接口

- `open_review(video, sub, subs, force=False)` — 复用单一窗口；dirty 且非 force 返回 `{"ok": False, "need_confirm": True}`，且**不改写 `_INIT`**。
- `ReviewApi#set_review_dirty(bool)` — 前端 120ms 防抖同步，任意轨脏即 true。
- `ReviewApi#force_close_review()` — 先置 `force_closing` 再 `destroy`；destroy 失败回滚标志。
- `ReviewApi#render_progress()` — 返回 `{running, stage, percent, elapsed, speed, output, encoder, error}`。
- `ReviewApi#reveal_strict(path)` — 输出文件不存在时明确报错，不打开目录。

## 近期变更

- 2026-12-12 未保存三选一、切换会话确认、合成真实进度轮询、打开输出目录、批量纠错、字幕搜索、右栏两行分组。

## 已知坑点

- 模块级状态：`_INIT`（会话）、`_REVIEW_FLAGS`（dirty/force_closing/close_pending）、`_RENDER_STATE`；flag 读写必须持 `_FLAGS_LOCK`。
- `open_review` 的锁内**不能**碰 GUI（`evaluate_js`/`load_url` 会等主循环而死锁），只做判断与注册。
- 关闭弹窗失败（页面未加载/旧缓存）要兜底放行并写 `gui_error.log`，否则窗口永远关不掉；兜底 destroy 失败要回滚 `force_closing`。
- dirty 同步是 leading edge + 120ms 尾随防抖；关闭检查以任一轨 `_dirty` 为准。
- 合成成功才写 `output`；失败复位 `running` 并带 `error`，前端不能展示半成品路径。
